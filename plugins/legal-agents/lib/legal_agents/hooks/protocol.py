"""Hook input parsing and output builders (the Claude Code hook protocol)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# Internal:
from ..workspace import Workspace, WorkspaceConfig




# ==============================
# CONSTANTS
# ==============================

# ``agent_type`` of the plugin's subagents starts with this namespace.
PLUGIN_PREFIX = "legal-agents:"




# ==============================
# CLASSES
# ==============================

@dataclass
class HookInput:
    """
    The JSON a hook receives on stdin.

    Attributes:
        event (str): ``hook_event_name`` (``PreToolUse``, ``PostToolUse``, ``SessionStart``).
        tool_name (str): Name of the tool, for tool events.
        tool_input (dict[str, Any]): Arguments of the tool call.
        agent_type (Optional[str]): Subagent type when the hook fires inside a subagent.
        cwd (Optional[str]): Working directory of the session.
        raw (dict[str, Any]): The whole input.
    """

    event: str
    tool_name: str = ""
    tool_input: dict[str, Any] = field(default_factory=dict)
    agent_type: Optional[str] = None
    cwd: Optional[str] = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, text: str) -> "HookInput":
        """
        Parse the hook input.

        Args:
            text (str): The JSON read from stdin (empty is accepted).

        Returns:
            HookInput: The parsed input.

        Raises:
            ValueError: Invalid JSON, or not a JSON object.
        """
        data = json.loads(text) if text.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("hook input must be a JSON object")
        tool_input = data.get("tool_input")
        return cls(
            event=str(data.get("hook_event_name", "")),
            tool_name=str(data.get("tool_name", "")),
            tool_input=tool_input if isinstance(tool_input, dict) else {},
            agent_type=data.get("agent_type") or None,
            cwd=data.get("cwd") or None,
            raw=data,
        )

    @property
    def is_plugin_agent(self) -> bool:
        """bool: True inside one of the plugin's subagents."""
        return bool(self.agent_type and self.agent_type.startswith(PLUGIN_PREFIX))

    @property
    def agent_name(self) -> Optional[str]:
        """Optional[str]: The subagent's name without the plugin namespace (e.g. ``case-paralegal``)."""
        return self.agent_type[len(PLUGIN_PREFIX):] if self.is_plugin_agent else None  # type: ignore[index]

    @property
    def in_subagent(self) -> bool:
        """bool: True inside any subagent (or a session started with ``--agent``): objections deny instead of ask."""
        return bool(self.agent_type)


@dataclass
class HookContext:
    """
    The hook input plus the project and workspace it applies to.

    Attributes:
        input (HookInput): The parsed hook input.
        project_dir (Path): The project folder.
        workspace (Optional[Workspace]): The legal workspace, if the project has one.
        config (WorkspaceConfig): Its configuration (defaults without a workspace).
    """

    input: HookInput
    project_dir: Path
    workspace: Optional[Workspace]
    config: WorkspaceConfig

    @classmethod
    def build(cls, hook_input: HookInput) -> "HookContext":
        """
        Locate the project and its workspace.

        The project is ``$CLAUDE_PROJECT_DIR``, else the input's ``cwd``, else the current directory.

        Args:
            hook_input (HookInput): The parsed hook input.

        Returns:
            HookContext: The context.

        Raises:
            WorkspaceError: ``workspace.json`` exists but is invalid.
        """
        project = os.environ.get("CLAUDE_PROJECT_DIR") or hook_input.cwd or os.getcwd()
        project_dir = Path(project).resolve()
        workspace = Workspace(project_dir) if (project_dir / "legal" / "workspace.json").is_file() else None
        config = WorkspaceConfig()
        if workspace is not None:
            config = workspace.config()
        return cls(hook_input, project_dir, workspace, config)

    @property
    def active(self) -> bool:
        """bool: Whether the hooks apply: a plugin subagent, or a project with a legal workspace."""
        return self.input.is_plugin_agent or self.workspace is not None

    def resolve(self, path: str) -> Path:
        """
        Resolve a path of a tool call.

        Args:
            path (str): Absolute, or relative to the session's working directory.

        Returns:
            Path: The absolute path with ``..`` and symlinks resolved.
        """
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = Path(self.input.cwd or self.project_dir) / candidate
        return Path(os.path.realpath(candidate))


@dataclass(frozen=True)
class Decision:
    """
    A PreToolUse objection.

    Attributes:
        permission (str): ``deny`` or ``ask`` (the hooks never ``allow``).
        reason (str): Shown to the client (ask) or to Claude (deny).
    """

    permission: str
    reason: str




# ==============================
# FUNCTIONS
# ==============================

def pre_tool_output(decision: Decision) -> str:
    """
    Build the PreToolUse output.

    Args:
        decision (Decision): The objection.

    Returns:
        str: The JSON to print.
    """
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision.permission,
            "permissionDecisionReason": decision.reason,
        }
    }, ensure_ascii=False)


def post_tool_block(reason: str) -> str:
    """
    Build a PostToolUse output that makes Claude fix something (the tool already ran).

    Args:
        reason (str): What to fix, shown to Claude.

    Returns:
        str: The JSON to print.
    """
    return json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False)


def post_tool_context(text: str) -> str:
    """
    Build a PostToolUse output that only adds context for Claude.

    Args:
        text (str): The context (warnings).

    Returns:
        str: The JSON to print.
    """
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}, ensure_ascii=False)


def session_context(text: str) -> str:
    """
    Build a SessionStart output that adds context for Claude.

    Args:
        text (str): The context.

    Returns:
        str: The JSON to print.
    """
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}, ensure_ascii=False)
