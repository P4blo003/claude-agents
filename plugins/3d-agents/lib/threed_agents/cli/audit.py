"""``art-audit``: measure an asset in Blender and judge it against the pipeline.

* ``snippet --asset X`` — code for blender-mcp ``execute_blender_code`` (live scene).
* ``run --asset X [--blend F]`` — headless Blender on the newest (or given) work file, then ``check``.
* ``check --asset X [--stats F]`` — judge the newest statistics and write ``reports/audit-*.json``.
* ``show --asset X`` — the newest audit report.

Exit code 1 when the audit has errors.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
import json
from pathlib import Path

# Internal:
from ..audit.report import audit_asset, new_report_path, render_summary
from ..bridge import collect_snippet, run_headless
from ..errors import EXIT_CHECK_FAILED, WorkspaceError
from ..workspace import STAGES, Asset, Workspace
from .common import parser, print_json, run




# ==============================
# FUNCTIONS
# ==============================

def _asset(args: argparse.Namespace) -> tuple[Workspace, Asset]:
    """tuple[Workspace, Asset]: The workspace and the asset named by ``--asset``."""
    workspace = Workspace.find()
    return workspace, workspace.asset(args.asset)


def blend_for(workspace: Workspace, asset: Asset, raw: str = "") -> Path:
    """
    The .blend file to open headless: the given one (inside the asset's work/ or the
    workspace's source/), or the newest work version.

    Args:
        workspace (Workspace): The workspace.
        asset (Asset): The asset.
        raw (str): Path given with ``--blend`` (optional).

    Returns:
        Path: The file.

    Raises:
        WorkspaceError: No work file, or a file outside the asset.
    """
    if raw:
        path = Path(raw).expanduser().resolve()
        allowed = (asset.folder("work").resolve(), (workspace.source_dir / asset.id).resolve())
        if not any(root in path.parents for root in allowed) or path.suffix.lower() != ".blend" or not path.is_file():
            raise WorkspaceError(f"--blend must be an existing .blend in {asset.name}/work/ or art/source/{asset.id}/")
        return path
    latest = asset.latest_work()
    if latest is None:
        raise WorkspaceError(f"{asset.id} has no work file yet (expected {asset.next_work().name})")
    return latest


def _finish(workspace: Workspace, asset: Asset, stats: "Path | None", stage: "str | None", as_json: bool) -> int:
    """
    Judge statistics, print the summary, return the exit code.

    Args:
        workspace (Workspace): The workspace.
        asset (Asset): The asset.
        stats (Path | None): Statistics file (None: the newest).
        stage (str | None): Stage to judge at.
        as_json (bool): Print the full report as JSON.

    Returns:
        int: 0 when the audit passed, 1 otherwise.
    """
    audit = audit_asset(workspace, asset, stats, stage)
    if as_json:
        print_json(json.loads(audit.report_path.read_text(encoding="utf-8")))
    else:
        print(render_summary(audit))
    return 0 if audit.result.passed else EXIT_CHECK_FAILED


def cmd_snippet(args: argparse.Namespace) -> int:
    """Print the collection snippet for the live scene."""
    workspace, asset = _asset(args)
    code, _ = collect_snippet(workspace, asset)
    print(code, end="")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Collect headless on a saved file, then check."""
    workspace, asset = _asset(args)
    blend = blend_for(workspace, asset, args.blend or "")
    out = new_report_path(asset, "stats")
    run_headless(workspace, blend, "collect", {"pipeline": str(workspace.pipeline_file), "out": str(out), "asset_id": asset.id})
    return _finish(workspace, asset, out, args.stage, args.json)


def cmd_check(args: argparse.Namespace) -> int:
    """Judge the newest (or given) statistics."""
    workspace, asset = _asset(args)
    stats = None
    if args.stats:
        stats = Path(args.stats).expanduser().resolve()
        if stats.parent != asset.folder("reports").resolve():
            raise WorkspaceError(f"--stats must be a file in {asset.name}/reports/")
    return _finish(workspace, asset, stats, args.stage, args.json)


def cmd_show(args: argparse.Namespace) -> int:
    """Print the newest audit report."""
    workspace, asset = _asset(args)
    path = asset.latest_report("audit")
    if path is None:
        raise WorkspaceError(f"{asset.id} has no audit yet")
    data = json.loads(path.read_text(encoding="utf-8"))
    if args.json:
        print_json(data)
        return 0
    print(f"{path.name}: {'APROBADA' if data.get('passed') else 'CON ERRORES'} — {data.get('errors')} errores, "
          f"{data.get('warnings')} avisos · etapa {data.get('stage')} · {data.get('work_file')}")
    for finding in data.get("findings", []):
        mark = {"error": "✘", "warning": "▲", "info": "·"}.get(finding["severity"], "?")
        print(f"{mark} [{finding['rule']}] {finding['target']}: {finding['message']}" + (f" → {finding['fix']}" if finding.get("fix") else ""))
    return 0 if data.get("passed") else EXIT_CHECK_FAILED


def build() -> argparse.ArgumentParser:
    """
    Build the ``art-audit`` parser.

    Returns:
        argparse.ArgumentParser: The parser.
    """
    root = parser("art-audit", "Measure an asset in Blender and judge it against art/pipeline.json.")
    sub = root.add_subparsers(metavar="command")

    p = sub.add_parser("snippet", help="code for blender-mcp execute_blender_code that collects statistics of the live scene")
    p.add_argument("--asset", required=True)
    p.set_defaults(func=cmd_snippet)

    p = sub.add_parser("run", help="collect statistics in a headless Blender, then check")
    p.add_argument("--asset", required=True)
    p.add_argument("--blend", help="a .blend in the asset's work/ (default: the newest version)")
    p.add_argument("--stage", choices=STAGES, help="judge at this stage (default: the asset's)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("check", help="judge the newest statistics and write the audit report")
    p.add_argument("--asset", required=True)
    p.add_argument("--stats", help="a statistics file in the asset's reports/")
    p.add_argument("--stage", choices=STAGES)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("show", help="print the newest audit report")
    p.add_argument("--asset", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    return root


def main(argv: list[str]) -> int:
    """
    Run ``art-audit``.

    Args:
        argv (list[str]): Arguments.

    Returns:
        int: Exit code.
    """
    return run("art-audit", build, argv)
