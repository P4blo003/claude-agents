"""Check that every (src, quote) pair used by a deadline is backed by the registry."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
from typing import Iterable, Protocol

# Internal:
from ..errors import RegistryError
from ..registry.model import BLOCKING_STATES, CHANGE_STATES
from ..registry.store import AuthorityStore
from ..sources.normalize import quote_in_text




# ==============================
# CLASSES
# ==============================

class SourceVerifier(Protocol):
    """
    Judges whether an authority can back a rule.
    """

    def problems(self, src: str, quote: str) -> list[str]:
        """
        Find blocking problems with a source and a quote.

        Args:
            src (str): Authority id.
            quote (str): Literal text that should appear in it.

        Returns:
            list[str]: Blocking problems (empty when the quote is backed by a usable authority).
        """
        ...

    def warnings(self, src: str) -> list[str]:
        """
        Find non-blocking notes about an authority (newer version, outdated consolidation...).

        Args:
            src (str): Authority id.

        Returns:
            list[str]: The notes (empty if none).
        """
        ...


class RegistrySourceVerifier:
    """
    ``SourceVerifier`` backed by a matter's registry and its snapshots.

    Args:
        store (AuthorityStore): The matter's registry.
    """

    def __init__(self, store: AuthorityStore) -> None:
        self.store = store
        self._texts: dict[str, str] = {}

    def _text(self, src: str) -> str:
        """
        Read an authority's snapshot once and keep it.

        Args:
            src (str): Authority id.

        Returns:
            str: The snapshot text.

        Raises:
            RegistryError: The entry or its snapshot is missing.
        """
        if src not in self._texts:
            entry = self.store.get(src)
            self._texts[src] = self.store.snapshot_text(entry)
        return self._texts[src]

    def problems(self, src: str, quote: str) -> list[str]:
        """
        Find blocking problems with a source and a quote.

        Args:
            src (str): Authority id.
            quote (str): Literal text that should appear in it.

        Returns:
            list[str]: Blocking problems: missing, superseded, metadata-only, derogated or
            annulled authority, no text, or a quote that is not in the text.
        """
        try:
            entry = self.store.get(src)
        except RegistryError as exc:
            return [str(exc)]
        if not entry.is_active:
            return [f"{src} is superseded by {entry.superseded_by}"]
        if entry.verification == "metadata_only":
            return [f"{src} is metadata-only: it has no text to quote"]
        if entry.last_check.state in BLOCKING_STATES:
            return [f"{src} is {entry.last_check.state} according to its last check"]
        try:
            text = self._text(src)
        except RegistryError as exc:
            return [str(exc)]
        if not text.strip():
            return [f"{src} has no extracted text, so the quote cannot be checked"]
        if not quote_in_text(quote, text):
            return [f"quote not found in {src}: «{quote[:90]}»"]
        return []

    def warnings(self, src: str) -> list[str]:
        """
        Find non-blocking notes about an authority.

        Args:
            src (str): Authority id.

        Returns:
            list[str]: A note when its last check found a non-blocking change.
        """
        try:
            entry = self.store.get(src)
        except RegistryError:
            return []
        if entry.last_check.state in CHANGE_STATES - BLOCKING_STATES:
            return [f"{src}: last check found '{entry.last_check.state}'"]
        return []




# ==============================
# FUNCTIONS
# ==============================

def verify_pairs(verifier: SourceVerifier, pairs: Iterable[tuple[str, str, str]]) -> tuple[list[str], list[str]]:
    """
    Check many (where, src, quote) triples.

    Args:
        verifier (SourceVerifier): Judges each source.
        pairs (Iterable[tuple[str, str, str]]): Location, authority id and quote of each rule.

    Returns:
        tuple[list[str], list[str]]: Errors (with their location) and warnings (one per authority).
    """
    errors: list[str] = []
    warnings: list[str] = []
    seen_warnings: set[str] = set()
    for where, src, quote in pairs:
        errors.extend(f"{where}: {p}" for p in verifier.problems(src, quote))
        if src not in seen_warnings:
            seen_warnings.add(src)
            warnings.extend(verifier.warnings(src))
    return errors, warnings
