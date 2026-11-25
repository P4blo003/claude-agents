"""Normalization, ids, atomic writes, workspace and registry storage."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import os
import threading
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import WorkspaceCase

# Internal:
from legal_agents.atomic import create_exclusive, write_json_atomic
from legal_agents.clock import FixedClock, today
from legal_agents.errors import RegistryError, WorkspaceError
from legal_agents.ids import allocate_file, format_id, highest_number, parse_id
from legal_agents.registry.model import Authority, most_severe
from legal_agents.sources.normalize import normalize_text, quote_in_text, text_sha256
from legal_agents.workspace import Workspace, WorkspaceConfig




# ==============================
# CLASSES
# ==============================

class NormalizeTests(unittest.TestCase):
    """
    Hashing ignores formatting but not words; quotes match literally.
    """

    def test_whitespace_and_compatibility_forms_do_not_change_the_hash(self) -> None:
        self.assertEqual(text_sha256("Artículo 30.\n  Cómputo   de plazos."), text_sha256("Artículo 30. Cómputo de plazos."))
        self.assertEqual(normalize_text("a­b c"), "ab c")

    def test_any_change_in_the_words_changes_the_hash(self) -> None:
        self.assertNotEqual(text_sha256("plazo de diez días"), text_sha256("plazo de quince días"))

    def test_quote_matching_ignores_quote_marks_and_ellipses_but_not_words(self) -> None:
        text = "4. Si el plazo se fija en meses o años, éstos se computarán a partir del día siguiente."
        self.assertTrue(quote_in_text("«…se computarán a partir del día siguiente…»", text))
        self.assertTrue(quote_in_text("Si el plazo se fija en\nmeses o años", text))
        self.assertFalse(quote_in_text("se computarán a partir del mismo día", text))

    def test_short_quotes_never_match(self) -> None:
        self.assertFalse(quote_in_text("plazo", "el plazo"))


class ClockTests(unittest.TestCase):
    """
    "Today" is the date of the place, not of UTC.
    """

    def test_today_uses_the_local_date(self) -> None:
        late = FixedClock(dt.datetime(2026, 3, 10, 23, 30, tzinfo=dt.timezone.utc))  # 00:30 on 11 March in Madrid.
        self.assertEqual(today(late), dt.date(2026, 3, 11))
        self.assertEqual(today(late, "Atlantic/Canary"), dt.date(2026, 3, 10))  # 23:30 in the Canaries.
        self.assertEqual(today(late, "Not/AZone"), dt.date(2026, 3, 10))  # Unknown zone: UTC.


class IdTests(unittest.TestCase):
    """
    Id formatting and parsing.
    """

    def test_format_and_parse(self) -> None:
        self.assertEqual(format_id("A", 7), "A-007")
        self.assertEqual(parse_id("DOC-1234"), ("DOC", 1234))
        with self.assertRaises(ValueError):
            parse_id("A-7")
        self.assertEqual(highest_number(["A-001.json", "A-010.json", "P-020.json"], "A"), 10)


class AtomicAndAllocationTests(WorkspaceCase):
    """
    Exclusive creation, parallel id allocation and atomic writes.
    """

    def test_create_exclusive_refuses_existing_files(self) -> None:
        path = self.tmp / "x"
        create_exclusive(path, b"1")
        with self.assertRaises(FileExistsError):
            create_exclusive(path, b"2")
        self.assertEqual(path.read_bytes(), b"1")

    def test_parallel_allocation_never_duplicates_ids(self) -> None:
        directory = self.tmp / "ids"
        claimed: list[str] = []
        lock = threading.Lock()

        def worker() -> None:
            for _ in range(10):
                value = allocate_file(directory, "A", ".json", lambda i: i.encode())
                with lock:
                    claimed.append(value)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(claimed), 80)
        self.assertEqual(len(set(claimed)), 80)
        self.assertEqual(sorted(os.listdir(directory)), sorted(f"{c}.json" for c in claimed))

    def test_atomic_json_write(self) -> None:
        path = self.tmp / "a" / "b.json"
        write_json_atomic(path, {"ñ": 1})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"ñ": 1})
        self.assertEqual([p.name for p in path.parent.iterdir()], ["b.json"])


class WorkspaceTests(WorkspaceCase):
    """
    Locating the workspace, matter slugs and configuration.
    """

    def test_locate_walks_up_and_matters_are_listed(self) -> None:
        nested = self.matter.path / "facts"
        found = Workspace.locate(nested)
        self.assertIsNotNone(found)
        self.assertEqual(found.project_root, self.tmp)  # type: ignore[union-attr]
        self.assertEqual([m.slug for m in self.workspace.matters()], [support.SLUG])

    def test_matter_slugs_are_names_not_paths(self) -> None:
        for bad in ("../2026-001-x", "2026-001-x/../../etc", "2026-1-x", "/abs"):
            with self.assertRaises(WorkspaceError):
                self.workspace.matter(bad)

    def test_config_validation(self) -> None:
        with self.assertRaises(WorkspaceError):
            WorkspaceConfig.from_dict({"stale_days": 0})
        self.assertEqual(WorkspaceConfig.from_dict({"allowed_hosts": [".BOE.es"]}).allowed_hosts, ("boe.es",))


class RegistryStoreTests(WorkspaceCase):
    """
    The file-per-entry registry and its content-addressed snapshots.
    """

    def test_add_get_and_supersede(self) -> None:
        first = self.add_authority("texto uno de la norma")
        second = self.add_authority("texto dos de la norma")
        self.assertEqual((first.id, second.id), ("A-001", "A-002"))
        self.assertEqual(self.store.get("A-001").citation, "Norma de prueba")
        self.store.supersede("A-001", "A-002")
        self.assertEqual(self.store.get("A-001").superseded_by, "A-002")
        third = self.add_authority("texto tres")
        self.assertEqual(third.id, "A-003")  # Superseded ids are never reused.
        with self.assertRaises(RegistryError):
            self.store.supersede("A-003", "A-001")  # A-001 is superseded.

    def test_snapshots_are_content_addressed(self) -> None:
        a = self.store.save_snapshot("mismo texto")
        b = self.store.save_snapshot("mismo   texto")
        self.assertEqual(a.text_path, b.text_path)
        self.assertEqual(len(list(self.matter.snapshots_dir.iterdir())), 1)

    def test_malformed_entries_are_reported_not_trusted(self) -> None:
        self.add_authority("texto")
        (self.matter.authorities_dir / "A-002.json").write_text("{bad", encoding="utf-8")
        entries, problems = self.store.all_lenient()
        self.assertEqual([e.id for e in entries], ["A-001"])
        self.assertEqual(len(problems), 1)
        with self.assertRaises(RegistryError):
            Authority.from_dict({**self.store.get("A-001").to_dict(), "kind": "rumour"})

    def test_most_severe(self) -> None:
        self.assertEqual(most_severe(["pending_vigencia", "derogated"]), "derogated")
        self.assertEqual(most_severe([]), "unchanged")




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
