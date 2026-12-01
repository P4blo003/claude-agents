"""``art-export``: Unity FBX export and delivery to the Unity project.

* ``snippet --asset X`` — code for blender-mcp ``execute_blender_code`` (audits, then exports the live scene).
* ``run --asset X [--blend F]`` — the same in a headless Blender on the newest work file.
* ``show --asset X`` — the export manifest.
* ``deliver --asset X`` — copy the FBX, its textures and the manifest into the Unity project.
* ``install-unity [--force]`` — copy the editor importer (``unity/Editor/ArtPipeline``) into the Unity project.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

# Internal:
from ..bridge import export_snippet, run_headless
from ..errors import EXIT_CHECK_FAILED, WorkspaceError
from ..workspace import Asset, Workspace
from .audit import blend_for
from .common import parser, print_json, run




# ==============================
# CONSTANTS
# ==============================

TEXTURE_SUFFIXES = {".png", ".tga", ".exr", ".tif", ".tiff", ".jpg", ".jpeg"}

UNITY_TEMPLATES = Path(__file__).resolve().parents[3] / "unity" / "Editor" / "ArtPipeline"
UNITY_EDITOR_DIR = ("Assets", "Editor", "ArtPipeline")




# ==============================
# FUNCTIONS
# ==============================

def _asset(args: argparse.Namespace) -> tuple[Workspace, Asset]:
    """tuple[Workspace, Asset]: The workspace and the asset named by ``--asset``."""
    workspace = Workspace.find()
    return workspace, workspace.asset(args.asset)


def load_manifest(asset: Asset) -> dict[str, Any]:
    """
    Read and verify the export manifest: every listed file exists with its recorded hash.

    Args:
        asset (Asset): The asset.

    Returns:
        dict[str, Any]: The manifest.

    Raises:
        WorkspaceError: No export yet, or the exported files changed after the export.
    """
    path = asset.folder("export") / "manifest.json"
    if not path.is_file():
        raise WorkspaceError(f"{asset.id} has not been exported yet (art-export run --asset {asset.id})")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for entry in manifest.get("files", []):
        file = asset.folder("export") / entry["name"]
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != entry["sha256"]:
            raise WorkspaceError(f"export/{entry['name']} is missing or changed after the export; export again")
    return manifest


def cmd_snippet(args: argparse.Namespace) -> int:
    """Print the export snippet for the live scene."""
    workspace, asset = _asset(args)
    print(export_snippet(workspace, asset), end="")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Export headless from a saved work file."""
    workspace, asset = _asset(args)
    blend = blend_for(workspace, asset, args.blend or "")
    summary = run_headless(workspace, blend, "export", {"project_dir": str(workspace.project_dir), "asset_id": asset.id})
    print(f"Exportado: {', '.join(summary.get('exported', []))}")
    print(f"Manifiesto: {summary.get('manifest')} · auditoría {summary.get('audit')}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """Print the manifest."""
    _, asset = _asset(args)
    print_json(load_manifest(asset))
    return 0


def _unity(workspace: Workspace) -> Path:
    """
    The configured Unity project.

    Args:
        workspace (Workspace): The workspace.

    Returns:
        Path: The Unity project folder.

    Raises:
        WorkspaceError: Not configured, or not a Unity project.
    """
    unity = workspace.unity_project()
    if unity is None or not (unity / "Assets").is_dir():
        raise WorkspaceError("unity_project in art/workspace.json must point to a Unity project (a folder with Assets/)")
    return unity


def cmd_install_unity(args: argparse.Namespace) -> int:
    """Copy the editor importer into the Unity project; changed files are kept unless --force."""
    workspace = Workspace.find()
    target = _unity(workspace).joinpath(*UNITY_EDITOR_DIR)
    target.mkdir(parents=True, exist_ok=True)
    kept = []
    for source in sorted(UNITY_TEMPLATES.iterdir()):
        if not source.is_file() or source.name.startswith("."):
            continue
        destination = target / source.name
        if destination.exists() and destination.read_bytes() != source.read_bytes() and not args.force:
            kept.append(source.name)
            continue
        shutil.copy2(source, destination)
        print(f"  {destination}")
    for name in kept:
        print(f"  {name}: differs from the plugin's version and was kept (use --force to replace it)")
    return EXIT_CHECK_FAILED if kept else 0


def cmd_deliver(args: argparse.Namespace) -> int:
    """Copy the export and its textures into the Unity project."""
    workspace, asset = _asset(args)
    unity = _unity(workspace)
    manifest = load_manifest(asset)
    config = workspace.config()
    folder_class = re.sub(r"[^A-Za-z0-9]", "", str(manifest.get("class", "Misc")).title())
    target = unity / "Assets" / config.unity_art_folder / folder_class / manifest["base_name"]
    target.mkdir(parents=True, exist_ok=True)
    copied = []
    for entry in manifest["files"]:
        shutil.copy2(asset.folder("export") / entry["name"], target / entry["name"])
        copied.append(entry["name"])
    textures = sorted(p for p in asset.folder("textures").glob("*") if p.suffix.lower() in TEXTURE_SUFFIXES)
    for texture in textures:
        shutil.copy2(texture, target / texture.name)
        copied.append(texture.name)
    # The Unity importer reads this sidecar (class, humanoid, loops, LODs, colliders).
    (target / f"{manifest['base_name']}.art.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    copied.append(f"{manifest['base_name']}.art.json")
    print(f"Entregado en {target}:")
    for name in copied:
        print(f"  {name}")
    if not textures:
        print("Aviso: no hay texturas en textures/ (¿materiales sin hornear?)")
        return EXIT_CHECK_FAILED
    return 0


def build() -> argparse.ArgumentParser:
    """
    Build the ``art-export`` parser.

    Returns:
        argparse.ArgumentParser: The parser.
    """
    root = parser("art-export", "Unity FBX export of an audited asset, and delivery to the Unity project.")
    sub = root.add_subparsers(metavar="command")
    p = sub.add_parser("snippet", help="code for blender-mcp execute_blender_code that audits and exports the live scene")
    p.add_argument("--asset", required=True)
    p.set_defaults(func=cmd_snippet)
    p = sub.add_parser("run", help="audit and export in a headless Blender")
    p.add_argument("--asset", required=True)
    p.add_argument("--blend", help="a .blend in the asset's work/ (default: the newest version)")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("show", help="print the export manifest")
    p.add_argument("--asset", required=True)
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("deliver", help="copy the export and textures into the Unity project")
    p.add_argument("--asset", required=True)
    p.set_defaults(func=cmd_deliver)
    p = sub.add_parser("install-unity", help="copy the editor importer into the Unity project's Assets/Editor/ArtPipeline/")
    p.add_argument("--force", action="store_true", help="replace files that differ from the plugin's version")
    p.set_defaults(func=cmd_install_unity)
    return root


def main(argv: list[str]) -> int:
    """
    Run ``art-export``.

    Args:
        argv (list[str]): Arguments.

    Returns:
        int: Exit code.
    """
    return run("art-export", build, argv)
