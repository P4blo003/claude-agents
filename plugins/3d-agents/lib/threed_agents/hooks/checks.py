"""The PreToolUse checks. Each returns ``None`` (no objection) or a ``Decision``.

Inside a subagent an objection is a ``deny``; in the main session it is an
``ask``, so the user decides. Write-scope violations are always ``deny``.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import fnmatch
import re
from pathlib import Path
from typing import Optional, Protocol

# Internal:
from ..bridge import LIB_DIR, SNIPPET_MARK
from .code_scan import ScanContext, scan
from .policy import (
    AGENT_POLICIES,
    BLENDER_CODE_TOOLS,
    BLENDER_FULL,
    BLENDER_READ_ONLY_PREFIX,
    BLENDER_READ_ONLY_TOOLS,
    CLI_MANAGED,
    FILE_TOOLS,
    ORIGINALS_DIR,
    AgentPolicy,
)
from .protocol import Decision, HookContext
from .shell import UnsafeCommand, parse_simple, program_of, segments, words




# ==============================
# CONSTANTS
# ==============================

# Programs that can modify files when the main session runs them on art/ paths.
_DESTRUCTIVE = {"rm", "mv", "rmdir", "cp", "sed", "tee", "truncate", "chmod", "touch", "dd", "perl", "python", "python3", "rsync"}
_REMOVING = {"rm", "mv", "rmdir"}
_MAX_PROBLEMS = 8




# ==============================
# CLASSES
# ==============================

class Check(Protocol):
    """
    One PreToolUse check.

    Attributes:
        name (str): Short name of the check.
    """

    name: str

    def evaluate(self, ctx: HookContext) -> Optional[Decision]:
        """
        Judge a tool call.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        ...


class BlenderToolCheck:
    """
    blender-mcp tools: reading is free, code is scanned, third-party content and data going out need the user.
    """

    name = "blender"

    def evaluate(self, ctx: HookContext) -> Optional[Decision]:
        """
        Judge a blender-mcp tool call.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        tool = blender_tool(ctx.input.tool_name)
        if tool is None:
            return None
        if tool in BLENDER_READ_ONLY_TOOLS or BLENDER_READ_ONLY_PREFIX.match(tool):
            return None
        policy = AGENT_POLICIES.get(ctx.input.agent_name or "") if ctx.input.is_plugin_agent else None
        if ctx.input.is_plugin_agent and policy is None:
            return Decision("deny", f"3d-agents: unknown agent {ctx.input.agent_type}; it has no Blender access.")
        if tool in BLENDER_CODE_TOOLS:
            if policy is not None and policy.blender != BLENDER_FULL:
                return Decision("deny", "3d-agents: este agente solo inspecciona (get_scene_info, look, capturas) y audita en headless con `art-audit run`; no ejecuta código en Blender.")
            return self._code(ctx)
        return _objection(
            ctx,
            f"3d-agents: {tool} trae contenido de terceros (Poly Haven, Sketchfab, generación con IA) o envía datos fuera. "
            "Confírmalo solo si aceptas su licencia; después registra el origen con `art-asset license`. "
            "Los subagentes no lo hacen: lo pide el coordinador.",
        )

    def _code(self, ctx: HookContext) -> Optional[Decision]:
        """
        Scan the code of an ``execute_blender_code`` call.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection listing the problems, or None.
        """
        code = str(ctx.input.tool_input.get("code", ""))
        if not code.strip():
            return None
        problems = scan(code, ScanContext(ctx.project_dir, LIB_DIR))
        if code.lstrip().startswith(SNIPPET_MARK) and "art-export snippet" in code.splitlines()[0] and ctx.input.is_plugin_agent:
            if ctx.input.agent_name != "technical-artist":
                problems.append("solo technical-artist exporta a Unity (`art-export`)")
        if not problems:
            return None
        shown = problems[:_MAX_PROBLEMS]
        more = f" (y {len(problems) - len(shown)} más)" if len(problems) > len(shown) else ""
        return _objection(ctx, "3d-agents (código Blender): " + "; ".join(shown) + more)


class ScopeCheck:
    """
    Plugin agents write only in their folders and run only their CLIs; generated files and originals are protected.
    """

    name = "scope"

    def evaluate(self, ctx: HookContext) -> Optional[Decision]:
        """
        Apply the write scopes and the command allowlist.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        tool = ctx.input.tool_name
        if tool in FILE_TOOLS:
            raw = ctx.input.tool_input.get("file_path") or ctx.input.tool_input.get("notebook_path") or ""
            if not raw:
                return Decision("deny", "3d-agents: no file path in the tool call.")
            return self._file(ctx, ctx.resolve(str(raw)))
        if tool == "Bash" and ctx.input.is_plugin_agent:
            return self._plugin_command(ctx, str(ctx.input.tool_input.get("command", "")))
        if tool == "Bash" and ctx.workspace is not None and not ctx.input.agent_type:
            return self._main_command(ctx, str(ctx.input.tool_input.get("command", "")))
        return None

    # -- files -------------------------------------------------------------------
    def _relative(self, ctx: HookContext, path: Path) -> Optional[str]:
        """
        A path relative to ``art/``, casefolded.

        Args:
            ctx (HookContext): The hook context.
            path (Path): A resolved path.

        Returns:
            Optional[str]: The relative POSIX path (``""`` for art/ itself), or None outside art/.
        """
        art = _folded_parts((ctx.project_dir / "art").resolve())
        target = _folded_parts(path)
        if target[: len(art)] != art:
            return None
        return "/".join(target[len(art):])

    def _file(self, ctx: HookContext, path: Path) -> Optional[Decision]:
        """
        Judge a file write.

        Args:
            ctx (HookContext): The hook context.
            path (Path): The resolved target.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        relative = self._relative(ctx, path)
        tool = ctx.input.tool_name
        if ctx.input.is_plugin_agent:
            policy = AGENT_POLICIES.get(ctx.input.agent_name or "")
            if policy is None:
                return Decision("deny", f"3d-agents: unknown agent {ctx.input.agent_type}; it has no write permissions.")
            return self._plugin_file(ctx, policy, relative, tool, path)
        if relative is None:
            return None  # Outside art/: not ours.
        if ctx.input.agent_type:
            return Decision("deny", "3d-agents: only the coordinator and the 3d-agents team write inside art/.")
        if _matches(relative, CLI_MANAGED):
            return Decision("deny", f"3d-agents: art/{relative} is written by the 3d-agents CLIs (art-asset, art-audit, art-export); do not edit it by hand.")
        if _under(relative, (ORIGINALS_DIR,)):
            return Decision("deny", "3d-agents: art/source/ holds imported originals; add them with `art-asset import`, never edit them.")
        return None

    def _plugin_file(self, ctx: HookContext, policy: AgentPolicy, relative: Optional[str], tool: str, path: Path) -> Optional[Decision]:
        """
        Judge a file write by a plugin subagent.

        Args:
            ctx (HookContext): The hook context.
            policy (AgentPolicy): The agent's permissions.
            relative (Optional[str]): Target relative to ``art/``.
            tool (str): The writing tool.
            path (Path): The resolved target.

        Returns:
            Optional[Decision]: A ``deny`` outside the agent's folders, or None.
        """
        allowed = [f"art/{d}/" for d in policy.write_dirs + policy.create_only_dirs] + [f"<Unity>/{d}/" for d in policy.unity_dirs]
        allowed_text = ", ".join(allowed) or "nowhere"
        if relative is None:
            unity = ctx.workspace.unity_project() if ctx.workspace is not None else None
            if unity is not None and policy.unity_dirs:
                unity_parts = _folded_parts(unity)
                target = _folded_parts(path)
                if target[: len(unity_parts)] == unity_parts and _under("/".join(target[len(unity_parts):]), policy.unity_dirs):
                    return None
            return Decision("deny", f"3d-agents: this agent may only write in {allowed_text}.")
        if _matches(relative, CLI_MANAGED) or _under(relative, (ORIGINALS_DIR,)):
            return Decision("deny", f"3d-agents: art/{relative} is managed by the CLIs or is an imported original.")
        if _under(relative, policy.write_dirs):
            return None
        if _under(relative, policy.create_only_dirs):
            if tool == "Write" and not path.exists():
                return None
            return Decision("deny", "3d-agents: reviews are created once and never changed; write a new file with a -b/-c suffix.")
        return Decision("deny", f"3d-agents: this agent may only write in {allowed_text} (attempted art/{relative}).")

    # -- commands ------------------------------------------------------------------
    def _plugin_command(self, ctx: HookContext, command: str) -> Optional[Decision]:
        """
        Hold a plugin subagent to its command allowlist.

        Args:
            ctx (HookContext): The hook context.
            command (str): The shell command.

        Returns:
            Optional[Decision]: A ``deny`` for anything but one allowed plain command, or None.
        """
        policy = AGENT_POLICIES.get(ctx.input.agent_name or "")
        if policy is None or not policy.commands:
            return Decision("deny", "3d-agents: this agent has no shell access.")
        try:
            tokens = parse_simple(command)
        except UnsafeCommand as exc:
            return Decision("deny", f"3d-agents: {exc}. Run a single plain command, e.g. `art-audit check --asset AST-001`.")
        program = tokens[0]
        rule = policy.commands.get(program)
        if rule is None:
            return Decision("deny", f"3d-agents: this agent may only run {', '.join(sorted(policy.commands))} (bare name, no path).")
        subcommand = tokens[1] if len(tokens) > 1 else ""
        if subcommand in ("-h", "--help", "--version"):
            return None
        if not rule.allows(subcommand):
            return Decision("deny", f"3d-agents: `{program} {subcommand}` is not allowed for this agent.")
        forbidden = [t for t in tokens if t.split("=", 1)[0] in rule.forbidden_flags]
        if forbidden:
            return Decision("deny", f"3d-agents: {', '.join(forbidden)} is not allowed for this agent; the coordinator decides with the user.")
        return None

    def _main_command(self, ctx: HookContext, command: str) -> Optional[Decision]:
        """
        Ask before obvious shell edits of originals, generated files or whole assets.

        Args:
            ctx (HookContext): The hook context.
            command (str): The shell command.

        Returns:
            Optional[Decision]: An ``ask``, or None.
        """
        programs = {program_of(s) for s in segments(command)}
        if not (programs & _DESTRUCTIVE or ">" in command):
            return None
        removes = bool(programs & _REMOVING)
        art = _folded_parts((ctx.project_dir / "art").resolve())
        for word in words(command):
            if not word or word.startswith("-") or set(word) <= set("();<>|&"):
                continue
            prefix = re.split(r"[*?\[]", word, maxsplit=1)[0] or "."
            target = ctx.resolve(prefix)
            target_parts = _folded_parts(target)
            if removes and art[: len(target_parts)] == target_parts:
                return Decision("ask", "3d-agents: este comando puede borrar o mover todo art/ (assets, originales, auditorías). Confírmalo solo si es intencionado.")
            relative = self._relative(ctx, target)
            if relative is None:
                continue
            parts = relative.split("/") if relative else []
            if removes and len(parts) == 2 and parts[0] == "assets":
                return Decision("ask", f"3d-agents: este comando puede borrar o mover el asset art/{relative}/ entero. Confírmalo solo si es intencionado.")
            if _under(relative, (ORIGINALS_DIR,)) or _matches(relative, CLI_MANAGED) or (removes and len(parts) >= 3 and parts[2] == "work"):
                return Decision("ask", f"3d-agents: este comando puede modificar art/{relative}, que es un original, un fichero generado o una versión de trabajo. Confírmalo solo si es intencionado.")
        return None




# ==============================
# FUNCTIONS
# ==============================

def blender_tool(tool_name: str) -> Optional[str]:
    """
    The tool name of a blender-mcp call.

    Works for the plugin's server (``mcp__plugin_3d-agents_blender__look``) and for a
    server the user configured (``mcp__blender__look``).

    Args:
        tool_name (str): The full tool name.

    Returns:
        Optional[str]: The short tool name, or None for other tools.
    """
    if not tool_name.startswith("mcp__") or "__" not in tool_name[5:]:
        return None
    server, tool = tool_name[5:].rsplit("__", 1)
    return tool if "blender" in server.lower() else None


def _objection(ctx: HookContext, reason: str) -> Decision:
    """
    Build an objection: ``deny`` inside a subagent, ``ask`` in the main session.

    Args:
        ctx (HookContext): The hook context.
        reason (str): Why.

    Returns:
        Decision: The objection.
    """
    return Decision("deny" if ctx.input.in_subagent else "ask", reason)


def _folded_parts(path: Path) -> tuple[str, ...]:
    """
    Components of a path, casefolded (macOS file systems ignore case).

    Args:
        path (Path): An absolute, resolved path.

    Returns:
        tuple[str, ...]: Its parts.
    """
    return tuple(part.casefold() for part in path.parts)


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    """
    Whether a relative path matches any pattern, component by component, ignoring case.

    ``*`` matches one component; a trailing ``*`` also matches anything below it.

    Args:
        relative (str): POSIX path.
        patterns (tuple[str, ...]): Patterns such as ``assets/*/asset.json``.

    Returns:
        bool: True on a match.
    """
    parts = [p for p in relative.casefold().split("/") if p]
    for pattern in patterns:
        wanted = [p for p in pattern.casefold().split("/") if p]
        if not wanted:
            continue
        if wanted[-1] == "*":
            prefix = wanted[:-1]
            if len(parts) > len(prefix) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, prefix)):
                return True
        elif len(parts) == len(wanted) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, wanted)):
            return True
    return False


def _under(relative: str, folders: tuple[str, ...]) -> bool:
    """
    Whether a relative path is one of some folders or inside them, ignoring case; ``*`` matches one component.

    Args:
        relative (str): POSIX path.
        folders (tuple[str, ...]): Folder patterns, relative to the same root.

    Returns:
        bool: True if the path is inside one of them.
    """
    parts = [p for p in relative.casefold().split("/") if p]
    for folder in folders:
        pattern = [p for p in folder.casefold().split("/") if p]
        if len(parts) >= len(pattern) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, pattern)):
            return True
    return False


def default_checks() -> tuple[Check, ...]:
    """
    The checks in the order they run.

    Returns:
        tuple[Check, ...]: Blender tools, then write scopes.
    """
    return (BlenderToolCheck(), ScopeCheck())


def run_checks(ctx: HookContext, checks: Optional[tuple[Check, ...]] = None) -> Optional[Decision]:
    """
    Run the checks: the first ``deny`` wins; otherwise the ``ask`` reasons are combined.

    Args:
        ctx (HookContext): The hook context.
        checks (Optional[tuple[Check, ...]]): The checks (default: ``default_checks()``).

    Returns:
        Optional[Decision]: The resulting objection, or None.
    """
    asks: list[str] = []
    for check in checks or default_checks():
        decision = check.evaluate(ctx)
        if decision is None:
            continue
        if decision.permission == "deny":
            return decision
        asks.append(decision.reason)
    return Decision("ask", " · ".join(asks)) if asks else None
