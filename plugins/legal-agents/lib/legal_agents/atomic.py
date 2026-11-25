"""Crash-safe file writes.

* ``write_*_atomic`` writes to a temporary file in the same directory and then
  renames it over the target with ``os.replace``, so readers never see a
  half-written file.
* ``create_exclusive`` creates a file only if it does not exist yet
  (``O_CREAT | O_EXCL``). Id allocation relies on it: two agents running in
  parallel can never claim the same id. Unlike ``flock``, it also behaves on
  synced folders (iCloud, Dropbox).
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import os
import tempfile
from pathlib import Path
from typing import Any




# ==============================
# FUNCTIONS
# ==============================

def write_bytes_atomic(path: Path, data: bytes) -> None:
    """
    Write bytes to a file atomically, creating its parent folders.

    Args:
        path (Path): Target file.
        data (bytes): Content to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
    except BaseException:
        # Never leave the temporary file behind, whatever went wrong.
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def write_text_atomic(path: Path, text: str) -> None:
    """
    Write UTF-8 text to a file atomically.

    Args:
        path (Path): Target file.
        text (str): Content to write.
    """
    write_bytes_atomic(path, text.encode("utf-8"))


def dumps_json(obj: Any) -> str:
    """
    Serialize an object the way every legal-agents JSON file is written.

    Args:
        obj (Any): JSON-serializable object.

    Returns:
        str: Pretty-printed UTF-8 JSON, ending with a newline.
    """
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def write_json_atomic(path: Path, obj: Any) -> None:
    """
    Write an object as pretty-printed UTF-8 JSON, atomically.

    Args:
        path (Path): Target file.
        obj (Any): JSON-serializable object.
    """
    write_text_atomic(path, dumps_json(obj))


def create_exclusive(path: Path, data: bytes) -> None:
    """
    Create a file with the given content only if it does not exist.

    Args:
        path (Path): File to create. Its parent folders are created if needed.
        data (bytes): Content of the new file.

    Raises:
        FileExistsError: Another writer created ``path`` first.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        # A half-written file would hold the id forever: remove it.
        os.unlink(str(path))
        raise
