"""File-per-entry storage for the authority registry.

* One JSON file per entry: ``authorities/A-NNN.json``. Ids are claimed with
  ``O_CREAT | O_EXCL``, so parallel writers never collide.
* Snapshots are content-addressed (``snapshots/sha256-<hex>.txt``): writing the
  same text twice is a no-op, and an entry never points to text that changed.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
from pathlib import Path
from typing import Callable, Optional

# Internal:
from ..atomic import dumps_json, write_bytes_atomic, write_json_atomic, write_text_atomic
from ..errors import RegistryError
from ..ids import allocate_file, highest_number
from ..sources.normalize import sha256_hex, text_sha256
from ..workspace import Matter
from .model import Authority, SnapshotRef




# ==============================
# CLASSES
# ==============================

class AuthorityStore:
    """
    Read and write the authorities of one matter.

    Args:
        matter (Matter): The matter whose ``authorities/`` folder is used.
    """

    def __init__(self, matter: Matter) -> None:
        self.matter = matter
        self.directory = matter.authorities_dir

    # -- reading ---------------------------------------------------------------
    def path_for(self, authority_id: str) -> Path:
        """
        Path of an entry's file.

        Args:
            authority_id (str): The entry id.

        Returns:
            Path: ``authorities/<id>.json``.
        """
        return self.directory / f"{authority_id}.json"

    def ids(self) -> list[str]:
        """
        List the registered ids.

        Returns:
            list[str]: Every ``A-`` id with a file, sorted.
        """
        if not self.directory.is_dir():
            return []
        return sorted(p.stem for p in self.directory.glob("A-*.json"))

    def exists(self, authority_id: str) -> bool:
        """
        Whether an entry exists.

        Args:
            authority_id (str): The entry id.

        Returns:
            bool: True if its file exists.
        """
        return self.path_for(authority_id).is_file()

    def get(self, authority_id: str) -> Authority:
        """
        Read an entry.

        Args:
            authority_id (str): The entry id.

        Returns:
            Authority: The validated entry.

        Raises:
            RegistryError: The entry does not exist, is unreadable or is malformed.
        """
        path = self.path_for(authority_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RegistryError(f"{authority_id} is not registered in {self.matter.slug}") from None
        except (OSError, ValueError) as exc:
            raise RegistryError(f"{path}: {exc}") from None
        entry = Authority.from_dict(data)
        if entry.id != authority_id:
            raise RegistryError(f"{path}: file name and id ({entry.id}) disagree")
        return entry

    def all(self) -> list[Authority]:
        """
        Read every entry, superseded ones included.

        Returns:
            list[Authority]: The entries, sorted by id.

        Raises:
            RegistryError: At the first broken file.
        """
        return [self.get(i) for i in self.ids()]

    def all_lenient(self) -> tuple[list[Authority], list[str]]:
        """
        Read every readable entry, reporting broken files instead of raising (for hooks).

        Returns:
            tuple[list[Authority], list[str]]: The readable entries and one message per broken file.
        """
        good: list[Authority] = []
        problems: list[str] = []
        for authority_id in self.ids():
            try:
                good.append(self.get(authority_id))
            except RegistryError as exc:
                problems.append(str(exc))
        return good, problems

    def find_same(self, kind: str, system: str, source_id: str, block: Optional[str], as_of: str) -> Optional[Authority]:
        """
        Find the active entry for the same unit and date (makes registration idempotent).

        Args:
            kind (str): Entry kind.
            system (str): Source system.
            source_id (str): Identifier at the source.
            block (Optional[str]): BOE block, if any.
            as_of (str): The ``as_of`` date (ISO).

        Returns:
            Optional[Authority]: The matching entry, or None.
        """
        for entry in self.all():
            if (
                entry.is_active
                and entry.kind == kind
                and entry.source.system == system
                and entry.source.id == source_id
                and entry.source.block == block
                and entry.as_of == as_of
            ):
                return entry
        return None

    def snapshot_text(self, entry: Authority) -> str:
        """
        Read the stored text of an entry.

        Args:
            entry (Authority): The entry.

        Returns:
            str: The snapshot text.

        Raises:
            RegistryError: The snapshot file is missing.
        """
        path = self.matter.path / entry.snapshot.text_path
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise RegistryError(f"{entry.id}: snapshot missing ({entry.snapshot.text_path})") from None

    # -- writing ---------------------------------------------------------------
    def save_snapshot(self, text: str, raw: Optional[bytes] = None, raw_ext: str = "bin") -> SnapshotRef:
        """
        Store a text (and the raw response) content-addressed.

        Args:
            text (str): The unit's text.
            raw (Optional[bytes]): The raw official response, if any.
            raw_ext (str): File extension for the raw response.

        Returns:
            SnapshotRef: Where the text and the raw response are, with their hashes.
        """
        digest = text_sha256(text)
        text_path = self.matter.snapshots_dir / f"sha256-{digest}.txt"
        if not text_path.exists():
            write_text_atomic(text_path, text)
        raw_rel: Optional[str] = None
        raw_digest: Optional[str] = None
        if raw is not None:
            raw_digest = sha256_hex(raw)
            raw_path = self.matter.snapshots_dir / f"sha256-{raw_digest}.raw.{raw_ext.lstrip('.')}"
            if not raw_path.exists():
                write_bytes_atomic(raw_path, raw)
            raw_rel = self.matter.relative(raw_path)
        return SnapshotRef(
            text_path=self.matter.relative(text_path),
            sha256_normalized=digest,
            raw_path=raw_rel,
            sha256_raw=raw_digest,
        )

    def add(self, build: Callable[[str], Authority]) -> Authority:
        """
        Claim the next ``A-`` id and write the entry built for it.

        Args:
            build (Callable[[str], Authority]): Builds the entry for a candidate id.

        Returns:
            Authority: The entry written.

        Raises:
            RegistryError: The built entry is invalid.
        """
        built: dict[str, Authority] = {}

        def content_for(candidate: str) -> bytes:
            entry = build(candidate)
            entry.validate()
            built[candidate] = entry
            return dumps_json(entry.to_dict()).encode("utf-8")

        # Superseded entries keep their files, so highest_number never reuses an id.
        claimed = allocate_file(self.directory, "A", ".json", content_for)
        return built[claimed]

    def update(self, entry: Authority) -> None:
        """
        Rewrite an existing entry (check results, supersession).

        Args:
            entry (Authority): The updated entry.

        Raises:
            RegistryError: The entry does not exist or is invalid.
        """
        if not self.exists(entry.id):
            raise RegistryError(f"cannot update {entry.id}: not registered")
        entry.validate()
        write_json_atomic(self.path_for(entry.id), entry.to_dict())

    def supersede(self, old_id: str, new_id: str) -> Authority:
        """
        Mark an entry as replaced by a newer one.

        Args:
            old_id (str): The entry to retire.
            new_id (str): The active entry that replaces it.

        Returns:
            Authority: The retired entry.

        Raises:
            RegistryError: Same id, missing entries, or ``new_id`` is itself superseded.
        """
        if old_id == new_id:
            raise RegistryError("an entry cannot supersede itself")
        new = self.get(new_id)
        if not new.is_active:
            raise RegistryError(f"{new_id} is itself superseded")
        old = self.get(old_id)
        old.status = f"superseded_by:{new_id}"
        self.update(old)
        return old

    def next_number(self) -> int:
        """
        Number the next entry would get.

        Returns:
            int: The highest number in use plus one.
        """
        return highest_number(self.ids(), "A") + 1
