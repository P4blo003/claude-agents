"""The PreToolUse checks. Each returns ``None`` (no objection) or a ``Decision``.

Inside a subagent an objection is a ``deny``; in the main session it is an
``ask``, so the client decides. Write-scope violations are always ``deny``.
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
from typing import Any, Optional, Protocol

# Internal:
from ..errors import LegalAgentsError
from ..privacy import describe, scan
from ..workspace import MATTER_SLUG
from .policy import (
    AGENT_POLICIES,
    CLI_MANAGED,
    CLI_MANAGED_WORKSPACE,
    FILE_TOOLS,
    ORIGINALS_DIR,
    AgentPolicy,
)
from .protocol import Decision, HookContext
from .shell import UnsafeCommand, parse_simple, program_of, segments, words




# ==============================
# CONSTANTS
# ==============================

# Shell lines that may reach the network (legal-sources runs the privacy scan itself).
_NETWORK_HINT = re.compile(r"\b(curl|wget|https?://)", re.IGNORECASE)

# MCP tool names that only read (``get_…``, ``listThreads``...).
_READ_ONLY_MCP = re.compile(
    r"^(get|list|search|read|query|fetch|find|describe|lookup|view|show|download|export|check|count|guide)(_|[A-Z]|$)"
)
# ``action`` values of the configured outbound tools that only read.
_READ_ONLY_ACTIONS = {"read", "list", "open", "quickstart"}

_CURL_WRITE = {"-d", "-F", "-T", "--json", "--upload-file", "--form", "--form-string"}
_CURL_SHORT_BUNDLE = re.compile(r"^-[A-Za-z]*[dFT][A-Za-z]*$")  # e.g. -sF, -Td
_ALWAYS_OUTBOUND = {
    "gh", "mail", "mailx", "sendmail", "msmtp", "mutt", "scp", "sftp", "ftp", "ssh", "nc", "ncat", "netcat",
    "telnet", "aws", "gsutil", "gcloud", "az", "rclone", "s3cmd", "smbclient",
}
# Programs that can modify files when the main session runs them on legal/ paths.
_DESTRUCTIVE = {"rm", "mv", "rmdir", "cp", "sed", "tee", "truncate", "chmod", "touch", "dd", "perl", "python", "python3"}
# Of those, the ones that delete or move whole folders.
_REMOVING = {"rm", "mv", "rmdir"}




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


class PrivacyCheck:
    """
    Personal data or a matter's confidential terms must not reach external services.
    """

    name = "privacy"

    def _outgoing_text(self, ctx: HookContext) -> Optional[str]:
        """
        Text a tool call would send outside.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[str]: The query, URL and prompt, a network command, or every argument of an
            MCP tool (MCP servers are external services, even for searches); None for other tools.
        """
        tool, data = ctx.input.tool_name, ctx.input.tool_input
        if tool == "WebSearch":
            return str(data.get("query", ""))
        if tool == "WebFetch":
            return f"{data.get('url', '')} {data.get('prompt', '')}"
        if tool == "Bash":
            command = str(data.get("command", ""))
            # legal-sources runs the same scan itself before any request.
            return command if _NETWORK_HINT.search(command) else None
        if tool.startswith("mcp__"):
            return " ".join(_strings(data)) or None
        return None

    def evaluate(self, ctx: HookContext) -> Optional[Decision]:
        """
        Object when outgoing text contains personal data or confidential terms.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection naming the kinds of data found (never the values), or None.
        """
        text = self._outgoing_text(ctx)
        if not text:
            return None
        confidential: list[str] = []
        searchable: list[str] = []
        if ctx.workspace is not None:
            for matter in ctx.workspace.matters():
                try:
                    settings = matter.settings()
                except LegalAgentsError:
                    continue
                confidential += settings.confidential_terms
                searchable += settings.searchable_terms
        findings = scan(text, confidential, searchable)
        if not findings:
            return None
        return _objection(
            ctx,
            f"legal-agents (privacidad): la petición saldría a un servicio externo con {describe(findings)}. "
            "Reformúlala sin datos personales ni datos del asunto.",
        )


class OutboundCheck:
    """
    Nothing is sent, published, filed or changed outside the project without the client.
    """

    name = "outbound"

    def evaluate(self, ctx: HookContext) -> Optional[Decision]:
        """
        Object to MCP actions that are not read-only, to configured publishing tools, and to
        shell commands that send data.

        Args:
            ctx (HookContext): The hook context.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        tool, data = ctx.input.tool_name, ctx.input.tool_input
        if tool.startswith("mcp__"):
            action = tool.rsplit("__", 1)[-1]
            if _READ_ONLY_MCP.match(action):
                return None
            return _objection(ctx, f"legal-agents: {tool} puede enviar, publicar o cambiar algo fuera del proyecto. "
                                   "Solo el cliente actúa hacia fuera.")
        if tool in ctx.config.outbound_tools:
            if str(data.get("action", "")).lower() in _READ_ONLY_ACTIONS:
                return None
            return _objection(ctx, f"legal-agents: {tool} publica contenido fuera del proyecto. Solo el cliente decide qué se comparte.")
        if tool == "Bash":
            found = _bash_outbound(str(data.get("command", "")))
            if found:
                return _objection(ctx, f"legal-agents: «{found}» envía datos fuera del proyecto. Solo el cliente actúa hacia fuera.")
        return None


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
                return Decision("deny", "legal-agents: no file path in the tool call.")
            return self._file(ctx, ctx.resolve(str(raw)))
        if tool == "Bash" and ctx.input.is_plugin_agent:
            return self._plugin_command(ctx, str(ctx.input.tool_input.get("command", "")))
        if tool == "Bash" and ctx.workspace is not None and not ctx.input.agent_type:
            return self._main_command(ctx, str(ctx.input.tool_input.get("command", "")))
        return None

    # -- files -------------------------------------------------------------------
    def _locate(self, ctx: HookContext, path: Path) -> tuple[Optional[str], Optional[str]]:
        """
        Place a path in the workspace.

        Args:
            ctx (HookContext): The hook context.
            path (Path): A resolved path.

        Returns:
            tuple[Optional[str], Optional[str]]: (matter slug, path relative to the matter) inside
            a matter; (None, path relative to ``legal/``) elsewhere in the workspace; (None, None) outside.
            Both are casefolded: macOS file systems ignore case, so ``Documents/`` is ``documents/``.
        """
        if ctx.workspace is None:
            return None, None
        legal = _folded_parts(Path(ctx.workspace.legal_dir).resolve())
        target = _folded_parts(path)
        if target[: len(legal)] != legal:
            return None, None
        parts = target[len(legal):]
        if parts and MATTER_SLUG.match(parts[0]):
            return parts[0], "/".join(parts[1:])
        return None, "/".join(parts)

    def _file(self, ctx: HookContext, path: Path) -> Optional[Decision]:
        """
        Judge a file write.

        Args:
            ctx (HookContext): The hook context.
            path (Path): The resolved target.

        Returns:
            Optional[Decision]: An objection, or None.
        """
        slug, relative = self._locate(ctx, path)
        tool = ctx.input.tool_name
        if ctx.input.is_plugin_agent:
            policy = AGENT_POLICIES.get(ctx.input.agent_name or "")
            if policy is None:
                return Decision("deny", f"legal-agents: unknown agent {ctx.input.agent_type}; it has no write permissions.")
            return self._plugin_file(policy, slug, relative, tool, path)
        if relative is None:
            return None  # Outside legal/: not ours.
        if ctx.input.agent_type:
            return Decision("deny", "legal-agents: only the coordinator and the legal-agents team write inside legal/.")
        return self._main_file(slug, relative, tool, path)

    def _plugin_file(self, policy: AgentPolicy, slug: Optional[str], relative: Optional[str], tool: str, path: Path) -> Optional[Decision]:
        """
        Judge a file write by a plugin subagent.

        Args:
            policy (AgentPolicy): The agent's permissions.
            slug (Optional[str]): Matter of the target, if any.
            relative (Optional[str]): Target relative to the matter.
            tool (str): The writing tool.
            path (Path): The resolved target.

        Returns:
            Optional[Decision]: A ``deny`` outside the agent's folders, or None.
        """
        allowed = ", ".join(f"legal/<asunto>/{d}/" for d in policy.write_dirs + policy.create_only_dirs) or "nowhere"
        if slug is None or relative is None:
            return Decision("deny", f"legal-agents: this agent may only write in {allowed}.")
        if _matches(relative, CLI_MANAGED) or _under(relative, (ORIGINALS_DIR,)):
            return Decision("deny", f"legal-agents: {relative} is managed by the CLIs or is a client original.")
        if _under(relative, policy.write_dirs):
            return None
        if _under(relative, policy.create_only_dirs):
            if tool == "Write" and not path.exists():
                return None
            return Decision("deny", f"legal-agents: reports in {relative.split('/')[0]}/ are created once and never changed; write a new file with a -b/-c suffix.")
        return Decision("deny", f"legal-agents: this agent may only write in {allowed} (attempted legal/{slug}/{relative}).")

    def _main_file(self, slug: Optional[str], relative: str, tool: str, path: Path) -> Optional[Decision]:
        """
        Judge a file write by the main session inside ``legal/``.

        Args:
            slug (Optional[str]): Matter of the target, if any.
            relative (str): Target relative to the matter (or to ``legal/``).
            tool (str): The writing tool.
            path (Path): The resolved target.

        Returns:
            Optional[Decision]: ``deny`` for generated files and modified originals, ``ask`` for a new
            original, or None.
        """
        if slug is None:
            if _matches(relative, CLI_MANAGED_WORKSPACE):
                return Decision("deny", f"legal-agents: legal/{relative} is generated (legal-matter index); do not edit it.")
            return None
        if _matches(relative, CLI_MANAGED):
            return Decision("deny", f"legal-agents: {relative} is generated by the legal-agents CLIs (register, compute, render, docs-inventory); do not edit it by hand.")
        if _under(relative, (ORIGINALS_DIR,)):
            if tool == "Write" and not path.exists():
                return Decision("ask", "legal-agents: guardar un documento nuevo en documents/ (originales del cliente). Confírmalo solo si es un documento del cliente.")
            return Decision("deny", "legal-agents: documents/ holds the client's originals; they are never modified.")
        return None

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
            return Decision("deny", "legal-agents: this agent has no shell access.")
        try:
            tokens = parse_simple(command)
        except UnsafeCommand as exc:
            return Decision("deny", f"legal-agents: {exc}. Run a single plain command, e.g. `legal-sources list --matter <slug>`.")
        program = tokens[0]
        rule = policy.commands.get(program)
        if rule is None:
            return Decision("deny", f"legal-agents: this agent may only run {', '.join(sorted(policy.commands))} (bare name, no path).")
        subcommand = tokens[1] if len(tokens) > 1 else ""
        if subcommand in ("-h", "--help", "--version"):
            return None
        if not rule.allows(subcommand):
            return Decision("deny", f"legal-agents: `{program} {subcommand}` is not allowed for this agent.")
        forbidden = [t for t in tokens if t.split("=", 1)[0] in rule.forbidden_flags]
        if forbidden:
            return Decision("deny", f"legal-agents: {', '.join(forbidden)} is not allowed for this agent.")
        for index, token in enumerate(tokens):
            if token == "--matter" and index + 1 < len(tokens) and not MATTER_SLUG.match(tokens[index + 1]):
                return Decision("deny", "legal-agents: --matter takes the matter's folder name, not a path.")
        return None

    def _main_command(self, ctx: HookContext, command: str) -> Optional[Decision]:
        """
        Ask before obvious shell edits of originals and generated files (the main session keeps its shell).

        Args:
            ctx (HookContext): The hook context.
            command (str): The shell command.

        Returns:
            Optional[Decision]: An ``ask``, or None.
        """
        programs = {program_of(s) for s in segments(command)}
        if not (programs & _DESTRUCTIVE or ">" in command) or ctx.workspace is None:
            return None
        removes = bool(programs & _REMOVING)
        legal = _folded_parts(Path(ctx.workspace.legal_dir).resolve())
        for word in words(command):
            if not word or word.startswith("-") or set(word) <= set("();<>|&"):
                continue
            # For globs (legal/*, documents/*.pdf) judge the fixed part before the first wildcard.
            prefix = re.split(r"[*?\[]", word, maxsplit=1)[0] or "."
            target = ctx.resolve(prefix)
            if removes and legal[: len(_folded_parts(target))] == _folded_parts(target):
                return Decision("ask", "legal-agents: este comando puede borrar o mover todo legal/ (asuntos, originales y registro). Confírmalo solo si es intencionado.")
            slug, relative = self._locate(ctx, target)
            if slug is None or relative is None:
                continue
            if relative == "":
                if removes:
                    return Decision("ask", f"legal-agents: este comando puede borrar o mover el asunto legal/{slug}/ entero. Confírmalo solo si es intencionado.")
                continue
            if _under(relative, (ORIGINALS_DIR,)) or _matches(relative, CLI_MANAGED):
                return Decision("ask", f"legal-agents: este comando puede modificar legal/{slug}/{relative}, que es un original del cliente o un fichero generado. Confírmalo solo si es intencionado.")
        return None




# ==============================
# FUNCTIONS
# ==============================

def _strings(value: Any) -> list[str]:
    """
    Collect every string inside a JSON value.

    Args:
        value (Any): Tool arguments (dicts, lists, scalars).

    Returns:
        list[str]: The strings, depth first.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, (list, tuple)):
        return [s for item in value for s in _strings(item)]
    return []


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


def _bash_outbound(command: str) -> Optional[str]:
    """
    Detect shell commands that send data outside the project.

    Args:
        command (str): The shell line.

    Returns:
        Optional[str]: A label of the outbound command found (e.g. ``git push``), or None.
    """
    for segment in segments(command):
        program = program_of(segment)
        if program is None:
            continue
        # Arguments are the tokens after the program itself.
        position = next(i for i, token in enumerate(segment) if token.rsplit("/", 1)[-1] == program)
        args = segment[position + 1:]
        if program in _ALWAYS_OUTBOUND:
            return program
        if program == "git" and "push" in args:
            return "git push"
        if program == "curl":
            for i, arg in enumerate(args):
                if arg in _CURL_WRITE or arg.startswith(("--data", "--form", "--upload", "--json")) or _CURL_SHORT_BUNDLE.match(arg):
                    return "curl (envío de datos)"
                if arg in ("-X", "--request") and i + 1 < len(args) and args[i + 1].upper() not in ("GET", "HEAD"):
                    return f"curl -X {args[i + 1]}"
                if arg.startswith("-X") and len(arg) > 2 and arg[2:].upper() not in ("GET", "HEAD"):
                    return f"curl {arg}"
        if program == "wget" and any(a.startswith(("--post-", "--method", "--body-")) for a in args):
            return "wget (envío de datos)"
        if program == "rsync" and any(":" in a and not a.startswith("-") for a in args):
            return "rsync remoto"
    return None


def _folded_parts(path: Path) -> tuple[str, ...]:
    """
    Components of a path, casefolded (macOS file systems ignore case).

    Args:
        path (Path): An absolute, resolved path.

    Returns:
        tuple[str, ...]: Its parts in lowercase-insensitive form.
    """
    return tuple(part.casefold() for part in path.parts)


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    """
    Whether a relative path matches any glob pattern, ignoring case.

    Args:
        relative (str): POSIX path (casefolded by ``_locate``).
        patterns (tuple[str, ...]): Glob patterns.

    Returns:
        bool: True on a match.
    """
    folded = relative.casefold()
    return any(fnmatch.fnmatchcase(folded, p.casefold()) for p in patterns)


def _under(relative: str, folders: tuple[str, ...]) -> bool:
    """
    Whether a relative path is one of some folders or inside them, ignoring case.

    Args:
        relative (str): POSIX path (casefolded by ``_locate``).
        folders (tuple[str, ...]): Folders, relative to the same root.

    Returns:
        bool: True if the path is inside one of them.
    """
    folded = relative.casefold()
    return any(folded == f.casefold() or folded.startswith(f.casefold() + "/") for f in folders)


def default_checks() -> tuple[Check, ...]:
    """
    The checks in the order they run.

    Returns:
        tuple[Check, ...]: Privacy, outbound actions, write scopes.
    """
    return (PrivacyCheck(), OutboundCheck(), ScopeCheck())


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
