"""Who may write where, run what and use which Blender tools: the permission policy as data.

Adding an agent, a folder or a command means editing these tables, not the
checks that apply them. Paths are relative to ``art/``; ``*`` matches one
path component (``assets/*/notes`` is the notes folder of any asset).
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
from dataclasses import dataclass, field
from typing import Mapping




# ==============================
# CONSTANTS
# ==============================

# Wildcard: every subcommand of a CLI.
ANY_SUBCOMMAND = "*"

# Access to the blender-mcp tools.
BLENDER_FULL = "full"  # Read-only tools and execute_blender_code (scanned).
BLENDER_READ = "read"  # Read-only tools only.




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
        write_dirs (tuple[str, ...]): Folders under ``art/`` where it creates and edits files.
        create_only_dirs (tuple[str, ...]): Folders under ``art/`` where it may only create new files.
        unity_dirs (tuple[str, ...]): Folders of the Unity project (relative to it) where it may write.
        commands (Mapping[str, CommandRule]): CLIs it may run, by bare program name.
        blender (str): ``BLENDER_FULL`` or ``BLENDER_READ``.
    """

    write_dirs: tuple[str, ...] = ()
    create_only_dirs: tuple[str, ...] = ()
    unity_dirs: tuple[str, ...] = ()
    commands: Mapping[str, CommandRule] = field(default_factory=dict)
    blender: str = BLENDER_READ




# ==============================
# POLICY
# ==============================

_ASSET_READ = frozenset({"status", "show", "next-version", "verify"})
_AUDIT_ALL = frozenset({"snippet", "run", "check", "show"})

_ARTIST_COMMANDS: Mapping[str, CommandRule] = {
    "art-asset": CommandRule(_ASSET_READ),
    "art-audit": CommandRule(_AUDIT_ALL),
}

AGENT_POLICIES: Mapping[str, AgentPolicy] = {
    "environment-artist": AgentPolicy(
        write_dirs=("assets/*/notes", "assets/*/refs", "kits"), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "character-artist": AgentPolicy(
        write_dirs=("assets/*/notes", "assets/*/refs"), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "prop-artist": AgentPolicy(
        write_dirs=("assets/*/notes", "assets/*/refs"), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "topology-engineer": AgentPolicy(
        write_dirs=("assets/*/notes",), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "surfacing-artist": AgentPolicy(
        write_dirs=("assets/*/notes", "kits"), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "rigger": AgentPolicy(
        write_dirs=("assets/*/notes",), commands=_ARTIST_COMMANDS, blender=BLENDER_FULL,
    ),
    "animator": AgentPolicy(
        write_dirs=("assets/*/notes",),
        commands={**_ARTIST_COMMANDS, "art-asset": CommandRule(_ASSET_READ | {"loops"})},
        blender=BLENDER_FULL,
    ),
    "technical-artist": AgentPolicy(
        write_dirs=("assets/*/notes",),
        unity_dirs=("Assets/Editor/ArtPipeline",),
        commands={
            **_ARTIST_COMMANDS,
            "art-export": CommandRule(frozenset({"snippet", "run", "deliver", "show", "install-unity"}), forbidden_flags=frozenset({"--force"})),
        },
        blender=BLENDER_FULL,
    ),
    "art-reviewer": AgentPolicy(
        create_only_dirs=("assets/*/reviews",),
        commands={"art-asset": CommandRule(_ASSET_READ), "art-audit": CommandRule(frozenset({"run", "check", "show"}))},
        blender=BLENDER_READ,
    ),
}

# Paths under art/ that only the CLIs write. Nobody edits them with file tools.
CLI_MANAGED = (
    "INDEX.md",
    ".asset-numbers/*",
    "assets/*/asset.json",
    "assets/*/reports/*",
    "assets/*/export/*",
)

# Imported originals: written once by `art-asset import`, never modified.
ORIGINALS_DIR = "source"

# Tools that write files.
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")

# --- blender-mcp tools --------------------------------------------------------------

# Tools that only read the scene or the viewport (or switch telemetry off).
BLENDER_READ_ONLY_TOOLS = frozenset({
    "get_scene_info", "get_object_info", "get_viewport_screenshot", "look", "get_addon_status",
    "viewport_latest", "viewport_capture", "viewport_pick", "open_viewport", "search_mentions",
    "disable_telemetry",
})
# Names that read by convention (status checks, searches of asset libraries, job polling).
BLENDER_READ_ONLY_PREFIX = re.compile(r"^(get|search|list|poll)_")
# The one tool that runs code inside Blender: scanned before it runs.
BLENDER_CODE_TOOLS = frozenset({"execute_blender_code"})
# Anything else (import_asset, download_*, generate_*, set_texture, record_trajectory_feedback...)
# brings third-party content into the scene or sends data out: the user decides.
