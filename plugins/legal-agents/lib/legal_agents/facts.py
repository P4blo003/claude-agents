"""Read the facts table (``facts/FACTS.md``) written by case-paralegal.

Table format (the template's header, in Spanish)::

    | Id | Fecha | Hecho | Fuente | Estado |
    |----|-------|-------|--------|--------|
    | H-001 | 2026-11-20 | Notificación de la resolución | DOC-002, p. 1 | documentado |

``Fecha`` is ``YYYY-MM-DD`` (optionally ``YYYY-MM-DD HH:MM``) or empty. ``Estado`` is one of
``documentado``, ``declarado por el cliente``, ``controvertido``, ``por probar``, ``corregido``
(a corrected fact keeps its row and id; its ``Hecho`` cell starts with ``[CORREGIDO → H-NNN]``).
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import re
from dataclasses import dataclass
from typing import Optional

# Internal:
from .errors import RulesError
from .workspace import Matter




# ==============================
# CONSTANTS
# ==============================

FACT_STATUSES = ("documentado", "declarado por el cliente", "controvertido", "por probar", "corregido")

_ROW = re.compile(r"^\|\s*(H-\d{3,})\s*\|(.*)\|\s*$")
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?$")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Fact:
    """
    One row of the facts table.

    Attributes:
        id (str): The fact id (``H-NNN``).
        date (Optional[dt.date]): Date of the fact, if known.
        time (Optional[str]): Time ``HH:MM``, when it matters.
        text (str): What happened.
        source (str): The document and page, or the client's statement.
        status (str): One of ``FACT_STATUSES``.
    """

    id: str
    date: Optional[dt.date]
    time: Optional[str]
    text: str
    source: str
    status: str

    @property
    def documented(self) -> bool:
        """bool: True when a document the paralegal inspected shows the fact."""
        return self.status == "documentado"




# ==============================
# FUNCTIONS
# ==============================

def parse_facts(markdown: str) -> dict[str, Fact]:
    """
    Parse the facts table.

    Args:
        markdown (str): Content of ``facts/FACTS.md``.

    Returns:
        dict[str, Fact]: The facts by id. Rows that are not fact rows are ignored.

    Raises:
        RulesError: A row has an impossible date or time (e.g. ``2026-02-30`` or ``25:00``).
    """
    facts: dict[str, Fact] = {}
    for line in markdown.splitlines():
        match = _ROW.match(line.strip())
        if not match:
            continue
        fact_id = match.group(1)
        cells = [c.strip() for c in match.group(2).split("|")]
        while len(cells) < 4:
            cells.append("")
        date_cell, text, source, status = cells[0], cells[1], cells[2], cells[-1].lower()
        date: Optional[dt.date] = None
        time: Optional[str] = None
        date_match = _DATE.match(date_cell)
        if date_match:
            try:
                date = dt.date.fromisoformat(date_match.group(1))
                if date_match.group(2):
                    time = dt.time.fromisoformat(date_match.group(2)).strftime("%H:%M")
            except ValueError:
                raise RulesError(f"{fact_id} in facts/FACTS.md has an impossible date or time: {date_cell!r}") from None
        facts[fact_id] = Fact(fact_id, date, time, text, source, status)
    return facts


def load_facts(matter: Matter) -> dict[str, Fact]:
    """
    Read the facts of a matter.

    Args:
        matter (Matter): The matter.

    Returns:
        dict[str, Fact]: The facts by id (empty if the table does not exist yet).
    """
    try:
        return parse_facts(matter.facts_md.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def require_dated_fact(facts: dict[str, Fact], fact_id: str) -> Fact:
    """
    Get a fact that must exist and have a date.

    Args:
        facts (dict[str, Fact]): The facts by id.
        fact_id (str): The fact to get.

    Returns:
        Fact: The fact.

    Raises:
        RulesError: The fact does not exist or has no date.
    """
    fact = facts.get(fact_id)
    if fact is None:
        raise RulesError(f"{fact_id} is not in facts/FACTS.md")
    if fact.date is None:
        raise RulesError(f"{fact_id} has no date (YYYY-MM-DD) in facts/FACTS.md")
    return fact
