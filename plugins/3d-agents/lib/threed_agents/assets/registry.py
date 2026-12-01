"""Workspace setup, asset creation, import of existing models and the generated INDEX."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

# Internal:
from ..atomic import create_exclusive, write_json_atomic, write_text_atomic
from ..errors import WorkspaceError
from ..pipeline.model import Pipeline
from ..pipeline.presets import build_pipeline
from ..workspace import ASSET_FOLDERS, ASSET_ID, STAGES, Asset, Workspace




# ==============================
# CONSTANTS
# ==============================

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = PLUGIN_ROOT / "skills" / "art-director" / "templates"

# Model formats Blender imports natively (the main file of an import).
IMPORTABLE = {".blend", ".fbx", ".obj", ".glb", ".gltf", ".dae", ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".x3d", ".3ds"}

ORIGINS = ("scratch", "imported")
LICENSE_SOURCES = ("polyhaven", "sketchfab", "hyper3d", "hunyuan3d", "generated", "user", "other")

_DECISION = re.compile(r"^D-\d{3,}$")

# Large binary files: tracked with Git LFS when the project uses it (harmless otherwise).
_GITATTRIBUTES = """# 3d-agents: large binary art files go to Git LFS (run `git lfs install` once).
*.blend filter=lfs diff=lfs merge=lfs -text
*.fbx filter=lfs diff=lfs merge=lfs -text
*.glb filter=lfs diff=lfs merge=lfs -text
*.png filter=lfs diff=lfs merge=lfs -text
*.tga filter=lfs diff=lfs merge=lfs -text
*.exr filter=lfs diff=lfs merge=lfs -text
*.psd filter=lfs diff=lfs merge=lfs -text
"""
_GITIGNORE = """# 3d-agents: Blender backups and the id allocation markers.
*.blend1
*.blend2
.asset-numbers/
"""




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class SourceCheck:
    """
    The state of one imported original.

    Attributes:
        asset_id (str): Its asset.
        path (str): Path relative to ``art/source/``.
        state (str): ``ok``, ``modified`` or ``missing``.
    """

    asset_id: str
    path: str
    state: str




# ==============================
# FUNCTIONS
# ==============================

def now_iso() -> str:
    """str: The current UTC time, ISO 8601 with seconds."""
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def slugify(text: str) -> str:
    """
    Turn a name into a folder slug.

    Args:
        text (str): Any name (accents and symbols allowed).

    Returns:
        str: Lowercase ASCII words joined by ``-`` (``asset`` when nothing is left).
    """
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    return "-".join(words)[:48].strip("-") or "asset"


def sha256_file(path: Path) -> str:
    """
    Hash a file.

    Args:
        path (Path): The file.

    Returns:
        str: Hex SHA-256 of its bytes.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def init_workspace(project_dir: Path, preset: str, unity_project: Optional[str] = None) -> tuple[Workspace, list[str]]:
    """
    Create ``art/`` with its configuration, pipeline and documents. Existing files are kept.

    Args:
        project_dir (Path): The project folder.
        preset (str): Pipeline preset (used only when ``pipeline.json`` does not exist).
        unity_project (Optional[str]): Path of the Unity project, if known.

    Returns:
        tuple[Workspace, list[str]]: The workspace and the files created (relative to the project).
    """
    workspace = Workspace(project_dir)
    created: list[str] = []

    def create(path: Path, text: str) -> None:
        if not path.exists():
            write_text_atomic(path, text)
            created.append(str(path.relative_to(workspace.project_dir)))

    pipeline = build_pipeline(preset)  # Validates the preset before anything is written.
    config = {
        "version": 1,
        "unity_project": unity_project,
        "unity_version": None,
        "render_pipeline": "URP",
        "unity_art_folder": "Art",
        "blender_bin": None,
        "language": "es",
    }
    create(workspace.workspace_file, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    create(workspace.pipeline_file, json.dumps(pipeline, ensure_ascii=False, indent=2) + "\n")
    for name in ("ART-BIBLE.md", "DECISIONS.md"):
        create(workspace.art_dir / name, (TEMPLATES / name).read_text(encoding="utf-8"))
    create(workspace.art_dir / ".gitattributes", _GITATTRIBUTES)
    create(workspace.art_dir / ".gitignore", _GITIGNORE)
    for folder in (workspace.assets_dir, workspace.source_dir, workspace.kits_dir, workspace.numbers_dir):
        folder.mkdir(parents=True, exist_ok=True)
    if not workspace.index_file.exists():
        render_index(workspace)
        created.append(str(workspace.index_file.relative_to(workspace.project_dir)))
    return workspace, created


def _allocate_id(workspace: Workspace) -> str:
    """
    Claim the next free asset id. Safe when several agents create assets at once.

    Args:
        workspace (Workspace): The workspace.

    Returns:
        str: ``AST-NNN``.
    """
    taken = [int(a.id.split("-")[1]) for a in workspace.assets()]
    if workspace.numbers_dir.is_dir():
        taken += [int(p.name.split("-")[1]) for p in workspace.numbers_dir.iterdir() if ASSET_ID.match(p.name)]
    number = max(taken, default=0) + 1
    while True:
        candidate = f"AST-{number:03d}"
        try:
            create_exclusive(workspace.numbers_dir / candidate, b"")
            return candidate
        except FileExistsError:
            number += 1


def new_asset(workspace: Workspace, name: str, asset_class: str, origin: str = "scratch") -> Asset:
    """
    Create an asset folder with its brief and metadata.

    Args:
        workspace (Workspace): The workspace.
        name (str): Human name (``Espada larga del caballero``).
        asset_class (str): A class defined in ``pipeline.json``.
        origin (str): ``scratch`` or ``imported``.

    Returns:
        Asset: The new asset, at stage ``brief``.

    Raises:
        PipelineError: Unknown class or invalid pipeline.
        WorkspaceError: Bad origin.
    """
    if origin not in ORIGINS:
        raise WorkspaceError(f"origin must be one of {', '.join(ORIGINS)}")
    pipeline = Pipeline.load(workspace.pipeline_file)
    budget = pipeline.asset_class(asset_class)
    asset_id = _allocate_id(workspace)
    slug = slugify(name)
    path = workspace.assets_dir / f"{asset_id}-{slug}"
    for folder in ASSET_FOLDERS:
        (path / folder).mkdir(parents=True, exist_ok=True)
    asset = Asset(path, asset_id, slug)
    asset.save_meta({
        "id": asset_id,
        "name": name,
        "slug": slug,
        "class": asset_class,
        "stage": "brief",
        "origin": origin,
        "skinned": budget["skinned"],
        "humanoid": budget["humanoid"],
        "created": now_iso(),
        "sources": [],
        "licenses": [],
        "loops": [],
        "history": [{"stage": "brief", "at": now_iso(), "decision": None}],
    })
    brief = (TEMPLATES / "BRIEF.md").read_text(encoding="utf-8")
    values = {
        "ID": asset_id, "NAME": name, "CLASS": asset_class, "ORIGIN": origin,
        "TRIS_MAX": str(budget["tris_max"]), "LODS": str(budget["lods"]),
        "LOD_RATIOS": ", ".join(f"{r:g}" for r in budget["lod_ratios"]) or "—",
        "MATERIALS_MAX": str(budget["materials_max"]), "TEXTURE_MAX": str(budget["texture_max"]),
        "TEXEL": str(budget["texel_density_px_m"]), "UV2": "sí" if budget["uv2"] else "no",
        "SKINNED": "sí" if budget["skinned"] else "no",
    }
    for key, value in values.items():
        brief = brief.replace("{{" + key + "}}", value)
    write_text_atomic(path / "BRIEF.md", brief)
    render_index(workspace)
    return asset


def import_original(workspace: Workspace, source: Path, name: str, asset_class: str) -> tuple[Asset, list[dict[str, Any]]]:
    """
    Create an asset from an existing model: copy it into ``art/source/<id>/``, hash it and make it read-only.

    A folder is copied whole (a glTF with its buffers and textures, an FBX with its textures);
    it must contain at least one importable model.

    Args:
        workspace (Workspace): The workspace.
        source (Path): The model file or folder.
        name (str): Human name of the asset.
        asset_class (str): Its class in ``pipeline.json``.

    Returns:
        tuple[Asset, list[dict[str, Any]]]: The asset and the recorded source files.

    Raises:
        WorkspaceError: Missing source, not an importable model, or already inside art/.
    """
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise WorkspaceError(f"{source} does not exist")
    if workspace.art_dir.resolve() in (source, *source.parents):
        raise WorkspaceError("the source is already inside art/; import models from outside the workspace")
    files = [source] if source.is_file() else sorted(p for p in source.rglob("*") if p.is_file() and not p.name.startswith("."))
    if not any(p.suffix.lower() in IMPORTABLE for p in files):
        raise WorkspaceError(f"no importable model in {source} (formats: {', '.join(sorted(IMPORTABLE))})")
    asset = new_asset(workspace, name, asset_class, origin="imported")
    target_root = workspace.source_dir / asset.id
    recorded = []
    for path in files:
        relative = path.name if source.is_file() else str(path.relative_to(source))
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        os.chmod(target, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        recorded.append({
            "path": f"{asset.id}/{relative}",
            "sha256": sha256_file(target),
            "model": path.suffix.lower() in IMPORTABLE,
        })
    meta = asset.meta()
    meta["sources"] = recorded
    meta["imported_from"] = source.name
    asset.save_meta(meta)
    render_index(workspace)
    return asset, recorded


def verify_sources(workspace: Workspace) -> list[SourceCheck]:
    """
    Check every imported original against its recorded hash.

    Args:
        workspace (Workspace): The workspace.

    Returns:
        list[SourceCheck]: One entry per recorded file.
    """
    out = []
    for asset in workspace.assets():
        try:
            sources = asset.meta().get("sources") or []
        except WorkspaceError:
            continue
        for entry in sources:
            path = workspace.source_dir / entry["path"]
            if not path.is_file():
                state = "missing"
            else:
                state = "ok" if sha256_file(path) == entry["sha256"] else "modified"
            out.append(SourceCheck(asset.id, entry["path"], state))
    return out


def set_stage(workspace: Workspace, asset: Asset, stage: str, decision: str) -> dict[str, Any]:
    """
    Move an asset to a stage after a gate decision.

    Args:
        workspace (Workspace): The workspace.
        asset (Asset): The asset.
        stage (str): One of ``STAGES``.
        decision (str): The ``D-NNN`` entry in ``DECISIONS.md`` that approved it.

    Returns:
        dict[str, Any]: The updated metadata.

    Raises:
        WorkspaceError: Unknown stage or malformed decision id.
    """
    if stage not in STAGES:
        raise WorkspaceError(f"stage must be one of: {', '.join(STAGES)}")
    if not _DECISION.match(decision):
        raise WorkspaceError("decision must be the D-NNN id of the entry in art/DECISIONS.md")
    meta = asset.meta()
    meta["stage"] = stage
    meta.setdefault("history", []).append({"stage": stage, "at": now_iso(), "decision": decision})
    asset.save_meta(meta)
    render_index(workspace)
    return meta


def add_license(asset: Asset, source: str, item: str, license_name: str, url: str = "", author: str = "") -> dict[str, Any]:
    """
    Record the origin and license of third-party or generated content used in an asset.

    Args:
        asset (Asset): The asset.
        source (str): One of ``LICENSE_SOURCES``.
        item (str): Identifier of the item at the source.
        license_name (str): License (``CC0``, ``CC-BY-4.0``...).
        url (str): Where it came from.
        author (str): Author to credit.

    Returns:
        dict[str, Any]: The updated metadata.

    Raises:
        WorkspaceError: Unknown source or empty license.
    """
    if source not in LICENSE_SOURCES:
        raise WorkspaceError(f"source must be one of: {', '.join(LICENSE_SOURCES)}")
    if not license_name.strip():
        raise WorkspaceError("the license cannot be empty")
    meta = asset.meta()
    meta.setdefault("licenses", []).append({
        "source": source, "item": item, "license": license_name.strip(), "url": url, "author": author, "at": now_iso(),
    })
    asset.save_meta(meta)
    return meta


def set_loops(asset: Asset, actions: list[str]) -> dict[str, Any]:
    """
    Declare which animation clips must loop (the audit checks that their first and last poses match).

    Args:
        asset (Asset): The asset.
        actions (list[str]): Action names.

    Returns:
        dict[str, Any]: The updated metadata.
    """
    meta = asset.meta()
    meta["loops"] = sorted({a.strip() for a in actions if a.strip()})
    asset.save_meta(meta)
    return meta


def audit_summary(asset: Asset) -> Optional[dict[str, Any]]:
    """
    The result of the newest audit of an asset.

    Args:
        asset (Asset): The asset.

    Returns:
        Optional[dict[str, Any]]: ``{passed, errors, warnings, created, work_file, pipeline_sha256}``, or None.
    """
    path = asset.latest_report("audit")
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"passed": False, "errors": None, "warnings": None, "created": None, "unreadable": path.name}
    return {key: data.get(key) for key in ("passed", "errors", "warnings", "created", "work_file", "pipeline_sha256")}


def render_index(workspace: Workspace) -> None:
    """
    Regenerate ``art/INDEX.md`` from the assets' metadata and audits.

    Args:
        workspace (Workspace): The workspace.
    """
    lines = [
        "# Índice de assets",
        "",
        "> Generado por `art-asset`. No lo edites a mano.",
        "",
        "| ID | Nombre | Clase | Etapa | Origen | Versión de trabajo | Última auditoría |",
        "|---|---|---|---|---|---|---|",
    ]
    for asset in workspace.assets():
        try:
            meta = asset.meta()
        except WorkspaceError as exc:
            lines.append(f"| {asset.id} | ⚠ {exc} | | | | | |")
            continue
        work = asset.latest_work()
        summary = audit_summary(asset)
        if summary is None:
            audit = "—"
        elif summary.get("passed"):
            audit = f"✔ ({summary.get('warnings')} avisos, {summary.get('created')})"
        else:
            audit = f"✘ {summary.get('errors')} errores ({summary.get('created')})"
        lines.append(
            f"| {asset.id} | {meta.get('name', '')} | {meta.get('class', '')} | {meta.get('stage', '')} | "
            f"{meta.get('origin', '')} | {work.name if work else '—'} | {audit} |"
        )
    write_text_atomic(workspace.index_file, "\n".join(lines) + "\n")


def write_json(path: Path, data: Any) -> None:
    """
    Write a JSON file atomically (re-exported for the CLIs).

    Args:
        path (Path): Target.
        data (Any): JSON-serializable data.
    """
    write_json_atomic(path, data)
