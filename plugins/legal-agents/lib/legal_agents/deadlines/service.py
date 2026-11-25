"""Compute, recheck and track deadlines for one matter.

A deadline is requested with ``deadlines/requests/<id>.json``::

    {
      "schema": 1,
      "id": "alzada-resolucion",
      "action": "Interponer recurso de alzada contra la resolución de …",
      "regime": "alzada",
      "trigger": "H-007",
      "calendars": ["2026-madrid"],
      "places": {"seat": {"regional": "es-md", "local": "madrid"},
                 "residence": {"regional": "es-md", "local": "getafe"}},
      "filing_channel": "administrative_registry",      # court | administrative_registry | other …
      "timezone": "Europe/Madrid",
      "events": [{"type": "suspension", "from": "H-009", "to": "H-010", "src": "A-011", "quote": "…"}],
      "target_margin_business_days": 3
    }

The trigger and event dates come from ``facts/FACTS.md``, never from the request.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
from typing import Any, Optional

# Internal:
from .. import TOOL_VERSION
from ..atomic import write_text_atomic
from ..clock import Clock, iso_timestamp
from ..errors import RulesError
from ..facts import load_facts, require_dated_fact
from ..ids import ID_EXACT
from ..registry.store import AuthorityStore
from ..workspace import Matter
from .calendar import HolidayCalendar, load_calendar
from .engine import DeadlineInput, DeadlineResult, Place, Suspension, compute
from .regime import FILE_ID, SCHEMA_VERSION, Regime, RegimeLoader
from .sources import RegistrySourceVerifier, SourceVerifier, verify_pairs
from .store import STATUSES, DeadlineStore, render_markdown




# ==============================
# CONSTANTS
# ==============================

REQUEST_KEYS = {
    "schema", "id", "action", "regime", "trigger", "calendars", "places", "filing_channel",
    "timezone", "events", "target_margin_business_days",
}




# ==============================
# CLASSES
# ==============================

class DeadlineService:
    """
    Compute, recheck and track the deadlines of one matter.

    Args:
        matter (Matter): The matter.
        clock (Clock): Source of the current time.
        verifier (Optional[SourceVerifier]): Judges the sources (default: the matter's registry).
    """

    def __init__(self, matter: Matter, clock: Clock, verifier: Optional[SourceVerifier] = None) -> None:
        self.matter = matter
        self.clock = clock
        self.store = DeadlineStore(matter)
        self.regimes = RegimeLoader(matter.regimes_dir)
        self.verifier = verifier or RegistrySourceVerifier(AuthorityStore(matter))

    # -- validation --------------------------------------------------------------
    def check_regime(self, regime: Regime) -> tuple[list[str], list[str]]:
        """
        Check every source and quote of a regime, variants included.

        Args:
            regime (Regime): The loaded regime.

        Returns:
            tuple[list[str], list[str]]: Errors and warnings.
        """
        pairs = [(f"regime {regime.id}: {name}", p.src, p.quote) for name, p in regime.params.items()]
        for variant in regime.variants:
            pairs += [(f"regime {regime.id} variant {variant.id}: {name}", p.src, p.quote) for name, p in variant.params.items()]
        return verify_pairs(self.verifier, pairs)

    def check_calendar(self, cal: HolidayCalendar) -> tuple[list[str], list[str]]:
        """
        Check the source and quote of every holiday of a calendar.

        Args:
            cal (HolidayCalendar): The loaded calendar.

        Returns:
            tuple[list[str], list[str]]: Errors and warnings.
        """
        return verify_pairs(self.verifier, [(f"calendar {cal.id}: {h.date} {h.name}", h.src, h.quote) for h in cal.holidays])

    def load_request(self, request_id: str) -> dict[str, Any]:
        """
        Read and validate a request file.

        Args:
            request_id (str): Request id (its file name).

        Returns:
            dict[str, Any]: The request.

        Raises:
            RulesError: Invalid id, missing file, invalid JSON, unknown keys or missing fields.
        """
        if not FILE_ID.match(request_id):
            raise RulesError(f"invalid request id {request_id!r}")
        path = self.matter.requests_dir / f"{request_id}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RulesError(f"request not found: deadlines/requests/{request_id}.json") from None
        except ValueError as exc:
            raise RulesError(f"deadlines/requests/{request_id}.json: invalid JSON ({exc})") from None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION or data.get("id") != request_id:
            raise RulesError(f"deadlines/requests/{request_id}.json: expected \"schema\": 1 and \"id\": {request_id!r}")
        unknown = set(data) - REQUEST_KEYS
        if unknown:
            raise RulesError(f"request {request_id}: unknown keys {sorted(unknown)}")
        for key in ("action", "regime", "trigger", "filing_channel"):
            if not isinstance(data.get(key), str) or not data[key].strip():
                raise RulesError(f"request {request_id}: '{key}' is required")
        if not ID_EXACT.match(data["trigger"]) or not data["trigger"].startswith("H-"):
            raise RulesError(f"request {request_id}: trigger must be a fact id (H-NNN)")
        if not isinstance(data.get("calendars", []), list):
            raise RulesError(f"request {request_id}: calendars must be a list of calendar ids")
        return data

    # -- computation ---------------------------------------------------------------
    def _inputs(self, request: dict[str, Any]) -> tuple[DeadlineInput, dict[str, Any], list[tuple[str, str, str]], list[str]]:
        """
        Turn a request and the matter's facts into the engine's input.

        Args:
            request (dict[str, Any]): A validated request.

        Returns:
            tuple: The engine input, the trigger summary, the (where, src, quote) triples of the
            events, and warnings about undocumented facts.

        Raises:
            RulesError: Missing or undated facts, invalid places, events or margin.
        """
        facts = load_facts(self.matter)
        trigger = require_dated_fact(facts, request["trigger"])
        warnings = []
        if not trigger.documented:
            warnings.append(f"dies a quo basado en {trigger.id} con estado '{trigger.status}': confírmalo con un documento")
        places = request.get("places") or {}
        seat = _place(places.get("seat") or {}, "places.seat")
        assert seat is not None
        suspensions: list[Suspension] = []
        pairs: list[tuple[str, str, str]] = []
        for index, event in enumerate(request.get("events") or []):
            where = f"event #{index + 1}"
            if not isinstance(event, dict) or event.get("type") != "suspension":
                raise RulesError(f"{where}: only {{type: suspension, from: H-…, to: H-…, src, quote}} events are supported")
            start = require_dated_fact(facts, str(event.get("from", "")))
            end = require_dated_fact(facts, str(event.get("to", "")))
            if end.date < start.date:  # type: ignore[operator]
                raise RulesError(f"{where}: ends before it starts")
            src, quote = str(event.get("src", "")), str(event.get("quote", ""))
            pairs.append((where, src, quote))
            suspensions.append(Suspension(start.date, end.date, f"{start.id}→{end.id}", src))  # type: ignore[arg-type]
            for fact in (start, end):
                if not fact.documented:
                    warnings.append(f"suspensión basada en {fact.id} con estado '{fact.status}'")
        margin = request.get("target_margin_business_days", 0)
        if not isinstance(margin, int) or margin < 0:
            raise RulesError("target_margin_business_days must be a non-negative integer")
        inputs = DeadlineInput(
            trigger_date=trigger.date,  # type: ignore[arg-type]
            trigger_time=trigger.time,
            seat=seat,
            residence=_place(places.get("residence"), "places.residence"),
            filing_channel=request["filing_channel"],
            suspensions=suspensions,
            target_margin_business_days=margin,
            timezone=str(request.get("timezone") or self.matter.settings().timezone),
        )
        trigger_info = {"fact": trigger.id, "date": trigger.date.isoformat(), "time": trigger.time, "fact_status": trigger.status}  # type: ignore[union-attr]
        return inputs, trigger_info, pairs, warnings

    def evaluate(self, request: dict[str, Any]) -> dict[str, Any]:
        """
        Validate a request and compute every reading, without saving anything.

        Args:
            request (dict[str, Any]): A validated request.

        Returns:
            dict[str, Any]: Regime and calendar fingerprints, trigger, every result, the binding
            (earliest) result, the sources and the warnings.

        Raises:
            RulesError: An unsupported rule (missing source, wrong quote...) or a computation error.
        """
        regime = self.regimes.load(request["regime"])
        calendars = [load_calendar(self.matter.calendars_dir, c) for c in request.get("calendars", [])]
        inputs, trigger, event_pairs, warnings = self._inputs(request)
        errors, source_warnings = self.check_regime(regime)
        for cal in calendars:
            cal_errors, cal_warnings = self.check_calendar(cal)
            errors += cal_errors
            source_warnings += cal_warnings
        event_errors, event_warnings = verify_pairs(self.verifier, event_pairs)
        errors += event_errors
        if errors:
            raise RulesError("not computed — unsupported rules:\n  " + "\n  ".join(errors))
        results: list[DeadlineResult] = [compute(regime.merged(None), calendars, inputs)]
        for variant in regime.variants:
            result = compute(regime.merged(variant), calendars, inputs, variant=variant.id)
            result.notes.insert(0, variant.note)
            results.append(result)
        # When the law admits several readings, the earliest last moment binds.
        binding = min(results, key=lambda r: r.last_moment_key())
        sources = sorted({s for r in results for s in r.sources} | {p[1] for p in event_pairs})
        return {
            "regime": {"id": regime.id, "chain": regime.chain, "sha256": regime.sha256, "title": regime.title, "nature": regime.nature},
            "calendars": [{"id": c.id, "sha256": c.sha256} for c in calendars],
            "trigger": trigger,
            "results": [r.to_dict() for r in results],
            "binding": {k: v for k, v in binding.to_dict().items() if k not in ("trace", "notes", "sources")},
            "sources": sources,
            "warnings": warnings + sorted(set(event_warnings + source_warnings)),
        }

    def compute(self, request_id: str) -> tuple[dict[str, Any], bool]:
        """
        Compute (or recompute) the deadline of a request and save its record.

        A confirmed deadline whose result changes goes back to ``propuesto``.

        Args:
            request_id (str): Request id.

        Returns:
            tuple[dict[str, Any], bool]: The record and whether it was created.

        Raises:
            RulesError: The request or its rules are invalid.
        """
        request = self.load_request(request_id)
        evaluation = self.evaluate(request)
        now = iso_timestamp(self.clock)
        existing = self.store.find_by_request(request_id)
        base = {
            "schema": SCHEMA_VERSION, "request_id": request_id, "request": request, "action": request["action"],
            **evaluation, "computed_at": now, "tool_version": TOOL_VERSION,
        }
        if existing is None:
            record = self.store.add(lambda pid: {"id": pid, "status": "propuesto", "decision": None, **base})
            created = True
        else:
            record = {**existing, **base}
            if existing.get("binding") != evaluation["binding"] and existing.get("status") == "confirmado":
                record["status"] = "propuesto"
                record["decision"] = None
                record["warnings"] = [f"el resultado cambió desde la confirmación ({existing.get('decision')}): vuelve a confirmarlo"] + record["warnings"]
            self.store.update(record)
            created = False
        self.render()
        return record, created

    def recheck(self) -> list[dict[str, Any]]:
        """
        Recompute every open deadline from its stored request and report differences, without saving.

        Returns:
            list[dict[str, Any]]: Per deadline: id, action, whether it changed, the error (if it can
            no longer be computed), and the old and new binding results.
        """
        report = []
        for record in self.store.all():
            if record.get("status") not in ("propuesto", "confirmado"):
                continue
            entry = {"id": record["id"], "action": record.get("action"), "changed": False, "error": None,
                     "old": record.get("binding"), "new": None}
            try:
                evaluation = self.evaluate(record["request"])
                entry["new"] = evaluation["binding"]
                entry["changed"] = evaluation["binding"] != record.get("binding") or evaluation["regime"]["sha256"] != record.get("regime", {}).get("sha256")
            except RulesError as exc:
                entry["error"] = str(exc)
            report.append(entry)
        return report

    def set_status(self, deadline_id: str, status: str, decision: Optional[str]) -> dict[str, Any]:
        """
        Change the status of a deadline (confirmation needs the client's decision).

        Args:
            deadline_id (str): The deadline id.
            status (str): One of ``STATUSES``.
            decision (Optional[str]): The client's decision (``D-NNN``), required to confirm.

        Returns:
            dict[str, Any]: The updated record.

        Raises:
            RulesError: Unknown status, a confirmation without decision, or a missing record.
        """
        if status not in STATUSES:
            raise RulesError(f"status must be one of {', '.join(STATUSES)}")
        if status == "confirmado" and not (decision and ID_EXACT.match(decision) and decision.startswith("D-")):
            raise RulesError("confirming a deadline needs --decision D-NNN (the client's decision)")
        record = self.store.get(deadline_id)
        record["status"] = status
        record["decision"] = decision if status == "confirmado" else record.get("decision")
        record.setdefault("history", []).append({"at": iso_timestamp(self.clock), "status": status, "decision": decision})
        self.store.update(record)
        self.render()
        return record

    def render(self) -> None:
        """
        Regenerate ``DEADLINES.md`` from the records.
        """
        write_text_atomic(self.matter.deadlines_md, render_markdown(self.matter, self.store.all()))




# ==============================
# FUNCTIONS
# ==============================

def _place(raw: Any, where: str) -> Optional[Place]:
    """
    Parse a place of a request.

    Args:
        raw (Any): ``{regional, local}`` or None.
        where (str): Location, for error messages.

    Returns:
        Optional[Place]: The place, or None when ``raw`` is None.

    Raises:
        RulesError: Not an object, or unknown keys.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict) or not set(raw) <= {"regional", "local"}:
        raise RulesError(f"{where} must be {{regional, local}}")
    return Place(regional=raw.get("regional"), local=raw.get("local"))
