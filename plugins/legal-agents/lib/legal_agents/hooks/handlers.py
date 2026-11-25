"""One handler per hook event. Each takes the parsed input and returns the text to print (or None)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
from typing import Optional

# Internal:
from ..authorities import check_age_days
from ..citations import CitationChecker
from ..clock import DEFAULT_TIMEZONE, Clock, SystemClock, today
from ..deadlines.store import DeadlineStore, upcoming
from ..errors import LegalAgentsError
from ..registry.model import CHANGE_STATES
from ..registry.store import AuthorityStore
from ..workspace import Matter
from .checks import run_checks
from .protocol import (
    Decision,
    HookContext,
    HookInput,
    post_tool_block,
    post_tool_context,
    pre_tool_output,
    session_context,
)




# ==============================
# CONSTANTS
# ==============================

# Folders of a matter whose Markdown files are citation-checked when saved.
CHECKED_FOLDERS = ("analysis/", "drafts/")
MAX_FINDINGS_SHOWN = 15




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


def post_tool_use(hook_input: HookInput, clock: Optional[Clock] = None) -> Optional[str]:
    """
    Handle PostToolUse: citation-check a memo or draft that was just written.

    Args:
        hook_input (HookInput): The parsed hook input.
        clock (Optional[Clock]): Source of the current time (default: the system clock).

    Returns:
        Optional[str]: A ``block`` with the errors, the warnings as context, or None.
    """
    if hook_input.tool_name not in ("Write", "Edit", "MultiEdit"):
        return None
    ctx = HookContext.build(hook_input)
    if ctx.workspace is None:
        return None
    raw = hook_input.tool_input.get("file_path")
    if not raw:
        return None
    path = ctx.resolve(str(raw))
    matter = ctx.workspace.matter_for_path(path)
    if matter is None or not path.is_file() or path.suffix.lower() != ".md":
        return None
    relative = matter.relative(path)
    if not relative.startswith(CHECKED_FOLDERS):
        return None
    now = (clock or SystemClock()).now()
    checker = CitationChecker(matter, AuthorityStore(matter), ctx.config, now)
    findings = checker.check_file(path)
    if not findings:
        return None
    errors = [f for f in findings if f.level == "error"]
    shown = [f.render(f"{matter.slug}/{relative}") for f in (errors or findings)[:MAX_FINDINGS_SHOWN]]
    if errors:
        more = len(errors) - len(shown)
        return post_tool_block(
            "legal-agents (citas): corrige estos errores antes de seguir — una cita debe apoyarse en una autoridad "
            "registrada y su texto literal debe estar en el snapshot.\n" + "\n".join(shown)
            + (f"\n… y {more} más (`legal-sources cite-check`)" if more > 0 else "")
        )
    return post_tool_context("legal-agents (citas), avisos:\n" + "\n".join(shown))


def session_start(hook_input: HookInput, clock: Optional[Clock] = None) -> Optional[str]:
    """
    Handle SessionStart: report deadlines and authorities that need attention.

    Args:
        hook_input (HookInput): The parsed hook input.
        clock (Optional[Clock]): Source of the current time (default: the system clock).

    Returns:
        Optional[str]: The context JSON, or None outside a legal workspace.
    """
    ctx = HookContext.build(hook_input)
    if ctx.workspace is None:
        return None
    clock = clock or SystemClock()
    now = clock.now()
    matters = ctx.workspace.matters()
    lines = [
        f"legal-agents: espacio de trabajo legal/ con {len(matters)} asunto(s). "
        "Comandos en el PATH: legal-matter, legal-sources, legal-deadline. Coordinador: /legal-agents:lead-counsel.",
    ]
    deadline_lines: list[str] = []
    authority_lines: list[str] = []
    for matter in matters:
        records, broken = DeadlineStore(matter).all_lenient()
        for row in upcoming(records, today(clock, _timezone(matter)), ctx.config.deadline_horizon_days):
            if row["days_left"] is None:
                when = "fecha ilegible: revisa el plazo"
            else:
                when = "VENCIDO" if row["days_left"] < 0 else f"en {row['days_left']} día(s)"
            deadline_lines.append(f"- {matter.slug} {row['id']} ({row['status']}): {row['action']} — último momento {row['last_moment']} ({when})")
        deadline_lines += [f"- {matter.slug}: plazo ilegible: {b}" for b in broken]
        entries, problems = AuthorityStore(matter).all_lenient()
        active = [e for e in entries if e.is_active]
        changed = [e.id for e in active if e.last_check.state in CHANGE_STATES]
        stale = [e.id for e in active if _is_stale(check_age_days(e, now), ctx.config.stale_days)]
        if changed or stale or problems:
            parts = []
            if changed:
                parts.append(f"con cambios detectados: {', '.join(changed)}")
            if stale:
                parts.append(f"sin comprobar hace más de {ctx.config.stale_days} días: {', '.join(stale)}")
            if problems:
                parts.append(f"{len(problems)} entrada(s) ilegible(s)")
            authority_lines.append(f"- {matter.slug}: autoridades " + "; ".join(parts))
    if deadline_lines:
        lines.append(f"Plazos vencidos o dentro de {ctx.config.deadline_horizon_days} días:")
        lines += deadline_lines
    if authority_lines:
        lines.append("Autoridades que revisar (/legal-agents:law-watch):")
        lines += authority_lines
    return session_context("\n".join(lines))


def _is_stale(age_days: Optional[int], stale_days: int) -> bool:
    """
    Whether an authority's last check is too old.

    Args:
        age_days (Optional[int]): Days since the last check (None if unreadable).
        stale_days (int): Threshold from the workspace configuration.

    Returns:
        bool: True when the age is unknown or above the threshold (a check done today is age 0, not stale).
    """
    return age_days is None or age_days > stale_days


def _timezone(matter: Matter) -> str:
    """
    Time zone of a matter, for its "today".

    Args:
        matter (Matter): The matter.

    Returns:
        str: The ``timezone`` of ``matter.json``, or the default when it cannot be read.
    """
    try:
        return matter.settings().timezone
    except LegalAgentsError:
        return DEFAULT_TIMEZONE


def fail_closed(reason: str) -> str:
    """
    Build the PreToolUse output used when the hook itself fails.

    Args:
        reason (str): What failed.

    Returns:
        str: A ``deny`` decision JSON.
    """
    return pre_tool_output(Decision("deny", f"legal-agents: the safety hook failed ({reason}), so the tool call is blocked."))
