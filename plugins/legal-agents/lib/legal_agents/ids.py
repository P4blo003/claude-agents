"""Matter-wide identifiers.

Every id is a prefix and a zero-padded number (``A-001``). Ids are numbered
across the matter and never reused, even after an entry is superseded.

=========  ===============================  ==================================
Prefix     Meaning                          Where it lives
=========  ===============================  ==================================
``H-``     fact (hecho)                     ``facts/FACTS.md``
``A-``     authority (norm, ruling, ...)    ``authorities/A-NNN.json``
``P-``     deadline (plazo)                 ``deadlines/P-NNN.json``
``D-``     decision                         ``DECISIONS.md``
``DOC-``   original document                ``EVIDENCE.md`` (``legal-matter docs-inventory``)
=========  ===============================  ==================================
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

# Internal:
from .atomic import create_exclusive




# ==============================
# CONSTANTS
# ==============================

PREFIXES = ("H", "A", "P", "D", "DOC")
ID_WIDTH = 3  # Minimum number of digits.

# An id is only recognized inside [brackets] or <!-- src: ... --> comments (see citations.py),
# so ordinary text such as a road name never counts. This pattern matches the id itself.
ID_PATTERN = re.compile(r"\b(H|A|P|D|DOC)-(\d{3,})\b")
ID_EXACT = re.compile(r"^(H|A|P|D|DOC)-(\d{3,})$")

# Upper bound of retries when other writers keep claiming the candidate ids.
MAX_ALLOCATION_ATTEMPTS = 1000




# ==============================
# FUNCTIONS
# ==============================

def format_id(prefix: str, number: int) -> str:
    """
    Build an id from its prefix and number.

    Args:
        prefix (str): One of ``PREFIXES``.
        number (int): Positive number.

    Returns:
        str: The id, e.g. ``A-007`` (at least three digits).

    Raises:
        ValueError: Unknown prefix or a number below 1.
    """
    if prefix not in PREFIXES:
        raise ValueError(f"unknown id prefix: {prefix}")
    if number < 1:
        raise ValueError("id numbers start at 1")
    return f"{prefix}-{number:0{ID_WIDTH}d}"


def parse_id(value: str) -> tuple[str, int]:
    """
    Split an id into its prefix and number.

    Args:
        value (str): An id such as ``A-007``.

    Returns:
        tuple[str, int]: The prefix and the number, e.g. ``("A", 7)``.

    Raises:
        ValueError: ``value`` is not a well-formed id.
    """
    match = ID_EXACT.match(value.strip())
    if not match:
        raise ValueError(f"not a valid id: {value!r}")
    return match.group(1), int(match.group(2))


def highest_number(names: Iterable[str], prefix: str) -> int:
    """
    Find the highest number already used by a prefix.

    Args:
        names (Iterable[str]): File names or ids to scan (``A-010.json``, ``A-003``...).
        prefix (str): The id prefix to look for.

    Returns:
        int: The highest number found, or 0 if none.
    """
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d{{3,}})\b")
    best = 0
    for name in names:
        match = pattern.match(name)
        if match:
            best = max(best, int(match.group(1)))
    return best


def allocate_file(
    directory: Path,
    prefix: str,
    suffix: str,
    content_for: Callable[[str], bytes],
    reserved: Optional[Iterable[str]] = None,
) -> str:
    """
    Claim the next free id by creating ``directory/<id><suffix>`` exclusively.

    The file is complete the moment it exists, because its content is built
    for the candidate id before the file is created.

    Args:
        directory (Path): Folder where the id files live.
        prefix (str): Id prefix (``A``, ``P``...).
        suffix (str): File suffix, e.g. ``.json``.
        content_for (Callable[[str], bytes]): Builds the file content for a candidate id.
        reserved (Optional[Iterable[str]]): Extra names that count as used.

    Returns:
        str: The id that was claimed.

    Raises:
        RuntimeError: No id could be claimed after ``MAX_ALLOCATION_ATTEMPTS`` tries.
    """
    directory.mkdir(parents=True, exist_ok=True)
    names = [p.name for p in directory.iterdir()]
    if reserved:
        names.extend(reserved)
    number = highest_number(names, prefix) + 1
    for _ in range(MAX_ALLOCATION_ATTEMPTS):
        candidate = format_id(prefix, number)
        try:
            create_exclusive(directory / f"{candidate}{suffix}", content_for(candidate))
            return candidate
        except FileExistsError:
            # Another writer took this id in the meantime: try the next one.
            number += 1
    raise RuntimeError(f"could not allocate a {prefix}- id in {directory}")
