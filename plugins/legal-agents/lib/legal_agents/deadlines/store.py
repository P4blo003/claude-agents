"""Deadline records (``deadlines/P-NNN.json``), ``DEADLINES.md`` and upcoming deadlines."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
from pathlib import Path
from typing import Any, Callable, Optional

# Internal:
from ..atomic import dumps_json, write_json_atomic
from ..errors import RulesError
from ..ids import allocate_file
from ..workspace import Matter




# ==============================
# CONSTANTS
# ==============================

STATUSES = ("propuesto", "confirmado", "cumplido", "vencido", "cancelado")
OPEN_STATUSES = ("propuesto", "confirmado")




# ==============================
# CLASSES
# ==============================

class DeadlineStore:
    """
    Read and write the deadline records of one matter.

    Args:
        matter (Matter): The matter whose ``deadlines/`` folder is used.
    """

    def __init__(self, matter: Matter) -> None:
        self.matter = matter
        self.directory = matter.deadlines_dir

    def path_for(self, deadline_id: str) -> Path:
        """
        Path of a record's file.

        Args:
            deadline_id (str): The deadline id.

        Returns:
            Path: ``deadlines/<id>.json``.
        """
        return self.directory / f"{deadline_id}.json"

    def ids(self) -> list[str]:
        """
        List the deadline ids.

        Returns:
            list[str]: Every ``P-`` id with a file, sorted.
        """
        if not self.directory.is_dir():
            return []
        return sorted(p.stem for p in self.directory.glob("P-*.json"))

    def get(self, deadline_id: str) -> dict[str, Any]:
        """
        Read a record.

        Args:
            deadline_id (str): The deadline id.

        Returns:
            dict[str, Any]: The record.

        Raises:
            RulesError: Missing, unreadable or malformed record.
        """
        try:
            data = json.loads(self.path_for(deadline_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RulesError(f"{deadline_id} does not exist in {self.matter.slug}") from None
        except ValueError as exc:
            raise RulesError(f"{deadline_id}: invalid JSON ({exc})") from None
        if not isinstance(data, dict) or data.get("id") != deadline_id:
            raise RulesError(f"{deadline_id}: malformed record")
        return data

    def all(self) -> list[dict[str, Any]]:
        """
        Read every record.

        Returns:
            list[dict[str, Any]]: The records, sorted by id.

        Raises:
            RulesError: At the first broken record.
        """
        return [self.get(i) for i in self.ids()]

    def all_lenient(self) -> tuple[list[dict[str, Any]], list[str]]:
        """
        Read every readable record, reporting broken ones instead of raising (for hooks).

        Returns:
            tuple[list[dict[str, Any]], list[str]]: The readable records and one message per broken file.
        """
        good, bad = [], []
        for deadline_id in self.ids():
            try:
                good.append(self.get(deadline_id))
            except RulesError as exc:
                bad.append(str(exc))
        return good, bad

    def find_by_request(self, request_id: str) -> Optional[dict[str, Any]]:
        """
        Find the record computed from a request.

        Args:
            request_id (str): The request id.

        Returns:
            Optional[dict[str, Any]]: The record, or None.
        """
        for record in self.all():
            if record.get("request_id") == request_id:
                return record
        return None

    def add(self, build: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
        """
        Claim the next ``P-`` id and write the record built for it.

        Args:
            build (Callable[[str], dict[str, Any]]): Builds the record for a candidate id.

        Returns:
            dict[str, Any]: The record written.
        """
        built: dict[str, dict[str, Any]] = {}

        def content_for(candidate: str) -> bytes:
            built[candidate] = build(candidate)
            return dumps_json(built[candidate]).encode("utf-8")

        claimed = allocate_file(self.directory, "P", ".json", content_for)
        return built[claimed]

    def update(self, record: dict[str, Any]) -> None:
        """
        Rewrite an existing record.

        Args:
            record (dict[str, Any]): The updated record.

        Raises:
            RulesError: The record does not exist.
        """
        if not self.path_for(record["id"]).exists():
            raise RulesError(f"cannot update {record['id']}: it does not exist")
        write_json_atomic(self.path_for(record["id"]), record)




# ==============================
# FUNCTIONS
# ==============================

def _cell(value: Any) -> str:
    """
    Format a value for a Markdown table cell.

    Args:
        value (Any): The value.

    Returns:
        str: The text, with ``|`` escaped and ``—`` for empty values.
    """
    return str(value if value not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")


def _moment(date: Optional[str], time: Optional[str], zone: Optional[str]) -> str:
    """
    Format a date, time and time zone.

    Args:
        date (Optional[str]): ISO date.
        time (Optional[str]): ``HH:MM``.
        zone (Optional[str]): IANA time zone.

    Returns:
        str: The parts present, separated by spaces, or ``—`` without a date.
    """
    if not date:
        return "—"
    return " ".join(p for p in (date, time, zone) if p)


def render_markdown(matter: Matter, records: list[dict[str, Any]]) -> str:
    """
    Render ``DEADLINES.md``.

    Args:
        matter (Matter): The matter.
        records (list[dict[str, Any]]): Its deadline records.

    Returns:
        str: The Markdown table, in Spanish.
    """
    lines = [
        f"# Plazos — {matter.slug}",
        "",
        "> Generado por `legal-deadline render` a partir de `deadlines/P-*.json`. No lo edites a mano.",
        "> *Vence*: último día del plazo. *Último momento*: hasta cuándo se puede presentar, incluido el plazo de gracia si se aplica.",
        "> Si hay variantes, manda la fecha más temprana.",
        "",
        "| Plazo | Estado | Actuación | Dies a quo | Régimen | Vence | Último momento | Fecha objetivo | Fuentes | Avisos |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for record in records:
        binding = record.get("binding") or {}
        trigger = record.get("trigger") or {}
        regime = record.get("regime") or {}
        status = record.get("status", "")
        if status == "confirmado" and record.get("decision"):
            status = f"confirmado ({record['decision']})"
        warnings = list(record.get("warnings") or [])
        if len(record.get("results") or []) > 1:
            warnings.insert(0, f"{len(record['results'])} lecturas: manda {binding.get('variant') or 'la principal'}")
        lines.append("| " + " | ".join(_cell(v) for v in (
            record["id"],
            status,
            record.get("action"),
            f"{trigger.get('date')} ({trigger.get('fact')}, {trigger.get('fact_status')})",
            f"{regime.get('id')}@{str(regime.get('sha256', ''))[:8]}",
            _moment(binding.get("due_date"), binding.get("due_time"), None),
            _moment(binding.get("last_moment_date"), binding.get("last_moment_time"), binding.get("timezone")),
            binding.get("target_date"),
            ", ".join(record.get("sources") or []),
            "; ".join(warnings),
        )) + " |")
    if not records:
        lines.append("| — | — | Sin plazos calculados | — | — | — | — | — | — | — |")
    return "\n".join(lines) + "\n"


def upcoming(records: list[dict[str, Any]], today: dt.date, horizon_days: int) -> list[dict[str, Any]]:
    """
    Select the open deadlines that are overdue or due within a horizon.

    Args:
        records (list[dict[str, Any]]): Deadline records.
        today (dt.date): The current date.
        horizon_days (int): How many days ahead to look.

    Returns:
        list[dict[str, Any]]: Summaries (id, action, status, last moment, target, days left), soonest
        first. An open deadline whose last moment cannot be read is never hidden: it comes first,
        with ``days_left`` None.
    """
    found = []
    for record in records:
        if record.get("status") not in OPEN_STATUSES:
            continue
        binding = record.get("binding") or {}
        summary = {
            "id": record.get("id", "?"), "action": record.get("action", ""), "status": record.get("status"),
            "last_moment": _moment(binding.get("last_moment_date"), binding.get("last_moment_time"), binding.get("timezone")),
            "target_date": binding.get("target_date"), "days_left": None,
        }
        try:
            last = dt.date.fromisoformat(str(binding.get("last_moment_date")))
        except (TypeError, ValueError):
            found.append(summary)
            continue
        days_left = (last - today).days
        if days_left <= horizon_days:
            found.append({**summary, "days_left": days_left})
    return sorted(found, key=lambda r: (r["days_left"] is not None, r["days_left"] or 0))
