"""One handler per hook event. Each takes the parsed input and returns the text to print (or None)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
from typing import Optional

# Internal:
from ..assets.registry import audit_summary, verify_sources
from ..errors import ThreeDAgentsError
from ..pipeline.model import Pipeline
from .checks import run_checks
from .protocol import Decision, HookContext, HookInput, pre_tool_output, session_context




# ==============================
# CONSTANTS
# ==============================

MAX_ASSETS_SHOWN = 25




# ==============================
# FUNCTIONS
# ==============================

def pre_tool_use(hook_input: HookInput) -> Optional[str]:
    """
    Handle PreToolUse: run the checks when the hooks are active.

    Args:
        hook_input (HookInput): The parsed hook input.

    Returns:
        Optional[str]: The decision JSON, or None when there is no objection.
    """
    ctx = HookContext.build(hook_input)
    if not ctx.active:
        return None
    decision = run_checks(ctx)
    return pre_tool_output(decision) if decision else None


def session_start(hook_input: HookInput) -> Optional[str]:
    """
    Handle SessionStart: summarize the assets and what needs attention.

    Args:
        hook_input (HookInput): The parsed hook input.

    Returns:
        Optional[str]: The context JSON, or None outside an art workspace.
    """
    ctx = HookContext.build(hook_input)
    if ctx.workspace is None:
        return None
    workspace = ctx.workspace
    assets = workspace.assets()
    lines = [
        f"3d-agents: espacio de trabajo art/ con {len(assets)} asset(s). Comandos en el PATH: art-asset, art-audit, art-export. "
        "Coordinador: /3d-agents:art-director. Blender se controla con blender-mcp (addon activo en Blender).",
    ]
    try:
        pipeline = Pipeline.load(workspace.pipeline_file)
        if not pipeline.approved:
            lines.append("- pipeline.json aún no está aprobado (gate G1): no avances assets más allá del brief.")
        pipeline_sha = pipeline.sha256
    except ThreeDAgentsError as exc:
        lines.append(f"- pipeline.json no es válido: {exc}")
        pipeline_sha = None
    attention = []
    for asset in assets[:MAX_ASSETS_SHOWN]:
        try:
            meta = asset.meta()
        except ThreeDAgentsError as exc:
            attention.append(f"- {asset.id}: {exc}")
            continue
        summary = audit_summary(asset)
        latest = asset.latest_work()
        if summary is None:
            state = "sin auditar"
        elif not summary.get("passed"):
            state = f"auditoría con {summary.get('errors')} errores"
        else:
            state = "auditoría aprobada"
        stale = []
        if summary is not None and pipeline_sha and summary.get("pipeline_sha256") != pipeline_sha:
            stale.append("el pipeline cambió después")
        if summary is not None and latest is not None and summary.get("work_file") != latest.name:
            stale.append(f"no es de {latest.name}")
        if stale:
            state += " (obsoleta: " + ", ".join(stale) + ")"
        attention.append(f"- {asset.id} {meta.get('name', '')} [{meta.get('class')}] etapa {meta.get('stage')}: {state}")
    if len(assets) > MAX_ASSETS_SHOWN:
        attention.append(f"- … y {len(assets) - MAX_ASSETS_SHOWN} más (art/INDEX.md)")
    lines += attention
    broken = [c for c in verify_sources(workspace) if c.state != "ok"]
    if broken:
        lines.append("Originales importados alterados o ausentes (art/source/): " + ", ".join(f"{c.path} ({c.state})" for c in broken[:10]))
    return session_context("\n".join(lines))


def fail_closed(reason: str) -> str:
    """
    Build the PreToolUse output used when the hook itself fails.

    Args:
        reason (str): What failed.

    Returns:
        str: A ``deny`` decision JSON.
    """
    return pre_tool_output(Decision("deny", f"3d-agents: the safety hook failed ({reason}), so the tool call is blocked."))
