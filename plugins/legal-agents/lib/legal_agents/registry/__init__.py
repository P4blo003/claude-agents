"""Per-matter registry of verified authorities (``authorities/A-NNN.json``)."""


# ==============================
# IMPORTS
# ==============================

# Internal:
from .model import (
    Authority,
    CheckRecord,
    SnapshotRef,
    SourceRef,
    VersionInfo,
    BLOCKING_STATES,
    CHANGE_STATES,
    CHECK_STATES,
    KINDS,
    VERIFICATION_LEVELS,
)
from .store import AuthorityStore




# ==============================
# EXPORTS
# ==============================

__all__ = [
    "Authority",
    "AuthorityStore",
    "CheckRecord",
    "SnapshotRef",
    "SourceRef",
    "VersionInfo",
    "BLOCKING_STATES",
    "CHANGE_STATES",
    "CHECK_STATES",
    "KINDS",
    "VERIFICATION_LEVELS",
]
