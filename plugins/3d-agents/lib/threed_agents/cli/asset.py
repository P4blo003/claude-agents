"""``art-asset``: the workspace and its assets.

Subcommands: ``init``, ``presets``, ``new``, ``import``, ``status``, ``show``,
``next-version``, ``verify``, ``stage``, ``license``, ``loops``.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
import os
from pathlib import Path

# Internal:
from ..assets import registry
from ..errors import EXIT_CHECK_FAILED
from ..pipeline.model import Pipeline
from ..pipeline.presets import ASSET_CLASSES, PRESETS, build_pipeline
from ..workspace import STAGES, Workspace
from .common import parser, print_json, run




# ==============================
# FUNCTIONS
# ==============================

def _workspace() -> Workspace:
    """Workspace: The workspace of the current project."""
    return Workspace.find()


def cmd_init(args: argparse.Namespace) -> int:
    """Create ``art/`` in the project folder."""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    workspace, created = registry.init_workspace(project, args.preset, args.unity)
    print(f"Espacio de trabajo: {workspace.art_dir}")
    print("Creado: " + (", ".join(created) if created else "nada (ya existía)"))
    print("Siguiente paso: revisar art/pipeline.json y art/ART-BIBLE.md y aprobarlos en el gate G1.")
    return 0


def cmd_presets(args: argparse.Namespace) -> int:
    """List the presets and their budgets."""
    for preset in PRESETS:
        print(f"{preset}:")
        for name, entry in build_pipeline(preset)["classes"].items():
            print(f"  {name:<20} {entry['tris_max']:>6} tris · tex {entry['texture_max']:>4} · {entry['texel_density_px_m']} px/m · "
                  f"{entry['materials_max']} mat · LODs {entry['lods']}")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    """Create an asset from scratch."""
    workspace = _workspace()
    asset = registry.new_asset(workspace, args.name, args.asset_class)
    print(f"{asset.id} creado en {asset.path}")
    print(f"Primer fichero de trabajo: {asset.next_work()}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """Import an existing model as a new asset."""
    workspace = _workspace()
    asset, files = registry.import_original(workspace, Path(args.path), args.name, args.asset_class)
    print(f"{asset.id} creado en {asset.path}")
    for entry in files:
        print(f"  original: art/source/{entry['path']} (sha256 {entry['sha256'][:12]}…)")
    models = [f for f in files if f["model"]]
    print(f"Siguiente paso: importar art/source/{models[0]['path']} en una escena vacía y guardarla como {asset.next_work()}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Regenerate and print the index."""
    workspace = _workspace()
    registry.render_index(workspace)
    if args.json:
        rows = []
        for asset in workspace.assets():
            meta = asset.meta()
            latest = asset.latest_work()
            rows.append({"id": asset.id, "name": meta.get("name"), "class": meta.get("class"), "stage": meta.get("stage"),
                         "work_file": latest.name if latest else None, "audit": registry.audit_summary(asset)})
        print_json(rows)
    else:
        print(workspace.index_file.read_text(encoding="utf-8"), end="")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """Show one asset."""
    workspace = _workspace()
    asset = workspace.asset(args.asset)
    meta = asset.meta()
    latest = asset.latest_work()
    data = {
        "path": str(asset.path),
        "meta": meta,
        "budget": Pipeline.load(workspace.pipeline_file).asset_class(str(meta.get("class"))),
        "work_files": [p.name for p in asset.work_files()],
        "latest_work": str(latest) if latest else None,
        "next_work": str(asset.next_work()),
        "audit": registry.audit_summary(asset),
    }
    print_json(data)
    return 0


def cmd_next_version(args: argparse.Namespace) -> int:
    """Print the path of the next work version."""
    print(_workspace().asset(args.asset).next_work())
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Check the imported originals against their hashes."""
    checks = registry.verify_sources(_workspace())
    for check in checks:
        print(f"{check.state:<9} art/source/{check.path}")
    if not checks:
        print("No hay originales importados.")
    return EXIT_CHECK_FAILED if any(c.state != "ok" for c in checks) else 0


def cmd_stage(args: argparse.Namespace) -> int:
    """Move an asset to a stage after a gate."""
    workspace = _workspace()
    meta = registry.set_stage(workspace, workspace.asset(args.asset), args.stage, args.decision)
    print(f"{meta['id']}: etapa {meta['stage']} ({args.decision})")
    return 0


def cmd_license(args: argparse.Namespace) -> int:
    """Record third-party or generated content."""
    asset = _workspace().asset(args.asset)
    registry.add_license(asset, args.source, args.item, args.license, args.url or "", args.author or "")
    print(f"{asset.id}: origen registrado ({args.source} {args.item}, {args.license})")
    return 0


def cmd_loops(args: argparse.Namespace) -> int:
    """Declare looping clips."""
    workspace = _workspace()
    asset = workspace.asset(args.asset)
    actions: list[str] = [] if args.clear else (args.set or "").split(",")
    meta = registry.set_loops(asset, actions)
    print(f"{asset.id}: clips en bucle: {', '.join(meta['loops']) or 'ninguno'}")
    return 0


def build() -> argparse.ArgumentParser:
    """
    Build the ``art-asset`` parser.

    Returns:
        argparse.ArgumentParser: The parser.
    """
    root = parser("art-asset", "Workspace and assets of the 3d-agents team.")
    sub = root.add_subparsers(metavar="command")

    p = sub.add_parser("init", help="create art/ in the project")
    p.add_argument("--preset", choices=PRESETS, default="stylized-pc")
    p.add_argument("--unity", help="path of the Unity project")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("presets", help="list the pipeline presets and their budgets")
    p.set_defaults(func=cmd_presets)

    p = sub.add_parser("new", help="create an asset from scratch")
    p.add_argument("name")
    p.add_argument("--class", dest="asset_class", required=True, help=f"one of the pipeline classes ({', '.join(ASSET_CLASSES)}…)")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("import", help="create an asset from an existing model (file or folder)")
    p.add_argument("path")
    p.add_argument("--name", required=True)
    p.add_argument("--class", dest="asset_class", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("status", help="regenerate and print art/INDEX.md")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    for name, func, text in (("show", cmd_show, "show an asset"), ("next-version", cmd_next_version, "path of the next work version")):
        p = sub.add_parser(name, help=text)
        p.add_argument("asset", help="AST-NNN or its folder name")
        p.set_defaults(func=func)

    p = sub.add_parser("verify", help="check imported originals against their hashes")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("stage", help="move an asset to a stage after a gate (coordinator)")
    p.add_argument("asset")
    p.add_argument("stage", choices=STAGES)
    p.add_argument("--decision", required=True, help="D-NNN entry of art/DECISIONS.md")
    p.set_defaults(func=cmd_stage)

    p = sub.add_parser("license", help="record third-party or generated content used in an asset")
    p.add_argument("asset")
    p.add_argument("--source", required=True, choices=registry.LICENSE_SOURCES)
    p.add_argument("--item", required=True)
    p.add_argument("--license", required=True)
    p.add_argument("--url")
    p.add_argument("--author")
    p.set_defaults(func=cmd_license)

    p = sub.add_parser("loops", help="declare which clips must loop")
    p.add_argument("asset")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--set", help="comma-separated action names")
    group.add_argument("--clear", action="store_true")
    p.set_defaults(func=cmd_loops)
    return root


def main(argv: list[str]) -> int:
    """
    Run ``art-asset``.

    Args:
        argv (list[str]): Arguments.

    Returns:
        int: Exit code.
    """
    return run("art-asset", build, argv)
