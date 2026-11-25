"""Text normalization, hashing and literal-quote matching.

Snapshots are hashed after normalization, so a formatting change at the
source (whitespace, Unicode compatibility forms) does not look like a change
in the law, while any change in the words does.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import hashlib
import re
import unicodedata




# ==============================
# CONSTANTS
# ==============================

_WHITESPACE = re.compile(r"\s+")
_INVISIBLE = dict.fromkeys(map(ord, "­​‌‍﻿"), None)  # Soft hyphen, zero-width characters.
_QUOTE_EDGES = "«»“”„\"'‘’ "
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_APOSTROPHES = dict.fromkeys(map(ord, "‘’ʼ"), "'")

# Quotes shorter than this would prove nothing.
MIN_QUOTE_LENGTH = 8




# ==============================
# FUNCTIONS
# ==============================

def normalize_text(text: str) -> str:
    """
    Canonical form used for hashing and quote matching.

    Applies NFKC, removes invisible characters, unifies dashes and apostrophes,
    and collapses every run of whitespace into a single space.

    Args:
        text (str): Any text.

    Returns:
        str: The normalized text.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_INVISIBLE).translate(_DASHES).translate(_APOSTROPHES)
    return _WHITESPACE.sub(" ", text).strip()


def tidy_spaces(text: str) -> str:
    """
    Light normalization for text shown to people (citations).

    Applies NFKC and single spaces but keeps every other character as it is.

    Args:
        text (str): Any text.

    Returns:
        str: The tidied text.
    """
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", text)).strip()


def sha256_hex(data: bytes) -> str:
    """
    Hash bytes with SHA-256.

    Args:
        data (bytes): The bytes to hash.

    Returns:
        str: The hexadecimal digest.
    """
    return hashlib.sha256(data).hexdigest()


def text_sha256(text: str) -> str:
    """
    Hash a text after normalization.

    Args:
        text (str): The text.

    Returns:
        str: The hexadecimal SHA-256 of the normalized text.
    """
    return sha256_hex(normalize_text(text).encode("utf-8"))


def quote_in_text(quote: str, text: str) -> bool:
    """
    Check that a quote appears literally in a text (after normalization).

    Surrounding quotation marks and an ellipsis at either end are ignored, so
    «…el plazo concluirá…» matches.

    Args:
        quote (str): The quoted passage.
        text (str): The source text.

    Returns:
        bool: True if the quote appears; always False for quotes shorter than ``MIN_QUOTE_LENGTH``.
    """
    needle = normalize_text(quote).strip(_QUOTE_EDGES)
    for ellipsis in ("...", "…", "(...)", "[...]"):
        if needle.startswith(ellipsis):
            needle = needle[len(ellipsis):]
        if needle.endswith(ellipsis):
            needle = needle[: -len(ellipsis)]
    needle = needle.strip(_QUOTE_EDGES)
    if len(needle) < MIN_QUOTE_LENGTH:
        return False
    return needle in normalize_text(text)


def strip_accents(text: str) -> str:
    """
    Remove combining marks (``acción`` → ``accion``).

    Args:
        text (str): Any text.

    Returns:
        str: The text without diacritics.
    """
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def fold(text: str) -> str:
    """
    Fold a text for case- and accent-insensitive matching.

    Args:
        text (str): Any text.

    Returns:
        str: Lowercase, accent-free NFKC form.
    """
    return strip_accents(unicodedata.normalize("NFKC", text)).casefold()
