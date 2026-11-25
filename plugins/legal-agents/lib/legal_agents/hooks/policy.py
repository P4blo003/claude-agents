"""Who may write where, and run what: the permission policy as data.

Adding an agent, a folder or a command means editing these tables, not the
checks that apply them.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
from dataclasses import dataclass, field
from typing import Mapping




# ==============================
# CONSTANTS
# ==============================

# Wildcard: every subcommand of a CLI.
ANY_SUBCOMMAND = "*"




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class CommandRule:
    """
    Allowed subcommands of one CLI, and flags that are forbidden even then.

    Attributes:
        subcommands (frozenset[str]): Allowed subcommands (``ANY_SUBCOMMAND`` for all).
        forbidden_flags (frozenset[str]): Flags rejected anywhere in the command.
    """

    subcommands: frozenset[str]
    forbidden_flags: frozenset[str] = frozenset()

    def allows(self, subcommand: str) -> bool:
        """
        Whether a subcommand is allowed.

        Args:
            subcommand (str): The subcommand.

        Returns:
            bool: True if allowed.
        """
        return ANY_SUBCOMMAND in self.subcommands or subcommand in self.subcommands


@dataclass(frozen=True)
class AgentPolicy:
    """
    Permissions of one plugin subagent.

    Attributes:
        write_dirs (tuple[str, ...]): Folders inside the matter where it creates and edits files.
        create_only_dirs (tuple[str, ...]): Folders inside the matter where it may only create new files.
        commands (Mapping[str, CommandRule]): CLIs it may run, by bare program name.
    """

    write_dirs: tuple[str, ...] = ()
    create_only_dirs: tuple[str, ...] = ()
    commands: Mapping[str, CommandRule] = field(default_factory=dict)




# ==============================
# POLICY
# ==============================

# Read-only subcommands of legal-sources (``verify`` only writes with --record).
SOURCES_READ_ONLY = frozenset({
    "search", "show-norm", "index", "show-block", "changes", "sumario", "eu-versions", "fetch",
    "list", "show", "quote-check", "cite-check", "verify",
})
# Subcommands of legal-deadline for deadline-clerk (``set-status`` is the coordinator's).
DEADLINE_CLERK = frozenset({"regime", "calendar", "compute", "explain", "recheck", "render", "upcoming"})

AGENT_POLICIES: Mapping[str, AgentPolicy] = {
    "case-paralegal": AgentPolicy(write_dirs=("facts",)),
    "legal-researcher": AgentPolicy(
        write_dirs=("authorities/notes",),
        commands={"legal-sources": CommandRule(frozenset({ANY_SUBCOMMAND}))},
    ),
    "deadline-clerk": AgentPolicy(
        write_dirs=("deadlines/regimes", "deadlines/calendars", "deadlines/requests"),
        commands={
            "legal-deadline": CommandRule(DEADLINE_CLERK),
            "legal-sources": CommandRule(frozenset({"list", "show", "quote-check"})),
        },
    ),
    "legal-analyst": AgentPolicy(write_dirs=("analysis",)),
    "legal-drafter": AgentPolicy(write_dirs=("drafts",)),
    "opposing-counsel": AgentPolicy(
        create_only_dirs=("reviews",),
        commands={"legal-sources": CommandRule(SOURCES_READ_ONLY, forbidden_flags=frozenset({"--record"}))},
    ),
}

# Files and folders (relative to a matter) that only the CLIs write. Nobody edits them by hand.
CLI_MANAGED = (
    "authorities/A-*.json",
    "authorities/snapshots/*",
    "deadlines/P-*.json",
    "DEADLINES.md",
    "EVIDENCE.md",
    ".evidence.json",
)
# Same, relative to legal/.
CLI_MANAGED_WORKSPACE = ("INDEX.md", ".matter-numbers/*")

# The client's originals: never modified; a new file needs the client's confirmation.
ORIGINALS_DIR = "documents"

# Tools that write files.
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
