"""The ``art/`` workspace of a project and its assets.

Layout::

    art/
    ├── workspace.json      # Unity project, render pipeline, Blender binary
    ├── pipeline.json       # the technical contract (budgets, naming, export), approved at G1
    ├── ART-BIBLE.md  DECISIONS.md  INDEX.md (generated)
    ├── source/AST-NNN/     # imported originals: read-only, hashed
    ├── kits/               # modular kits, trim sheets, shared atlases
    └── assets/AST-NNN-<slug>/
        ├── BRIEF.md  asset.json (CLI-managed)
        └── refs/ work/ textures/ export/ reports/ reviews/ notes/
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
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

# Internal:
from .atomic import write_json_atomic
from .errors import WorkspaceError




# ==============================
# CONSTANTS
# ==============================

ART_DIR = "art"
WORKSPACE_FILE = "workspace.json"
PIPELINE_FILE = "pipeline.json"

# Folders of every asset, in the order they are created.
ASSET_FOLDERS = ("refs", "work", "textures", "export", "reports", "reviews", "notes")

# Production stages of an asset, in order. The coordinator moves an asset forward after each gate.
STAGES = ("brief", "blockout", "mesh", "surfacing", "rig", "animation", "export", "done")

ASSET_ID = re.compile(r"^AST-\d{3,}$")
ASSET_DIR = re.compile(r"^(AST-\d{3,})-([a-z0-9]+(?:-[a-z0-9]+)*)$")

# Work files: <slug>_v001.blend, never overwritten.
WORK_FILE = re.compile(r"^(?P<stem>.+)_v(?P<n>\d{3,})\.blend$")

# Reports: <prefix>-<UTC timestamp>[-<counter>].json (the counter separates reports of the same second).
REPORT_FILE = re.compile(r"^(?P<prefix>[a-z]+)-(?P<ts>\d{8}T\d{6}Z)(?:-(?P<n>\d+))?\.json$")

# Where Blender usually lives when it is not on the PATH.
DEFAULT_BLENDER_PATHS = (
    "/Applications/Blender.app/Contents/MacOS/Blender",
    "/usr/bin/blender",
    "/snap/bin/blender",
    "C:\\Program Files\\Blender Foundation\\Blender\\blender.exe",
)




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class WorkspaceConfig:
    """
    Settings in ``art/workspace.json``.

    Attributes:
        unity_project (Optional[str]): Path of the Unity project (absolute or relative to the project).
        unity_version (Optional[str]): Unity editor version, e.g. ``6000.0.30f1``.
        render_pipeline (str): Unity render pipeline. Only ``URP`` is supported.
        blender_bin (Optional[str]): Blender binary for headless runs.
        unity_art_folder (str): Folder under the Unity ``Assets/`` where ``art-export deliver`` copies assets.
        language (str): Language of the work documents.
    """

    unity_project: Optional[str] = None
    unity_version: Optional[str] = None
    render_pipeline: str = "URP"
    blender_bin: Optional[str] = None
    unity_art_folder: str = "Art"
    language: str = "es"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkspaceConfig":
        """
        Build the configuration from the JSON object.

        Args:
            data (dict[str, Any]): Content of ``workspace.json``.

        Returns:
            WorkspaceConfig: The configuration.

        Raises:
            WorkspaceError: Unsupported render pipeline or a malformed field.
        """
        pipeline = str(data.get("render_pipeline") or "URP").upper()
        if pipeline != "URP":
            raise WorkspaceError(f"render_pipeline {pipeline!r} is not supported (only URP)")
        folder = str(data.get("unity_art_folder") or "Art").strip("/\\")
        if not folder or ".." in Path(folder).parts:
            raise WorkspaceError("unity_art_folder must be a folder inside Assets/")
        return cls(
            unity_project=data.get("unity_project") or None,
            unity_version=data.get("unity_version") or None,
            render_pipeline=pipeline,
            blender_bin=data.get("blender_bin") or None,
            unity_art_folder=folder,
            language=str(data.get("language") or "es"),
        )


@dataclass(frozen=True)
class Asset:
    """
    One asset folder, ``art/assets/AST-NNN-<slug>/``.

    Attributes:
        path (Path): The asset folder.
        id (str): ``AST-NNN``.
        slug (str): The slug part of the folder name.
    """

    path: Path
    id: str
    slug: str

    @property
    def name(self) -> str:
        """str: Folder name, ``AST-NNN-<slug>``."""
        return self.path.name

    @property
    def meta_file(self) -> Path:
        """Path: ``asset.json`` (managed by ``art-asset``)."""
        return self.path / "asset.json"

    def folder(self, name: str) -> Path:
        """
        One of the asset's standard folders.

        Args:
            name (str): ``work``, ``reports``...

        Returns:
            Path: The folder (it may not exist).
        """
        return self.path / name

    def meta(self) -> dict[str, Any]:
        """
        Read ``asset.json``.

        Returns:
            dict[str, Any]: The asset's metadata.

        Raises:
            WorkspaceError: The file is missing or is not a JSON object.
        """
        try:
            data = json.loads(self.meta_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise WorkspaceError(f"{self.name}: asset.json is missing") from None
        except json.JSONDecodeError as exc:
            raise WorkspaceError(f"{self.name}: asset.json is not valid JSON ({exc})") from None
        if not isinstance(data, dict):
            raise WorkspaceError(f"{self.name}: asset.json must be a JSON object")
        return data

    def save_meta(self, data: dict[str, Any]) -> None:
        """
        Write ``asset.json`` atomically.

        Args:
            data (dict[str, Any]): The metadata.
        """
        write_json_atomic(self.meta_file, data)

    def work_files(self) -> list[Path]:
        """
        Versioned work files, oldest first.

        Returns:
            list[Path]: ``work/<slug>_vNNN.blend`` files sorted by version.
        """
        found = []
        for path in self.folder("work").glob("*.blend"):
            match = WORK_FILE.match(path.name)
            if match:
                found.append((int(match.group("n")), path))
        return [p for _, p in sorted(found)]

    def latest_work(self) -> Optional[Path]:
        """Optional[Path]: The newest work file, or None."""
        files = self.work_files()
        return files[-1] if files else None

    def next_work(self) -> Path:
        """
        The path of the next work version (not created).

        Returns:
            Path: ``work/<slug>_vNNN.blend`` with the next free number.
        """
        files = self.work_files()
        number = int(WORK_FILE.match(files[-1].name).group("n")) + 1 if files else 1  # type: ignore[union-attr]
        return self.folder("work") / f"{self.slug}_v{number:03d}.blend"

    def reports(self, prefix: str) -> list[Path]:
        """
        Report files of one kind, oldest first (by the UTC timestamp in the name, then the counter).

        Args:
            prefix (str): ``stats`` or ``audit``.

        Returns:
            list[Path]: The files (names that do not follow the pattern are ignored).
        """
        found = []
        for path in self.folder("reports").glob(f"{prefix}-*.json"):
            match = REPORT_FILE.match(path.name)
            if match and match.group("prefix") == prefix:
                found.append(((match.group("ts"), int(match.group("n") or 1)), path))
        return [p for _, p in sorted(found)]

    def latest_report(self, prefix: str) -> Optional[Path]:
        """
        The newest report of one kind.

        Args:
            prefix (str): ``stats`` or ``audit``.

        Returns:
            Optional[Path]: The file, or None.
        """
        files = self.reports(prefix)
        return files[-1] if files else None


class Workspace:
    """
    The ``art/`` workspace of a project.

    Attributes:
        project_dir (Path): The project folder.
    """

    def __init__(self, project_dir: Path) -> None:
        """
        Args:
            project_dir (Path): The project folder (the parent of ``art/``).
        """
        self.project_dir = Path(project_dir).resolve()

    # -- paths -------------------------------------------------------------------
    @property
    def art_dir(self) -> Path:
        """Path: ``art/``."""
        return self.project_dir / ART_DIR

    @property
    def workspace_file(self) -> Path:
        """Path: ``art/workspace.json``."""
        return self.art_dir / WORKSPACE_FILE

    @property
    def pipeline_file(self) -> Path:
        """Path: ``art/pipeline.json``."""
        return self.art_dir / PIPELINE_FILE

    @property
    def assets_dir(self) -> Path:
        """Path: ``art/assets/``."""
        return self.art_dir / "assets"

    @property
    def source_dir(self) -> Path:
        """Path: ``art/source/`` (imported originals)."""
        return self.art_dir / "source"

    @property
    def kits_dir(self) -> Path:
        """Path: ``art/kits/``."""
        return self.art_dir / "kits"

    @property
    def index_file(self) -> Path:
        """Path: ``art/INDEX.md`` (generated)."""
        return self.art_dir / "INDEX.md"

    @property
    def numbers_dir(self) -> Path:
        """Path: ``art/.asset-numbers/`` (one empty file per allocated id)."""
        return self.art_dir / ".asset-numbers"

    def exists(self) -> bool:
        """bool: Whether ``art/workspace.json`` exists."""
        return self.workspace_file.is_file()

    @classmethod
    def find(cls, start: Optional[Path] = None) -> "Workspace":
        """
        Locate the workspace from a folder upwards (like git does).

        Args:
            start (Optional[Path]): Where to start (default: ``$CLAUDE_PROJECT_DIR`` or the current directory).

        Returns:
            Workspace: The workspace.

        Raises:
            WorkspaceError: No ``art/workspace.json`` in the folder or its parents.
        """
        here = Path(start or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
        for folder in (here, *here.parents):
            if (folder / ART_DIR / WORKSPACE_FILE).is_file():
                return cls(folder)
        raise WorkspaceError("no art/workspace.json here or in a parent folder; run `art-asset init` first")

    # -- configuration -------------------------------------------------------------
    def config(self) -> WorkspaceConfig:
        """
        Read ``workspace.json``.

        Returns:
            WorkspaceConfig: The configuration.

        Raises:
            WorkspaceError: Missing or invalid file.
        """
        try:
            data = json.loads(self.workspace_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise WorkspaceError("art/workspace.json is missing; run `art-asset init`") from None
        except json.JSONDecodeError as exc:
            raise WorkspaceError(f"art/workspace.json is not valid JSON ({exc})") from None
        if not isinstance(data, dict):
            raise WorkspaceError("art/workspace.json must be a JSON object")
        return WorkspaceConfig.from_dict(data)

    def unity_project(self) -> Optional[Path]:
        """
        The Unity project folder, if configured.

        Returns:
            Optional[Path]: The resolved folder, or None.
        """
        raw = self.config().unity_project
        if not raw:
            return None
        path = Path(raw).expanduser()
        return (path if path.is_absolute() else self.project_dir / path).resolve()

    def blender_binary(self) -> Path:
        """
        Find the Blender binary for headless runs.

        Order: ``blender_bin`` in workspace.json, ``$BLENDER_BIN``, ``blender`` on the PATH, usual install paths.

        Returns:
            Path: The binary.

        Raises:
            BlenderError: Not found.
        """
        from .errors import BlenderError

        candidates = [self.config().blender_bin if self.exists() else None, os.environ.get("BLENDER_BIN"), shutil.which("blender")]
        candidates += list(DEFAULT_BLENDER_PATHS)
        for raw in candidates:
            if raw and Path(raw).expanduser().is_file():
                return Path(raw).expanduser()
        raise BlenderError(
            "Blender not found: set blender_bin in art/workspace.json or $BLENDER_BIN "
            "(macOS: /Applications/Blender.app/Contents/MacOS/Blender)"
        )

    # -- assets -------------------------------------------------------------------
    def assets(self) -> list[Asset]:
        """
        Every asset folder, by id.

        Returns:
            list[Asset]: The assets.
        """
        if not self.assets_dir.is_dir():
            return []
        found = []
        for path in self.assets_dir.iterdir():
            match = ASSET_DIR.match(path.name)
            if path.is_dir() and match:
                found.append(Asset(path, match.group(1), match.group(2)))
        return sorted(found, key=lambda a: int(a.id.split("-")[1]))

    def asset(self, token: str) -> Asset:
        """
        Find an asset by id (``AST-001``) or folder name (``AST-001-espada``).

        Args:
            token (str): The id or folder name.

        Returns:
            Asset: The asset.

        Raises:
            WorkspaceError: Not found, or the token looks like a path.
        """
        if "/" in token or "\\" in token:
            raise WorkspaceError(f"{token!r}: give the asset id (AST-NNN) or its folder name, not a path")
        for asset in self.assets():
            if token in (asset.id, asset.name):
                return asset
        raise WorkspaceError(f"asset {token!r} not found in art/assets/")

    def asset_for_path(self, path: Path) -> Optional[Asset]:
        """
        The asset a path belongs to.

        Args:
            path (Path): A resolved path.

        Returns:
            Optional[Asset]: The asset, or None outside ``art/assets/``.
        """
        try:
            relative = Path(path).resolve().relative_to(self.assets_dir.resolve())
        except ValueError:
            return None
        if not relative.parts:
            return None
        match = ASSET_DIR.match(relative.parts[0])
        if not match:
            return None
        return Asset(self.assets_dir / relative.parts[0], match.group(1), match.group(2))
