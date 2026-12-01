"""Running an audit on an asset: load its statistics, judge them, write the report."""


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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

# Internal:
from .. import TOOL_VERSION
from ..assets.registry import now_iso, render_index
from ..atomic import write_json_atomic
from ..errors import StatsError, WorkspaceError
from ..pipeline.model import Pipeline
from ..workspace import Asset, Workspace
from .rules import AuditResult, Finding, check_stats, evaluate




# ==============================
# CONSTANTS
# ==============================

REPORT_FORMAT = 1
MAX_SHOWN = 40




# ==============================
# CLASSES
# ==============================

@dataclass
class AuditRun:
    """
    One audit of one asset.

    Attributes:
        asset (Asset): The asset.
        result (AuditResult): Findings and totals.
        stats_path (Path): Statistics judged.
        report_path (Path): Report written.
        work_file (Optional[str]): Blender file the statistics came from.
    """

    asset: Asset
    result: AuditResult
    stats_path: Path
    report_path: Path
    work_file: Optional[str]




# ==============================
# FUNCTIONS
# ==============================

def timestamp() -> str:
    """str: UTC timestamp for report names, sortable (``20261201T101530Z``)."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def new_report_path(asset: Asset, prefix: str) -> Path:
    """
    A fresh report path that does not exist yet.

    Args:
        asset (Asset): The asset.
        prefix (str): ``stats`` or ``audit``.

    Returns:
        Path: ``reports/<prefix>-<timestamp>.json`` (with a counter if needed).
    """
    stem = f"{prefix}-{timestamp()}"
    path = asset.folder("reports") / f"{stem}.json"
    counter = 2
    while path.exists():
        path = asset.folder("reports") / f"{stem}-{counter}.json"
        counter += 1
    return path


def load_stats(path: Path) -> dict[str, Any]:
    """
    Read and validate a statistics file.

    Args:
        path (Path): The file.

    Returns:
        dict[str, Any]: The statistics.

    Raises:
        StatsError: Missing, not JSON, or malformed.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise StatsError(f"{path} does not exist") from None
    except json.JSONDecodeError as exc:
        raise StatsError(f"{path} is not valid JSON ({exc})") from None
    return check_stats(data)


def audit_asset(workspace: Workspace, asset: Asset, stats_path: Optional[Path] = None, stage: Optional[str] = None) -> AuditRun:
    """
    Audit an asset from its newest (or a given) statistics file and write ``reports/audit-*.json``.

    Besides the pipeline rules, it checks that the statistics belong to this asset and
    to its newest work file.

    Args:
        workspace (Workspace): The workspace.
        asset (Asset): The asset.
        stats_path (Optional[Path]): Statistics to judge (default: the newest in ``reports/``).
        stage (Optional[str]): Stage to judge at (default: the asset's stage).

    Returns:
        AuditRun: The run.

    Raises:
        WorkspaceError: No statistics yet.
        StatsError: Malformed statistics.
        PipelineError: Invalid pipeline or unknown class.
    """
    stats_path = stats_path or asset.latest_report("stats")
    if stats_path is None:
        raise WorkspaceError(
            f"{asset.id}: no statistics yet. Collect them with `art-audit snippet --asset {asset.id}` "
            f"(live, through blender-mcp) or `art-audit run --asset {asset.id}` (headless)"
        )
    pipeline = Pipeline.load(workspace.pipeline_file)
    stats = load_stats(stats_path)
    meta = asset.meta()
    result = evaluate(stats, pipeline, meta, stage)
    result.extend(_provenance(stats, asset))
    work_file = stats.get("file", {}).get("path") or None
    report_path = new_report_path(asset, "audit")
    write_json_atomic(report_path, {
        "format": REPORT_FORMAT,
        "tool_version": TOOL_VERSION,
        "created": now_iso(),
        "asset_id": asset.id,
        "asset_class": meta.get("class"),
        "stats_file": stats_path.name,
        "stats_sha256": hashlib.sha256(stats_path.read_bytes()).hexdigest(),
        "pipeline_sha256": pipeline.sha256,
        "pipeline_approved": pipeline.approved,
        "work_file": os.path.basename(work_file) if work_file else None,
        "collected_at": stats.get("collected_at"),
        "blender_version": stats.get("blender_version"),
        **result.to_dict(),
    })
    render_index(workspace)
    return AuditRun(asset, result, stats_path, report_path, work_file)


def _provenance(stats: dict[str, Any], asset: Asset) -> list[Finding]:
    """
    Check that statistics come from this asset's newest work file.

    Args:
        stats (dict[str, Any]): The statistics.
        asset (Asset): The asset.

    Returns:
        list[Finding]: Provenance findings.
    """
    out = []
    if stats.get("asset_id") != asset.id:
        out.append(Finding("audit.asset_mismatch", "error", "asset",
                           f"las estadísticas son de {stats.get('asset_id')}, no de {asset.id}",
                           "abre el fichero de trabajo de este asset y vuelve a recoger"))
    path = stats.get("file", {}).get("path") or ""
    latest = asset.latest_work()
    if not path:
        out.append(Finding("audit.unsaved_file", "warning", "asset", "la escena auditada no está guardada en ningún fichero",
                           f"guárdala como {asset.next_work().name} y vuelve a auditar"))
    elif latest is None:
        out.append(Finding("audit.no_work_file", "warning", "asset", "el asset no tiene ficheros de trabajo en work/",
                           f"guarda la escena como work/{asset.next_work().name}"))
    elif os.path.realpath(path) != os.path.realpath(str(latest)):
        out.append(Finding("audit.not_latest_work", "warning", "asset",
                           f"se auditó {os.path.basename(path)}, pero la versión más reciente es {latest.name}",
                           "audita la última versión (art-audit run) antes de cualquier gate"))
    return out


def render_summary(run: AuditRun, limit: int = MAX_SHOWN) -> str:
    """
    Terminal summary of an audit (Spanish).

    Args:
        run (AuditRun): The run.
        limit (int): Maximum findings shown.

    Returns:
        str: The summary.
    """
    result = run.result
    totals = result.totals
    verdict = "APROBADA" if result.passed else "CON ERRORES"
    lines = [
        f"Auditoría {run.asset.id} ({result.stage}): {verdict} — {len(result.errors)} errores, {len(result.warnings)} avisos",
        f"Fichero: {os.path.basename(run.work_file) if run.work_file else '(sin guardar)'} · estadísticas {run.stats_path.name}",
    ]
    if totals.get("lod_tris"):
        lods = ", ".join(f"{k} {v}" for k, v in totals["lod_tris"].items())
        lines.append(f"Triángulos: {lods} (presupuesto LOD0 {totals.get('tris_budget')})")
    if "size_m" in totals:
        lines.append(f"Tamaño: {totals['size_m']} m")
    shown = result.findings[:limit]
    lines += [f.render() for f in shown]
    if len(result.findings) > limit:
        lines.append(f"… y {len(result.findings) - limit} más en {run.report_path.name}")
    lines.append(f"Informe: {run.report_path}")
    return "\n".join(lines)
