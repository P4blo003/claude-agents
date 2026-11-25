"""Holiday calendars by scope, every holiday backed by a quote.

``deadlines/calendars/<id>.json``::

    {
      "schema": 1,
      "id": "2026-madrid",
      "title": "Festivos 2026 aplicables en Madrid capital",
      "src": "A-010",                                  # default source for the holidays
      "covers": [{"scope": "national", "year": 2026},
                 {"scope": "regional:es-md", "year": 2026},
                 {"scope": "local:madrid", "year": 2026}],
      "holidays": [
        {"date": "2026-01-01", "scope": "national", "name": "Año Nuevo", "quote": "1 de enero, Año Nuevo"},
        {"date": "2026-05-15", "scope": "local:madrid", "name": "San Isidro", "src": "A-012", "quote": "…"}
      ]
    }

``covers`` says which scopes and years the file is complete for. A deadline
that touches a scope and year no loaded calendar covers is not computed.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Internal:
from ..errors import RulesError
from ..ids import ID_EXACT
from ..sources.normalize import sha256_hex
from .regime import FILE_ID, SCHEMA_VERSION




# ==============================
# CONSTANTS
# ==============================

# national | regional:<code> | local:<municipality>
SCOPE = re.compile(r"^(national|regional:[a-z0-9-]+|local:[a-z0-9-]+)$")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Holiday:
    """
    One sourced holiday.

    Attributes:
        date (dt.date): The day.
        scope (str): ``national``, ``regional:<code>`` or ``local:<municipality>``.
        name (str): Name of the holiday.
        src (str): The registered authority that lists it.
        quote (str): The literal text of that authority that lists it.
    """

    date: dt.date
    scope: str
    name: str
    src: str
    quote: str


@dataclass
class HolidayCalendar:
    """
    A loaded calendar.

    Attributes:
        id (str): Calendar id (its file name).
        title (str): What it covers, in words.
        covers (set[tuple[str, int]]): (scope, year) pairs the calendar is complete for.
        holidays (list[Holiday]): The holidays.
        sha256 (str): Hash of the file (to detect changes).
    """

    id: str
    title: str
    covers: set[tuple[str, int]]
    holidays: list[Holiday]
    sha256: str




# ==============================
# FUNCTIONS
# ==============================

def normalize_scope(scope: str) -> str:
    """
    Normalize a scope for comparison.

    Args:
        scope (str): A scope as written in a file or request.

    Returns:
        str: The scope, stripped and lowercase.
    """
    return scope.strip().lower()


def _source_id(value: Any, where: str) -> str:
    """
    Accept only a registered authority id.

    Args:
        value (Any): The ``src`` value.
        where (str): Location, for error messages.

    Returns:
        str: The id.

    Raises:
        RulesError: The value is not an ``A-NNN`` id.
    """
    if not (isinstance(value, str) and ID_EXACT.match(value) and value.startswith("A-")):
        raise RulesError(f"{where}: src must be a registered authority id (A-NNN)")
    return value


def load_calendar(directory: Path, calendar_id: str) -> HolidayCalendar:
    """
    Load and validate a calendar file.

    Args:
        directory (Path): The calendars folder.
        calendar_id (str): Calendar id.

    Returns:
        HolidayCalendar: The calendar.

    Raises:
        RulesError: Invalid id, missing file, invalid JSON or schema, empty ``covers``,
            or a holiday outside ``covers`` or without a quote or source.
    """
    if not FILE_ID.match(calendar_id):
        raise RulesError(f"invalid calendar id {calendar_id!r}")
    path = directory / f"{calendar_id}.json"
    try:
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
    except FileNotFoundError:
        raise RulesError(f"calendar not found: deadlines/calendars/{calendar_id}.json") from None
    except ValueError as exc:
        raise RulesError(f"deadlines/calendars/{calendar_id}.json: invalid JSON ({exc})") from None
    where = f"calendar {calendar_id}"
    if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION or data.get("id") != calendar_id:
        raise RulesError(f"{where}: expected \"schema\": {SCHEMA_VERSION} and \"id\": {calendar_id!r}")
    default_src = data.get("src")
    covers: set[tuple[str, int]] = set()
    for entry in data.get("covers", []) or []:
        scope = normalize_scope(str((entry or {}).get("scope", "")))
        year = (entry or {}).get("year")
        if not SCOPE.match(scope) or not isinstance(year, int):
            raise RulesError(f"{where}: each covers entry needs scope (national | regional:<code> | local:<name>) and year")
        covers.add((scope, year))
    if not covers:
        raise RulesError(f"{where}: 'covers' is empty — say which scopes and years this calendar is complete for")
    holidays: list[Holiday] = []
    for index, raw in enumerate(data.get("holidays", []) or []):
        here = f"{where} holiday #{index + 1}"
        if not isinstance(raw, dict):
            raise RulesError(f"{here}: expected an object")
        try:
            date = dt.date.fromisoformat(str(raw.get("date", "")))
        except ValueError:
            raise RulesError(f"{here}: date must be YYYY-MM-DD") from None
        scope = normalize_scope(str(raw.get("scope", "")))
        if (scope, date.year) not in covers:
            raise RulesError(f"{here}: {scope} {date.year} is not in 'covers'")
        quote = raw.get("quote")
        if not (isinstance(quote, str) and quote.strip()):
            raise RulesError(f"{here}: quote must be the literal text that lists this holiday")
        holidays.append(Holiday(date, scope, str(raw.get("name", "")), _source_id(raw.get("src", default_src), here), quote))
    return HolidayCalendar(
        id=calendar_id, title=str(data.get("title", calendar_id)), covers=covers, holidays=holidays,
        sha256=sha256_hex(raw_bytes),
    )
