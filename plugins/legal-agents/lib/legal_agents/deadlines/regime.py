"""Deadline regimes: legal computation rules as sourced data.

A regime file ``deadlines/regimes/<id>.json``::

    {
      "schema": 1,
      "id": "alzada",
      "title": "Recurso de alzada",
      "nature": "administrativo",              # procesal | administrativo | civil_sustantivo | otro
      "extends": "administrativo-base",        # optional: inherit the parent's params
      "params": {
        "unit":   {"value": "months", "src": "A-004", "quote": "…un mes…"},
        "amount": {"value": 1,        "src": "A-004", "quote": "…un mes…"},
        …
      },
      "variants": [                             # optional: readings of an ambiguous rule
        {"id": "B", "note": "…", "params": {"start": {"value": "same_day", "src": "A-009", "quote": "…"}}}
      ]
    }

Every parameter is ``{value, src, quote}``. The quote must appear literally in
the snapshot of ``src`` (checked by ``sources.py``).
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

# Internal:
from ..errors import RulesError
from ..ids import ID_EXACT
from ..sources.normalize import sha256_hex




# ==============================
# CONSTANTS
# ==============================

SCHEMA_VERSION = 1
NATURES = ("procesal", "administrativo", "civil_sustantivo", "otro")
UNITS = ("business_days", "calendar_days", "months", "years", "hours")

FILE_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MONTH_DAY = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
CLOCK_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# Parameters that define which days are business days.
BUSINESS_DAY_PARAMS = ("non_business_weekdays", "holiday_scopes", "combine")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Sourced:
    """
    A regime parameter with its legal source.

    Attributes:
        value (Any): The parameter's value.
        src (str): The registered authority that sets it (``A-NNN``).
        quote (str): The literal text of that authority that states it.
    """

    value: Any
    src: str
    quote: str


@dataclass
class Variant:
    """
    An alternative reading of an ambiguous rule.

    Attributes:
        id (str): Short id of the reading.
        note (str): Why this reading is plausible.
        params (dict[str, Sourced]): The parameters that change.
    """

    id: str
    note: str
    params: dict[str, Sourced]


@dataclass
class Regime:
    """
    A loaded regime, with its inherited parameters merged.

    Attributes:
        id (str): Regime id (its file name).
        title (str): What deadline it models.
        nature (str): One of ``NATURES``.
        params (dict[str, Sourced]): The parameters, ancestors' first and overridden by the children.
        variants (list[Variant]): Alternative readings.
        chain (list[str]): This regime, then its ancestors.
        sha256 (str): Hash of every file in the chain (to detect changes).
    """

    id: str
    title: str
    nature: str
    params: dict[str, Sourced]
    variants: list[Variant] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)
    sha256: str = ""

    def merged(self, variant: Optional[Variant]) -> dict[str, Sourced]:
        """
        Parameters of one reading.

        Args:
            variant (Optional[Variant]): The reading, or None for the main one.

        Returns:
            dict[str, Sourced]: The regime's parameters with the variant's overrides.
        """
        params = dict(self.params)
        if variant is not None:
            params.update(variant.params)
        return params


class RegimeLoader:
    """
    Load regimes from ``deadlines/regimes/``, resolving ``extends``.

    Args:
        directory (Path): The regimes folder.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _read(self, regime_id: str) -> dict[str, Any]:
        """
        Read and check the envelope of one regime file.

        Args:
            regime_id (str): Regime id.

        Returns:
            dict[str, Any]: The parsed file.

        Raises:
            RulesError: Invalid id, missing file, invalid JSON, wrong schema or id.
        """
        if not FILE_ID.match(regime_id):
            raise RulesError(f"invalid regime id {regime_id!r} (lowercase words separated by '-')")
        path = self.directory / f"{regime_id}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RulesError(f"regime not found: deadlines/regimes/{regime_id}.json") from None
        except ValueError as exc:
            raise RulesError(f"deadlines/regimes/{regime_id}.json: invalid JSON ({exc})") from None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            raise RulesError(f"deadlines/regimes/{regime_id}.json: expected an object with \"schema\": {SCHEMA_VERSION}")
        if data.get("id") != regime_id:
            raise RulesError(f"deadlines/regimes/{regime_id}.json: \"id\" must be {regime_id!r}")
        return data

    def load(self, regime_id: str) -> Regime:
        """
        Load a regime and its ancestors, and check that every reading is complete.

        Args:
            regime_id (str): Regime id.

        Returns:
            Regime: The merged regime.

        Raises:
            RulesError: Invalid files, an inheritance loop, invalid values or missing parameters.
        """
        chain: list[str] = []
        layers: list[dict[str, Any]] = []
        current: Optional[str] = regime_id
        while current:
            if current in chain:
                raise RulesError(f"regime inheritance loop: {' → '.join(chain + [current])}")
            data = self._read(current)
            chain.append(current)
            layers.append(data)
            parent = data.get("extends")
            if parent is not None and not isinstance(parent, str):
                raise RulesError(f"{current}: extends must be a regime id")
            current = parent
        params: dict[str, Sourced] = {}
        for data in reversed(layers):  # Ancestors first, so children override.
            params.update(_params(data.get("params", {}), f"regime {data['id']}"))
        top = layers[0]
        nature = top.get("nature", "otro")
        if nature not in NATURES:
            raise RulesError(f"regime {regime_id}: nature must be one of {', '.join(NATURES)}")
        variants = []
        for raw in top.get("variants", []) or []:
            if not isinstance(raw, dict) or not FILE_ID.match(str(raw.get("id", "")).lower()):
                raise RulesError(f"regime {regime_id}: each variant needs an id")
            variants.append(Variant(str(raw["id"]), str(raw.get("note", "")), _params(raw.get("params", {}), f"regime {regime_id} variant {raw['id']}")))
        regime = Regime(
            id=regime_id, title=str(top.get("title", regime_id)), nature=nature, params=params,
            variants=variants, chain=chain,
            sha256=sha256_hex(json.dumps(layers, sort_keys=True, ensure_ascii=False).encode("utf-8")),
        )
        check_complete(regime.params, f"regime {regime_id}")
        for variant in variants:
            check_complete(regime.merged(variant), f"regime {regime_id} variant {variant.id}")
        return regime




# ==============================
# FUNCTIONS
# ==============================

# -- value validators: each returns None when valid, or what is wrong ---------------

def _choice(*options: str) -> Callable[[Any], Optional[str]]:
    """
    Build a validator that accepts one of several strings.

    Args:
        *options (str): The accepted values.

    Returns:
        Callable[[Any], Optional[str]]: The validator.
    """
    def check(value: Any) -> Optional[str]:
        return None if value in options else f"must be one of {', '.join(options)}"
    return check


def _positive_int(value: Any) -> Optional[str]:
    """Validate a positive integer (booleans are not integers here)."""
    return None if isinstance(value, int) and not isinstance(value, bool) and value > 0 else "must be a positive integer"


def _weekdays(value: Any) -> Optional[str]:
    """Validate a list of distinct weekdays, 0 (Monday) to 6 (Sunday)."""
    ok = isinstance(value, list) and all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 6 for v in value)
    return None if ok and len(set(value)) == len(value) else "must be a list of distinct weekdays 0 (Monday) … 6 (Sunday)"


def _scopes(value: Any) -> Optional[str]:
    """Validate a list of holiday scope types."""
    ok = isinstance(value, list) and all(v in ("national", "regional", "local") for v in value)
    return None if ok and len(set(value)) == len(value) else "must be a list drawn from national, regional, local"


def _periods(value: Any) -> Optional[str]:
    """Validate a list of ``{from: MM-DD, to: MM-DD}`` periods."""
    if not isinstance(value, list):
        return "must be a list of {from: MM-DD, to: MM-DD}"
    for period in value:
        if not (isinstance(period, dict) and MONTH_DAY.match(str(period.get("from", "")))
                and MONTH_DAY.match(str(period.get("to", "")))):
            return "each period needs from/to as MM-DD"
    return None


def _trigger(value: Any) -> Optional[str]:
    """Validate ``"as_is"`` or ``{"deemed_after_calendar_days": N}``."""
    if value == "as_is":
        return None
    if isinstance(value, dict) and set(value) == {"deemed_after_calendar_days"}:
        return _positive_int(value["deemed_after_calendar_days"])
    return 'must be "as_is" or {"deemed_after_calendar_days": N}'


def _clock(value: Any) -> Optional[str]:
    """Validate a ``HH:MM`` time."""
    return None if isinstance(value, str) and CLOCK_TIME.match(value) else "must be HH:MM"


def _bool(value: Any) -> Optional[str]:
    """Validate a boolean."""
    return None if isinstance(value, bool) else "must be true or false"


def _grace(value: Any) -> Optional[str]:
    """Validate ``{applies_to: [channels], until: HH:MM, business_days_after: N}``."""
    if not isinstance(value, dict) or set(value) != {"applies_to", "until", "business_days_after"}:
        return "must be {applies_to: [channels], until: HH:MM, business_days_after: N}"
    if not (isinstance(value["applies_to"], list) and value["applies_to"] and all(isinstance(c, str) and c for c in value["applies_to"])):
        return "applies_to must list filing channels, e.g. [\"court\"]"
    return _clock(value["until"]) or _positive_int(value["business_days_after"])


# Every known parameter and the validator of its value.
PARAM_CHECKS = {
    "unit": _choice(*UNITS),
    "amount": _positive_int,
    "start": _choice("next_day", "same_day"),
    "trigger_effective": _trigger,
    "non_business_weekdays": _weekdays,
    "holiday_scopes": _scopes,
    "combine": _choice("union", "seat_only"),
    "excluded_periods": _periods,
    "calendar_days_skip_excluded": _bool,
    "effect_on_months": _choice("none", "end_moves_after_period", "period_not_counted"),
    "month_anchor": _choice("same_day_number", "previous_day"),
    "missing_day": _choice("last_day_of_month", "first_day_next_month"),
    "end_if_non_business": _choice("next_business_day", "none"),
    "end_time": _clock,
    "grace": _grace,
}


# -- parameters -------------------------------------------------------------------

def _sourced(name: str, raw: Any, where: str) -> Sourced:
    """
    Parse and validate one parameter.

    Args:
        name (str): Parameter name.
        raw (Any): Its JSON value (``{value, src, quote}``).
        where (str): Location, for error messages.

    Returns:
        Sourced: The parameter.

    Raises:
        RulesError: Unknown name, wrong shape, invalid value, or missing source or quote.
    """
    if name not in PARAM_CHECKS:
        raise RulesError(f"{where}: unknown parameter {name!r} (known: {', '.join(PARAM_CHECKS)})")
    if not isinstance(raw, dict) or set(raw) != {"value", "src", "quote"}:
        raise RulesError(f"{where}: {name} must be {{value, src, quote}}")
    problem = PARAM_CHECKS[name](raw["value"])
    if problem:
        raise RulesError(f"{where}: {name} {problem}")
    src, quote = raw["src"], raw["quote"]
    if not (isinstance(src, str) and ID_EXACT.match(src) and src.startswith("A-")):
        raise RulesError(f"{where}: {name}.src must be a registered authority id (A-NNN)")
    if not (isinstance(quote, str) and quote.strip()):
        raise RulesError(f"{where}: {name}.quote must be the literal text that supports the value")
    return Sourced(raw["value"], src, quote)


def _params(raw: Any, where: str) -> dict[str, Sourced]:
    """
    Parse the ``params`` object of a regime or variant.

    Args:
        raw (Any): The JSON object.
        where (str): Location, for error messages.

    Returns:
        dict[str, Sourced]: The parameters by name.

    Raises:
        RulesError: Not an object, or an invalid parameter.
    """
    if not isinstance(raw, dict):
        raise RulesError(f"{where}: params must be an object")
    return {name: _sourced(name, value, where) for name, value in raw.items()}


def required_params(params: dict[str, Sourced]) -> list[str]:
    """
    Names of the parameters a computation needs, given the unit and the other choices.

    Args:
        params (dict[str, Sourced]): The parameters present.

    Returns:
        list[str]: The required parameter names, without duplicates.
    """
    unit = params["unit"].value if "unit" in params else None
    needed = ["unit", "amount"]
    if unit in ("business_days", "hours"):
        needed += list(BUSINESS_DAY_PARAMS)
    if unit in ("business_days", "calendar_days"):
        needed.append("start")
    if unit in ("calendar_days", "months", "years"):
        needed.append("end_if_non_business")
        if "end_if_non_business" in params and params["end_if_non_business"].value == "next_business_day":
            needed += list(BUSINESS_DAY_PARAMS)
    if unit in ("months", "years"):
        needed += ["month_anchor", "missing_day"]
        if "excluded_periods" in params and params["excluded_periods"].value:
            needed.append("effect_on_months")
    if "grace" in params:
        needed += [p for p in BUSINESS_DAY_PARAMS if p not in needed]
    if "holiday_scopes" in params:
        needed.append("combine")  # Holiday scopes are meaningless without saying whose holidays count.
    return list(dict.fromkeys(needed))


def check_complete(params: dict[str, Sourced], where: str) -> None:
    """
    Fail when a reading lacks a parameter the computation needs.

    Args:
        params (dict[str, Sourced]): The parameters of one reading.
        where (str): Location, for error messages.

    Raises:
        RulesError: Some required parameters are missing.
    """
    missing = [p for p in required_params(params) if p not in params]
    if missing:
        raise RulesError(f"{where}: missing parameters for unit {params.get('unit', Sourced('?', '', '')).value}: {', '.join(missing)}")
