"""The authority entry: one citable unit (a provision, a ruling, a calendar...).

An ``A-NNN`` id stands for *one source, one part of it, at one version*: for
a consolidated law, a block (article) in the version that was in force on
``as_of``. Its metadata is built by ``legal-sources`` from the official
response, never typed by an agent. Its text lives in a content-addressed
snapshot under ``authorities/snapshots/``.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

# Internal:
from ..errors import RegistryError
from ..ids import ID_EXACT




# ==============================
# CONSTANTS
# ==============================

SCHEMA_VERSION = 1

KINDS = ("boe_block", "boe_norm", "boe_diario", "eu_celex", "tc", "web", "file")

# full_text: the whole unit was retrieved and stored · partial: only part of it
# metadata_only: the record exists, the content was not retrieved · user_supplied: a file the client gave us
VERIFICATION_LEVELS = ("full_text", "partial", "metadata_only", "user_supplied")

# official_api / official_page: built from the source's response · user_supplied: given by the client
METADATA_ORIGINS = ("official_api", "official_page", "user_supplied")

# Ordered from most to least severe; an entry's ``state`` is the most severe one found.
CHECK_STATES = (
    "derogated",
    "annulled",
    "text_corrected",
    "newer_version",
    "pending_vigencia",
    "new_posterior_ref",
    "consolidation_outdated",
    "unreachable",
    "not_checkable",
    "unchanged",
)

# States that make an authority unusable as a source.
BLOCKING_STATES = frozenset({"derogated", "annulled"})

# States that mean the law (or its official text) changed since registration.
CHANGE_STATES = frozenset(
    {
        "derogated",
        "annulled",
        "text_corrected",
        "newer_version",
        "pending_vigencia",
        "new_posterior_ref",
        "consolidation_outdated",
    }
)




# ==============================
# CLASSES
# ==============================

@dataclass
class SourceRef:
    """
    Where a unit comes from.

    Attributes:
        system (str): ``boe``, ``cellar``, ``tc``, ``web`` or ``file``.
        id (str): BOE id, CELEX, TC resolution number, URL or file path.
        block (Optional[str]): BOE block id (``a30``, ``da1``...), for article-level entries.
        url_fetched (str): The exact URL (or origin URL of a file) retrieved.
        url_eli (Optional[str]): European Legislation Identifier of the norm.
        url_html (Optional[str]): Human-readable page of the source.
    """

    system: str
    id: str
    block: Optional[str] = None
    url_fetched: str = ""
    url_eli: Optional[str] = None
    url_html: Optional[str] = None


@dataclass
class VersionInfo:
    """
    The version selected for ``as_of``, and the versions after it.

    Attributes:
        id_norma (Optional[str]): The norm that gave the unit this wording.
        fecha_publicacion (Optional[str]): Publication date of that wording (ISO).
        fecha_vigencia (Optional[str]): Date that wording entered into force (ISO).
        later_versions (list[dict[str, Any]]): Later wordings, each with ``pending`` when not yet in force.
    """

    id_norma: Optional[str] = None
    fecha_publicacion: Optional[str] = None
    fecha_vigencia: Optional[str] = None
    later_versions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SnapshotRef:
    """
    Where the stored text of a unit is.

    Attributes:
        text_path (str): Normalized text, relative to the matter folder.
        sha256_normalized (str): SHA-256 of the normalized text.
        raw_path (Optional[str]): The raw official response, relative to the matter folder.
        sha256_raw (Optional[str]): SHA-256 of the raw response.
    """

    text_path: str
    sha256_normalized: str
    raw_path: Optional[str] = None
    sha256_raw: Optional[str] = None


@dataclass
class CheckRecord:
    """
    Result of the last comparison with the official source.

    Attributes:
        at (str): When it was checked (``YYYY-MM-DDTHH:MM:SSZ``).
        tool_version (str): Version of the tools that checked it.
        state (str): One of ``CHECK_STATES``.
        details (list[str]): What was found, in plain words.
    """

    at: str
    tool_version: str
    state: str
    details: list[str] = field(default_factory=list)


@dataclass
class Authority:
    """
    One registry entry (``authorities/A-NNN.json``).

    Attributes:
        id (str): The entry id (``A-NNN``).
        kind (str): One of ``KINDS``.
        citation (str): How to cite it, from the official metadata.
        source (SourceRef): Where it comes from.
        as_of (str): Date that decided the version (ISO).
        as_of_reason (str): Why that date.
        version (VersionInfo): The version selected and the later ones.
        metadata (dict[str, Any]): Official metadata fields only.
        metadata_origin (str): One of ``METADATA_ORIGINS``.
        verification (str): One of ``VERIFICATION_LEVELS``.
        snapshot (SnapshotRef): The stored text.
        last_check (CheckRecord): The last comparison with the source.
        registered (dict[str, Any]): When, by whom and with which tool version it was registered.
        pinpoint (str): Exact part cited, e.g. ``art. 30.2``.
        status (str): ``active`` or ``superseded_by:A-NNN``.
        warnings (list[str]): Warnings printed at registration.
        schema (int): Schema version of the entry.
    """

    id: str
    kind: str
    citation: str
    source: SourceRef
    as_of: str
    as_of_reason: str
    version: VersionInfo
    metadata: dict[str, Any]
    metadata_origin: str
    verification: str
    snapshot: SnapshotRef
    last_check: CheckRecord
    registered: dict[str, Any]
    pinpoint: str = ""
    status: str = "active"
    warnings: list[str] = field(default_factory=list)
    schema: int = SCHEMA_VERSION

    # -- state helpers -----------------------------------------------------------
    @property
    def is_active(self) -> bool:
        """bool: True unless the entry was superseded."""
        return self.status == "active"

    @property
    def superseded_by(self) -> Optional[str]:
        """Optional[str]: The id of the entry that replaces this one, if any."""
        prefix = "superseded_by:"
        return self.status[len(prefix):] if self.status.startswith(prefix) else None

    @property
    def as_of_date(self) -> dt.date:
        """dt.date: The ``as_of`` date."""
        date = parse_iso_date(self.as_of)
        assert date is not None
        return date

    def derogation_date(self) -> Optional[dt.date]:
        """
        Date the whole norm was derogated, when the source reports it.

        Returns:
            Optional[dt.date]: The derogation date, or None if unknown or not derogated.
        """
        return parse_iso_date(self.metadata.get("fecha_derogacion"))

    def has_text(self) -> bool:
        """
        Whether the entry stores the unit's content.

        Returns:
            bool: False for metadata-only entries.
        """
        return self.verification != "metadata_only"

    # -- (de)serialization ---------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """
        Serialize the entry with a stable, readable key order (identity first).

        Returns:
            dict[str, Any]: The JSON-ready entry.
        """
        data = asdict(self)
        order = [
            "schema", "id", "kind", "status", "citation", "pinpoint", "source", "as_of",
            "as_of_reason", "version", "metadata", "metadata_origin", "verification",
            "snapshot", "last_check", "registered", "warnings",
        ]
        return {key: data[key] for key in order}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Authority":
        """
        Build and validate an entry from its JSON form.

        Args:
            data (dict[str, Any]): The parsed ``A-NNN.json``.

        Returns:
            Authority: The entry.

        Raises:
            RegistryError: Missing fields or invalid values.
        """
        if not isinstance(data, dict):
            raise RegistryError("authority entry must be a JSON object")
        try:
            entry = cls(
                id=data["id"],
                kind=data["kind"],
                citation=data["citation"],
                source=SourceRef(**data["source"]),
                as_of=data["as_of"],
                as_of_reason=data["as_of_reason"],
                version=VersionInfo(**data["version"]),
                metadata=dict(data.get("metadata") or {}),
                metadata_origin=data["metadata_origin"],
                verification=data["verification"],
                snapshot=SnapshotRef(**data["snapshot"]),
                last_check=CheckRecord(**data["last_check"]),
                registered=dict(data["registered"]),
                pinpoint=data.get("pinpoint", ""),
                status=data.get("status", "active"),
                warnings=list(data.get("warnings") or []),
                schema=int(data.get("schema", SCHEMA_VERSION)),
            )
        except (KeyError, TypeError) as exc:
            raise RegistryError(f"malformed authority entry: {exc}") from None
        entry.validate()
        return entry

    def validate(self) -> None:
        """
        Check the entry against the schema.

        Raises:
            RegistryError: One or more fields are invalid (all problems are listed).
        """
        problems = []
        if not ID_EXACT.match(self.id) or not self.id.startswith("A-"):
            problems.append(f"id {self.id!r} is not an A- id")
        if self.kind not in KINDS:
            problems.append(f"unknown kind {self.kind!r}")
        if self.verification not in VERIFICATION_LEVELS:
            problems.append(f"unknown verification level {self.verification!r}")
        if self.metadata_origin not in METADATA_ORIGINS:
            problems.append(f"unknown metadata origin {self.metadata_origin!r}")
        if self.last_check.state not in CHECK_STATES:
            problems.append(f"unknown check state {self.last_check.state!r}")
        if not (self.status == "active" or self.superseded_by):
            problems.append(f"invalid status {self.status!r}")
        if self.schema != SCHEMA_VERSION:
            problems.append(f"unsupported schema version {self.schema}")
        try:
            parse_iso_date(self.as_of)
        except RegistryError as exc:
            problems.append(str(exc))
        if problems:
            raise RegistryError(f"{self.id}: " + "; ".join(problems))




# ==============================
# FUNCTIONS
# ==============================

def most_severe(states: list[str]) -> str:
    """
    Pick the most severe of several check states.

    Args:
        states (list[str]): States found (any order, duplicates allowed).

    Returns:
        str: The most severe state, or ``unchanged`` if there are none.
    """
    present = [s for s in CHECK_STATES if s in states]
    return present[0] if present else "unchanged"


def parse_iso_date(value: Optional[str]) -> Optional[dt.date]:
    """
    Parse a date written ``YYYY-MM-DD`` or ``YYYYMMDD``.

    Args:
        value (Optional[str]): The date, or None.

    Returns:
        Optional[dt.date]: The date, or None when ``value`` is empty.

    Raises:
        RegistryError: The value is not a valid date.
    """
    if not value:
        return None
    text = value.strip()
    try:
        if len(text) == 8 and text.isdigit():
            return dt.date(int(text[:4]), int(text[4:6]), int(text[6:]))
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        raise RegistryError(f"invalid date: {value!r}") from None
