"""Detect personal or confidential data in text that is about to leave the machine.

Used by the PreToolUse hook (WebSearch, WebFetch, network commands) and by
``legal-sources`` itself before any request (defence in depth).

This is a safety net, not a guarantee: it catches identifiers and the
matter's listed confidential terms, but a paraphrase gets through.
Findings name the *kind* of data, never the value.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
import urllib.parse
from typing import Iterable

# Internal:
from .sources.normalize import fold




# ==============================
# CONSTANTS
# ==============================

DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"  # Control letter by number % 23.
NIE_PREFIX = {"x": "0", "y": "1", "z": "2"}  # NIE prefix → digit for the control letter.
MIN_TERM_CHARS = 3  # Shorter confidential terms would match everywhere.

# Public identifiers that look like personal data (numbers, letter suffixes): removed before scanning.
_CANONICAL = [
    re.compile(r"boe-[a-z]-\d{4}-\d+"),
    re.compile(r"ecli:[a-z]{2}:[a-z0-9]+:\d{4}:[0-9a-z.]+"),
    re.compile(r"(?<![0-9a-z])[0-9]\d{4}[a-z]{1,2}\d{4}(?:-\d{8})?(?![0-9a-z])"),  # CELEX
    re.compile(r"(?<![0-9a-z])v\d{4}-\d{2}(?![0-9a-z])"),  # DGT rulings
    re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"),
    re.compile(r"(?<!\d)(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)"),  # YYYYMMDD
]
_DIGIT_SEPARATOR = re.compile(r"(?<=\d)[\s.\-/](?=\d)")
_DIGIT_LETTER_SEPARATOR = re.compile(r"(?<=\d)[\s.\-](?=[a-z](?![a-z0-9]))")
_DNI = re.compile(r"(?<![0-9a-z])(\d{8})([a-z])(?![0-9a-z])")
_NIE = re.compile(r"(?<![0-9a-z])([xyz])(\d{7})([a-z])(?![0-9a-z])")
_IBAN = re.compile(r"(?<![0-9a-z])([a-z]{2}\d{2}(?:\s?[0-9a-z]){10,30})(?![0-9a-z])")
_EMAIL = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}")
_PHONE = re.compile(r"(?<![0-9])(?:\+34|0034|34)?([6789]\d{8})(?![0-9])")




# ==============================
# FUNCTIONS
# ==============================

def _decode(text: str, rounds: int = 3) -> str:
    """
    Undo URL encoding repeatedly (``%2531`` → ``%31`` → ``1``).

    Args:
        text (str): Possibly URL-encoded text.
        rounds (int): Maximum number of decoding passes.

    Returns:
        str: The decoded text.
    """
    for _ in range(rounds):
        decoded = urllib.parse.unquote_plus(text)
        if decoded == text:
            break
        text = decoded
    return text


def _valid_dni(number: str, letter: str) -> bool:
    """
    Check the control letter of a DNI.

    Args:
        number (str): The eight digits.
        letter (str): The control letter.

    Returns:
        bool: True if the letter matches the number.
    """
    return DNI_LETTERS[int(number) % 23] == letter.upper()


def _valid_iban(candidate: str) -> bool:
    """
    Check an IBAN with the ISO 13616 mod-97 rule.

    Args:
        candidate (str): The IBAN, with or without spaces.

    Returns:
        bool: True if the length and the check digits are valid.
    """
    compact = re.sub(r"\s", "", candidate).upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


def _term_pattern(term: str) -> re.Pattern[str]:
    """
    Build the matcher of a confidential term.

    Args:
        term (str): The term, possibly with several words.

    Returns:
        re.Pattern[str]: A pattern over folded text that tolerates separators between the words.
    """
    words = [re.escape(w) for w in fold(term).split()]
    return re.compile(r"(?<![0-9a-z])" + r"[\s_\-.,]+".join(words) + r"(?![0-9a-z])")


def scan(text: str, confidential_terms: Iterable[str] = (), searchable_terms: Iterable[str] = ()) -> list[str]:
    """
    Find the kinds of sensitive data in outgoing text.

    The text is URL-decoded, folded (lowercase, no accents) and stripped of
    public legal identifiers before matching.

    Args:
        text (str): Text about to be sent to an external service (query, URL, command).
        confidential_terms (Iterable[str]): The matters' confidential terms.
        searchable_terms (Iterable[str]): Terms that may be searched even if listed as confidential.

    Returns:
        list[str]: Sorted kinds found (``DNI``, ``NIE``, ``IBAN``, ``email``...); empty if none.
    """
    folded = fold(_decode(text))
    findings: set[str] = set()

    if _EMAIL.search(folded):
        findings.add("email")

    stripped = folded
    for pattern in _CANONICAL:
        stripped = pattern.sub(" ", stripped)
    # Join digit groups ("12.345.678-Z" → "12345678z") so separators cannot hide an identifier.
    compact = _DIGIT_LETTER_SEPARATOR.sub("", _DIGIT_SEPARATOR.sub("", stripped))

    if any(_valid_dni(m.group(1), m.group(2)) for m in _DNI.finditer(compact)):
        findings.add("DNI")
    if any(_valid_dni(NIE_PREFIX[m.group(1)] + m.group(2), m.group(3)) for m in _NIE.finditer(compact)):
        findings.add("NIE")
    if any(_valid_iban(m.group(1)) for m in _IBAN.finditer(compact)):
        findings.add("IBAN")
    if _PHONE.search(compact):
        findings.add("teléfono")

    allowed = {fold(t).strip() for t in searchable_terms}
    for term in confidential_terms:
        key = fold(term).strip()
        if len(key) < MIN_TERM_CHARS or key in allowed:
            continue
        if _term_pattern(term).search(folded):
            findings.add("término confidencial del asunto")
    return sorted(findings)


def describe(findings: list[str]) -> str:
    """
    Render findings for a message.

    Args:
        findings (list[str]): Kinds returned by ``scan``.

    Returns:
        str: The kinds separated by commas.
    """
    return ", ".join(findings)
