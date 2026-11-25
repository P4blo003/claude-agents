"""The source-adapter contract, shared by every official source.

An adapter turns a ``Locator`` (what to fetch) and an ``as_of`` date (which
version) into a ``Retrieval``: the text, the version in force on that date,
the later versions, the official metadata and the states detected
(derogated, newer version, outdated consolidation, ...).

``compare`` re-checks a registered entry against a fresh retrieval. It is
shared by all adapters, so "what counts as a change" is defined once.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, Sequence

# Internal:
from ..registry.model import Authority, SourceRef, VersionInfo, most_severe
from .normalize import text_sha256




# ==============================
# CLASSES
# ==============================

@dataclass
class Locator:
    """
    What to retrieve. Which fields apply depends on ``kind``.

    Attributes:
        kind (str): Entry kind (``boe_block``, ``eu_celex``, ``web``...).
        id (str): BOE id, CELEX, TC resolution number or URL.
        block (Optional[str]): For ``boe_block``: the block id (``a30``, ``da1``...).
        path (Optional[str]): For ``file``: path relative to the matter folder.
        origin_url (Optional[str]): For ``file``: where the client downloaded it.
        citation (Optional[str]): For ``web`` and ``file`` only: how to cite it (agent- or user-supplied).
        verification (Optional[str]): For ``web`` only: ``full_text`` or ``partial``.
    """

    kind: str
    id: str = ""
    block: Optional[str] = None
    path: Optional[str] = None
    origin_url: Optional[str] = None
    citation: Optional[str] = None
    verification: Optional[str] = None


@dataclass
class Retrieval:
    """
    What an adapter retrieved for one unit.

    Attributes:
        kind (str): Entry kind.
        source (SourceRef): Where it comes from.
        citation (str): How to cite it, from the official metadata.
        version (VersionInfo): The version in force on ``as_of`` and the later ones.
        metadata (dict[str, Any]): Official metadata fields.
        metadata_origin (str): ``official_api``, ``official_page`` or ``user_supplied``.
        verification (str): Verification level reached.
        text (str): The unit's text.
        raw (Optional[bytes]): The raw response, to keep with the snapshot.
        raw_ext (str): File extension of the raw response.
        states (list[str]): States detected (derogated, newer version...).
        warnings (list[str]): Notes for the agent, in plain words.
    """

    kind: str
    source: SourceRef
    citation: str
    version: VersionInfo
    metadata: dict[str, Any]
    metadata_origin: str
    verification: str
    text: str
    raw: Optional[bytes] = None
    raw_ext: str = "bin"
    states: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class SourceAdapter(Protocol):
    """
    One official source.

    Attributes:
        kinds (Sequence[str]): The entry kinds this adapter retrieves.
    """

    kinds: Sequence[str]

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Fetch a unit in the version in force on a date.

        Args:
            locator (Locator): What to retrieve.
            as_of (dt.date): Date that decides the version.
            today (dt.date): The current date (to tell in-force from pending versions).

        Returns:
            Retrieval: The unit and everything detected about it.

        Raises:
            NotInForceError: Nothing was in force on ``as_of``.
            SourceError: The source failed or returned something unparseable.
        """
        ...


@dataclass(frozen=True)
class VersionCandidate:
    """
    One historical version of a unit, before selection.

    Attributes:
        id_norma (Optional[str]): The norm that gave the unit this wording.
        fecha_publicacion (Optional[str]): Publication date (ISO).
        fecha_vigencia (Optional[str]): Date of entry into force (ISO).
        payload (Any): Adapter-specific content of the version.
    """

    id_norma: Optional[str]
    fecha_publicacion: Optional[str]
    fecha_vigencia: Optional[str]
    payload: Any = None


@dataclass
class Comparison:
    """
    Result of comparing a registered entry with a fresh retrieval.

    Attributes:
        state (str): The most severe state found.
        details (list[str]): What changed, in plain words.
    """

    state: str
    details: list[str]




# ==============================
# FUNCTIONS
# ==============================

def locator_from_entry(entry: Authority) -> Locator:
    """
    Rebuild the locator of a registered entry (used by ``verify``).

    Args:
        entry (Authority): The registered entry.

    Returns:
        Locator: What to retrieve to re-check it.
    """
    if entry.kind == "file":
        return Locator(
            kind="file", path=entry.source.id, origin_url=entry.source.url_fetched or None,
            citation=entry.citation,
        )
    if entry.kind == "web":
        return Locator(kind="web", id=entry.source.id, citation=entry.citation, verification=entry.verification)
    return Locator(kind=entry.kind, id=entry.source.id, block=entry.source.block)


def iso(value: Optional[str]) -> Optional[str]:
    """
    Convert a compact date to ISO (``20151002`` → ``2015-10-02``).

    Args:
        value (Optional[str]): A date as the sources write it.

    Returns:
        Optional[str]: The ISO date; other values unchanged; None for empty values.
    """
    if value and len(value) >= 8 and value[:8].isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
    return value or None


def select_version(
    candidates: Sequence[VersionCandidate], as_of: dt.date, today: dt.date
) -> tuple[Optional[VersionCandidate], list[dict[str, Any]]]:
    """
    Pick the version in force on a date and describe the later ones.

    A version is in force from its ``fecha_vigencia`` (or, when missing, its
    ``fecha_publicacion``) until the next version starts.

    Args:
        candidates (Sequence[VersionCandidate]): Every version of the unit, in any order.
        as_of (dt.date): Date that decides the version.
        today (dt.date): The current date.

    Returns:
        tuple[Optional[VersionCandidate], list[dict[str, Any]]]: The version in force on ``as_of``
        (None if none was), and the later versions, each marked ``pending`` when it enters
        into force after ``today``.
    """

    def start(candidate: VersionCandidate) -> dt.date:
        value = candidate.fecha_vigencia or candidate.fecha_publicacion or "0001-01-01"
        return dt.date.fromisoformat(value)

    ordered = sorted(candidates, key=start)
    selected: Optional[VersionCandidate] = None
    later: list[dict[str, Any]] = []
    for candidate in ordered:
        if start(candidate) <= as_of:
            selected = candidate
        else:
            later.append(
                {
                    "id_norma": candidate.id_norma,
                    "fecha_publicacion": candidate.fecha_publicacion,
                    "fecha_vigencia": candidate.fecha_vigencia,
                    "pending": start(candidate) > today,
                }
            )
    return selected, later


def version_states(later_versions: Sequence[dict[str, Any]]) -> list[str]:
    """
    Derive the version states from the later versions.

    Args:
        later_versions (Sequence[dict[str, Any]]): As returned by ``select_version``.

    Returns:
        list[str]: ``newer_version`` and/or ``pending_vigencia``, or empty.
    """
    states = []
    if any(not v.get("pending") for v in later_versions):
        states.append("newer_version")
    if any(v.get("pending") for v in later_versions):
        states.append("pending_vigencia")
    return states


def compare(entry: Authority, fresh: Retrieval) -> Comparison:
    """
    Find what changed between a registered entry and a fresh retrieval at the same ``as_of``.

    Args:
        entry (Authority): The registered entry.
        fresh (Retrieval): A new retrieval of the same unit and date.

    Returns:
        Comparison: The most severe state and the details of every change.
    """
    states = list(fresh.states)
    details: list[str] = []
    same_version = (
        entry.version.id_norma == fresh.version.id_norma
        and entry.version.fecha_vigencia == fresh.version.fecha_vigencia
    )
    if not same_version:
        states.append("text_corrected")
        details.append(
            "the version in force on {as_of} is now {new} (registered: {old})".format(
                as_of=entry.as_of,
                new=fresh.version.id_norma or fresh.version.fecha_vigencia,
                old=entry.version.id_norma or entry.version.fecha_vigencia,
            )
        )
    elif text_sha256(fresh.text) != entry.snapshot.sha256_normalized:
        states.append("text_corrected")
        details.append("same version, but the official text differs from the snapshot")
    old_refs = {_ref_key(r) for r in entry.metadata.get("posterior_refs", [])}
    new_refs = [r for r in fresh.metadata.get("posterior_refs", []) if _ref_key(r) not in old_refs]
    if new_refs:
        states.append("new_posterior_ref")
        for ref in new_refs:
            details.append(f"new later reference: {ref.get('relacion', '?')} by {ref.get('id_norma', '?')} ({ref.get('texto', '')})")
    for version in fresh.version.later_versions:
        label = "pending (vacatio legis)" if version.get("pending") else "in force"
        details.append(f"later version {label}: {version.get('id_norma')} from {version.get('fecha_vigencia')}")
    if "derogated" in fresh.states:
        details.append(f"derogated (fecha_derogacion: {fresh.metadata.get('fecha_derogacion', 'unknown')})")
    if "annulled" in fresh.states:
        details.append("annulled according to the source")
    if "consolidation_outdated" in fresh.states:
        details.append(f"consolidation status: {fresh.metadata.get('estado_consolidacion')}")
    return Comparison(state=most_severe(states), details=details)


def _ref_key(ref: dict[str, Any]) -> tuple[str, str, str]:
    """
    Identity of a later reference, to tell new ones from known ones.

    Args:
        ref (dict[str, Any]): A later reference (``id_norma``, ``relacion``, ``texto``).

    Returns:
        tuple[str, str, str]: The fields that identify it.
    """
    return (str(ref.get("id_norma", "")), str(ref.get("relacion", "")), str(ref.get("texto", "")))
