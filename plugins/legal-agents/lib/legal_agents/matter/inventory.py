"""Inventory of the client's original documents (``documents/``).

Each file gets a ``DOC-NNN`` id and its SHA-256. Rerunning the inventory
detects originals that were modified or removed since they were first seen,
so "documents are immutable" is checked, not just promised.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
from dataclasses import dataclass
from typing import Any

# Internal:
from ..atomic import write_json_atomic, write_text_atomic
from ..clock import Clock, iso_timestamp
from ..ids import format_id, highest_number
from ..sources.normalize import sha256_hex
from ..workspace import Matter




# ==============================
# CONSTANTS
# ==============================

# System files that are never client documents.
IGNORED_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}




# ==============================
# CLASSES
# ==============================

@dataclass
class InventoryResult:
    """
    Outcome of an inventory run.

    Attributes:
        new (list[str]): Ids given to documents seen for the first time.
        modified (list[str]): Ids of originals whose content changed.
        missing (list[str]): Ids of originals that are no longer there.
        total (int): Documents in the inventory.
    """

    new: list[str]
    modified: list[str]
    missing: list[str]
    total: int




# ==============================
# FUNCTIONS
# ==============================

def _load_state(matter: Matter) -> dict[str, Any]:
    """
    Read the inventory state.

    Args:
        matter (Matter): The matter.

    Returns:
        dict[str, Any]: The state (an empty inventory if missing or unreadable).
    """
    try:
        data = json.loads(matter.evidence_state.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"files": {}}
    except (FileNotFoundError, ValueError):
        return {"files": {}}


def take_inventory(matter: Matter, clock: Clock) -> InventoryResult:
    """
    Hash every original, give new ones a ``DOC-`` id, and flag changes.

    Writes ``.evidence.json`` (state) and ``EVIDENCE.md`` (table).

    Args:
        matter (Matter): The matter.
        clock (Clock): Source of the current time.

    Returns:
        InventoryResult: New, modified and missing documents.
    """
    state = _load_state(matter)
    files: dict[str, dict[str, Any]] = state.setdefault("files", {})
    now = iso_timestamp(clock)
    seen: set[str] = set()
    new: list[str] = []
    modified: list[str] = []
    next_number = highest_number([v.get("id", "") for v in files.values()], "DOC") + 1
    base = matter.documents_dir
    for path in sorted(p for p in base.rglob("*") if p.is_file()) if base.is_dir() else []:
        relative = path.relative_to(matter.path).as_posix()
        if path.name in IGNORED_NAMES or any(part.startswith(".") for part in path.relative_to(base).parts):
            continue
        seen.add(relative)
        digest = sha256_hex(path.read_bytes())
        entry = files.get(relative)
        if entry is None:
            files[relative] = {"id": format_id("DOC", next_number), "sha256": digest, "size": path.stat().st_size,
                               "first_seen": now, "status": "presente"}
            new.append(format_id("DOC", next_number))
            next_number += 1
        elif entry.get("sha256") != digest:
            # The first hash is kept: it is the reference the original is compared with.
            entry["status"] = "MODIFICADO"
            entry["current_sha256"] = digest
            modified.append(entry["id"])
        else:
            entry["status"] = "presente"
            entry.pop("current_sha256", None)
    missing = []
    for relative, entry in files.items():
        if relative not in seen:
            entry["status"] = "AUSENTE"
            missing.append(entry["id"])
    state["updated_at"] = now
    write_json_atomic(matter.evidence_state, state)
    write_text_atomic(matter.evidence_md, render_evidence(matter, files))
    return InventoryResult(new=new, modified=modified, missing=missing, total=len(files))


def render_evidence(matter: Matter, files: dict[str, dict[str, Any]]) -> str:
    """
    Render ``EVIDENCE.md``.

    Args:
        matter (Matter): The matter.
        files (dict[str, dict[str, Any]]): The inventory, by path relative to the matter.

    Returns:
        str: The Markdown table, in Spanish.
    """
    lines = [
        f"# Documentos — {matter.slug}",
        "",
        "> Generado por `legal-matter docs-inventory`. No lo edites a mano.",
        "> Un original MODIFICADO o AUSENTE debe explicarse antes de usarlo como prueba.",
        "",
        "| Id | Fichero | Bytes | SHA-256 | Visto por primera vez | Estado |",
        "|---|---|---|---|---|---|",
    ]
    for relative, entry in sorted(files.items(), key=lambda kv: kv[1].get("id", "")):
        lines.append(f"| {entry['id']} | {relative.replace('|', '/')} | {entry.get('size', '')} | "
                     f"{str(entry.get('sha256', ''))[:16]}… | {entry.get('first_seen', '')} | {entry.get('status', '')} |")
    if not files:
        lines.append("| — | (sin documentos) | — | — | — | — |")
    return "\n".join(lines) + "\n"
