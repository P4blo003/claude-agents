"""Locate the ``legal/`` workspace and its matters.

Layout (created by ``legal-matter init`` and ``legal-matter new``)::

    legal/
    ├── workspace.json            # marker + configuration
    ├── INDEX.md                  # generated
    └── <YYYY>-<NNN>-<slug>/      # one folder per matter
        ├── MATTER.md  matter.json  DECISIONS.md  DEADLINES.md  EVIDENCE.md
        ├── documents/  facts/  authorities/{snapshots,notes}/
        ├── deadlines/{regimes,calendars,requests}/  analysis/  drafts/  reviews/
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# Internal:
from .errors import WorkspaceError




# ==============================
# CONSTANTS
# ==============================

WORKSPACE_DIRNAME = "legal"
MARKER_NAME = "workspace.json"
PROJECT_ENV = "LEGAL_AGENTS_PROJECT"  # Optional override of the project root.

# Matter folder names: <YYYY>-<NNN>-<words>, e.g. 2026-001-fianza-alquiler.
MATTER_SLUG = re.compile(r"^\d{4}-\d{3}-[a-z0-9]+(?:-[a-z0-9]+)*$")

# Official hosts that ``legal-sources fetch`` / ``register web`` may download from.
# A host matches when it equals an entry or is a subdomain of it. The client can
# extend the list in legal/workspace.json; agents cannot edit that file.
DEFAULT_ALLOWED_HOSTS = (
    # State and EU
    "boe.es",
    "europa.eu",
    "tribunalconstitucional.es",
    "poderjudicial.es",
    "hacienda.gob.es",
    "aepd.es",
    "congreso.es",
    "senado.es",
    "lamoncloa.gob.es",
    # Regional official bulletins (DOGC, BOJA, BOCM, DOGV, BOPV, DOG, ...)
    "juntadeandalucia.es",
    "aragon.es",
    "asturias.es",
    "caib.es",
    "gobiernodecanarias.org",
    "cantabria.es",
    "jccm.es",
    "jcyl.es",
    "gencat.cat",
    "juntaex.es",
    "xunta.gal",
    "larioja.org",
    "bocm.es",
    "comunidad.madrid",
    "borm.es",
    "carm.es",
    "navarra.es",
    "euskadi.eus",
    "gva.es",
    "ceuta.es",
    "melilla.es",
)

# Non-MCP tools that publish content outside the project.
DEFAULT_OUTBOUND_TOOLS = ("Artifact",)




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class WorkspaceConfig:
    """
    Settings read from ``legal/workspace.json``.

    Attributes:
        stale_days (int): Days after which an authority's last check counts as stale.
        deadline_horizon_days (int): Deadlines due within this many days are reported as upcoming.
        allowed_hosts (tuple[str, ...]): Official domains that generic web retrieval may use.
        outbound_tools (tuple[str, ...]): Non-MCP tools treated as outbound actions.
    """

    stale_days: int = 30
    deadline_horizon_days: int = 15
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    outbound_tools: tuple[str, ...] = DEFAULT_OUTBOUND_TOOLS

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkspaceConfig":
        """
        Build the configuration from the parsed ``workspace.json``.

        Args:
            data (dict[str, Any]): The JSON object. Missing keys take their defaults.

        Returns:
            WorkspaceConfig: The validated configuration.

        Raises:
            WorkspaceError: A value has the wrong type or range.
        """
        def positive_int(key: str, default: int) -> int:
            value = data.get(key, default)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise WorkspaceError(f"workspace.json: '{key}' must be a positive integer")
            return value

        hosts = data.get("allowed_hosts", list(DEFAULT_ALLOWED_HOSTS))
        tools = data.get("outbound_tools", list(DEFAULT_OUTBOUND_TOOLS))
        for key, value in (("allowed_hosts", hosts), ("outbound_tools", tools)):
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                raise WorkspaceError(f"workspace.json: '{key}' must be a list of strings")
        return cls(
            stale_days=positive_int("stale_days", cls.stale_days),
            deadline_horizon_days=positive_int("deadline_horizon_days", cls.deadline_horizon_days),
            allowed_hosts=tuple(h.lower().lstrip(".") for h in hosts),
            outbound_tools=tuple(tools),
        )


@dataclass(frozen=True)
class MatterSettings:
    """
    Machine-readable matter data from ``matter.json``.

    Attributes:
        title (str): Short title of the matter.
        status (str): Matter status (``abierto``, ``cerrado``, ``escalado``...).
        area (str): Area of law.
        ccaa (str): Relevant autonomous community.
        vecindad_civil (str): The client's civil residence status (decides foral civil law).
        language (str): Language of the documents.
        timezone (str): IANA time zone of the matter (``Atlantic/Canary`` in the Canary Islands).
        confidential_terms (tuple[str, ...]): Terms that must never reach an external service.
        searchable_terms (tuple[str, ...]): Public names that may be searched although listed above.
        extra (dict[str, Any]): Any other key of the file.
    """

    title: str = ""
    status: str = "abierto"
    area: str = ""
    ccaa: str = ""
    vecindad_civil: str = ""
    language: str = "es"
    timezone: str = "Europe/Madrid"
    confidential_terms: tuple[str, ...] = ()
    searchable_terms: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatterSettings":
        """
        Build the settings from the parsed ``matter.json``.

        Args:
            data (dict[str, Any]): The JSON object. Missing keys take their defaults.

        Returns:
            MatterSettings: The validated settings.

        Raises:
            WorkspaceError: A value has the wrong type.
        """
        def text(key: str, default: str) -> str:
            value = data.get(key, default)
            if value is None:
                return default
            if not isinstance(value, str):
                raise WorkspaceError(f"matter.json: '{key}' must be a string")
            return value

        def terms(key: str) -> tuple[str, ...]:
            value = data.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise WorkspaceError(f"matter.json: '{key}' must be a list of strings")
            return tuple(v for v in value if v.strip())

        known = {
            "title", "status", "area", "ccaa", "vecindad_civil", "language",
            "timezone", "confidential_terms", "searchable_terms",
        }
        return cls(
            title=text("title", ""),
            status=text("status", "abierto"),
            area=text("area", ""),
            ccaa=text("ccaa", ""),
            vecindad_civil=text("vecindad_civil", ""),
            language=text("language", "es"),
            timezone=text("timezone", "Europe/Madrid"),
            confidential_terms=terms("confidential_terms"),
            searchable_terms=terms("searchable_terms"),
            extra={k: v for k, v in data.items() if k not in known},
        )


class Matter:
    """
    One matter folder (``legal/<YYYY>-<NNN>-<slug>/``) and its fixed layout.

    Args:
        path (Path): The matter folder.

    Attributes:
        path (Path): The matter folder.
        slug (str): The folder name, used as the matter's identifier.
    """

    # Folders every matter has (created by ``legal-matter new``).
    SUBFOLDERS = (
        "documents", "facts", "authorities/snapshots", "authorities/notes",
        "deadlines/regimes", "deadlines/calendars", "deadlines/requests",
        "analysis", "drafts", "reviews",
    )

    def __init__(self, path: Path) -> None:
        self.path = path
        self.slug = path.name

    # -- files -----------------------------------------------------------------
    @property
    def matter_md(self) -> Path:
        """Path: The human-readable brief (``MATTER.md``)."""
        return self.path / "MATTER.md"

    @property
    def matter_json(self) -> Path:
        """Path: The machine-readable settings (``matter.json``)."""
        return self.path / "matter.json"

    @property
    def decisions_md(self) -> Path:
        """Path: The decision log (``DECISIONS.md``)."""
        return self.path / "DECISIONS.md"

    @property
    def deadlines_md(self) -> Path:
        """Path: The generated deadlines table (``DEADLINES.md``)."""
        return self.path / "DEADLINES.md"

    @property
    def evidence_md(self) -> Path:
        """Path: The generated document inventory (``EVIDENCE.md``)."""
        return self.path / "EVIDENCE.md"

    @property
    def evidence_state(self) -> Path:
        """Path: The inventory state with the hashes of the originals (``.evidence.json``)."""
        return self.path / ".evidence.json"

    @property
    def facts_md(self) -> Path:
        """Path: The facts table (``facts/FACTS.md``)."""
        return self.facts_dir / "FACTS.md"

    # -- folders ---------------------------------------------------------------
    @property
    def documents_dir(self) -> Path:
        """Path: The client's originals."""
        return self.path / "documents"

    @property
    def facts_dir(self) -> Path:
        """Path: Facts, chronology and document notes."""
        return self.path / "facts"

    @property
    def authorities_dir(self) -> Path:
        """Path: The registry entries (``A-NNN.json``)."""
        return self.path / "authorities"

    @property
    def snapshots_dir(self) -> Path:
        """Path: Content-addressed texts of the authorities."""
        return self.authorities_dir / "snapshots"

    @property
    def notes_dir(self) -> Path:
        """Path: The researcher's notes."""
        return self.authorities_dir / "notes"

    @property
    def deadlines_dir(self) -> Path:
        """Path: Deadline records (``P-NNN.json``)."""
        return self.path / "deadlines"

    @property
    def regimes_dir(self) -> Path:
        """Path: Deadline regimes."""
        return self.deadlines_dir / "regimes"

    @property
    def calendars_dir(self) -> Path:
        """Path: Holiday calendars."""
        return self.deadlines_dir / "calendars"

    @property
    def requests_dir(self) -> Path:
        """Path: Deadline computation requests."""
        return self.deadlines_dir / "requests"

    @property
    def analysis_dir(self) -> Path:
        """Path: Memos and contract reviews."""
        return self.path / "analysis"

    @property
    def drafts_dir(self) -> Path:
        """Path: Documents drafted for the client."""
        return self.path / "drafts"

    @property
    def reviews_dir(self) -> Path:
        """Path: Adversarial reviews."""
        return self.path / "reviews"

    # -- helpers ---------------------------------------------------------------
    def settings(self) -> MatterSettings:
        """
        Read the matter's settings.

        Returns:
            MatterSettings: The settings from ``matter.json``, or the defaults if it does not exist yet.

        Raises:
            WorkspaceError: The file is unreadable or malformed.
        """
        if not self.matter_json.exists():
            return MatterSettings()
        data = _read_json(self.matter_json)
        if not isinstance(data, dict):
            raise WorkspaceError(f"{self.matter_json}: expected a JSON object")
        return MatterSettings.from_dict(data)

    def relative(self, path: Path) -> str:
        """
        Express a path relative to the matter folder.

        Args:
            path (Path): A path inside the matter folder.

        Returns:
            str: The relative path, POSIX style.

        Raises:
            ValueError: ``path`` is outside the matter folder.
        """
        return path.resolve().relative_to(self.path.resolve()).as_posix()

    def __repr__(self) -> str:
        return f"Matter({self.slug!r})"


class Workspace:
    """
    The ``legal/`` folder of a project.

    Args:
        project_root (Path): The project folder that contains ``legal/``.

    Attributes:
        project_root (Path): The project folder.
        legal_dir (Path): The ``legal/`` folder.
        marker (Path): ``legal/workspace.json``, whose presence marks a workspace.
    """

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.legal_dir = project_root / WORKSPACE_DIRNAME
        self.marker = self.legal_dir / MARKER_NAME

    @property
    def index_md(self) -> Path:
        """Path: The generated list of matters (``legal/INDEX.md``)."""
        return self.legal_dir / "INDEX.md"

    @classmethod
    def locate(cls, start: Optional[Path] = None) -> Optional["Workspace"]:
        """
        Find the workspace that contains a folder.

        ``$LEGAL_AGENTS_PROJECT`` overrides the search. Otherwise the search walks
        up from ``start`` until a folder contains ``legal/workspace.json``.

        Args:
            start (Optional[Path]): Where to start (default: the current directory).

        Returns:
            Optional[Workspace]: The workspace, or None when there is none.
        """
        override = os.environ.get(PROJECT_ENV)
        if override:
            candidate = cls(Path(override).expanduser().resolve())
            return candidate if candidate.marker.is_file() else None
        here = (start or Path.cwd()).resolve()
        for folder in (here, *here.parents):
            candidate = cls(folder)
            if candidate.marker.is_file():
                return candidate
        return None

    @classmethod
    def require(cls, start: Optional[Path] = None) -> "Workspace":
        """
        Find the workspace, like ``locate``, but fail when there is none.

        Args:
            start (Optional[Path]): Where to start (default: the current directory).

        Returns:
            Workspace: The workspace found.

        Raises:
            WorkspaceError: There is no workspace.
        """
        found = cls.locate(start)
        if found is None:
            raise WorkspaceError(
                "no legal workspace found (legal/workspace.json). Run `legal-matter init` "
                "in the project folder first."
            )
        return found

    def config(self) -> WorkspaceConfig:
        """
        Read the workspace configuration.

        Returns:
            WorkspaceConfig: The settings of ``legal/workspace.json``.

        Raises:
            WorkspaceError: The file is unreadable or malformed.
        """
        data = _read_json(self.marker)
        if not isinstance(data, dict):
            raise WorkspaceError(f"{self.marker}: expected a JSON object")
        return WorkspaceConfig.from_dict(data)

    def matters(self) -> list[Matter]:
        """
        List the matters of the workspace.

        Returns:
            list[Matter]: Every matter folder, sorted by slug.
        """
        if not self.legal_dir.is_dir():
            return []
        return [
            Matter(p) for p in sorted(self.legal_dir.iterdir())
            if p.is_dir() and MATTER_SLUG.match(p.name)
        ]

    def matter(self, slug: str) -> Matter:
        """
        Open a matter by its slug.

        Args:
            slug (str): The matter's folder name. A name, never a path.

        Returns:
            Matter: The matter.

        Raises:
            WorkspaceError: The slug is malformed or the matter does not exist.
        """
        if not MATTER_SLUG.match(slug):
            raise WorkspaceError(
                f"invalid matter slug {slug!r}: expected <YYYY>-<NNN>-<words>, e.g. 2026-001-alquiler"
            )
        matter = Matter(self.legal_dir / slug)
        if not matter.path.is_dir():
            raise WorkspaceError(f"matter not found: {slug}")
        return matter

    def matter_for_path(self, path: Path) -> Optional[Matter]:
        """
        Find the matter that contains a path.

        Args:
            path (Path): Any path; it is resolved first.

        Returns:
            Optional[Matter]: The matter, or None if the path is not inside one.
        """
        try:
            relative = path.resolve().relative_to(self.legal_dir.resolve())
        except ValueError:
            return None
        if not relative.parts or not MATTER_SLUG.match(relative.parts[0]):
            return None
        return Matter(self.legal_dir / relative.parts[0])




# ==============================
# FUNCTIONS
# ==============================

def _read_json(path: Path) -> Any:
    """
    Read a JSON file.

    Args:
        path (Path): File to read.

    Returns:
        Any: The parsed content.

    Raises:
        WorkspaceError: The file is missing, unreadable or not valid JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise WorkspaceError(f"missing file: {path}") from None
    except (OSError, ValueError) as exc:
        raise WorkspaceError(f"cannot read {path}: {exc}") from None
