"""Shared test helpers (imported by every test module).

Run the suite with:  python3 -I -m unittest discover -s plugins/legal-agents/tests -t plugins/legal-agents/tests
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Mapping, Optional




# ==============================
# CONSTANTS
# ==============================

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
LIB = PLUGIN_ROOT / "lib"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The package is not installed: make it importable before importing it.
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

# Internal (after the path setup above):
from legal_agents import TOOL_VERSION  # noqa: E402
from legal_agents.clock import FixedClock  # noqa: E402
from legal_agents.registry.model import Authority, CheckRecord, SourceRef, VersionInfo  # noqa: E402
from legal_agents.registry.store import AuthorityStore  # noqa: E402
from legal_agents.sources.http import HttpResponse  # noqa: E402
from legal_agents.workspace import Matter, Workspace  # noqa: E402

# Every test runs at this instant.
NOW = dt.datetime(2026, 11, 25, 9, 0, tzinfo=dt.timezone.utc)
CLOCK = FixedClock(NOW)
SLUG = "2026-001-prueba"




# ==============================
# CLASSES
# ==============================

class FakeHttp:
    """
    Offline HTTP client: routes are URL substrings, and the longest matching route wins.

    Args:
        routes (Mapping[str, HttpResponse]): Responses by URL substring.

    Attributes:
        calls (list[str]): Every URL requested, in order.
    """

    def __init__(self, routes: Mapping[str, HttpResponse]) -> None:
        self.routes = dict(routes)
        self.calls: list[str] = []

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None) -> HttpResponse:
        """
        Answer a GET from the routes.

        Args:
            url (str): Requested URL.
            headers (Optional[Mapping[str, str]]): Ignored.

        Returns:
            HttpResponse: The matching response, or a 404 when no route matches.
        """
        self.calls.append(url)
        matches = [key for key in self.routes if key in url]
        if not matches:
            return HttpResponse(url=url, status=404, body=b"")
        response = self.routes[max(matches, key=len)]
        return HttpResponse(url=url, status=response.status, body=response.body, headers=response.headers)


class WorkspaceCase(unittest.TestCase):
    """
    A fresh project with ``legal/workspace.json`` and one matter, in a temporary folder.
    """

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="legal-agents-test-")).resolve()
        legal = self.tmp / "legal"
        legal.mkdir()
        (legal / "workspace.json").write_text(json.dumps({"schema": 1, "stale_days": 30}), encoding="utf-8")
        self.workspace = Workspace(self.tmp)
        self.matter = self.make_matter(SLUG)
        self.store = AuthorityStore(self.matter)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_matter(self, slug: str, settings: Optional[dict] = None) -> Matter:
        """
        Create a matter folder with its layout and a ``matter.json``.

        Args:
            slug (str): The matter's folder name.
            settings (Optional[dict]): Extra ``matter.json`` keys.

        Returns:
            Matter: The matter.
        """
        matter = Matter(self.tmp / "legal" / slug)
        for folder in Matter.SUBFOLDERS:
            (matter.path / folder).mkdir(parents=True, exist_ok=True)
        (matter.path / "matter.json").write_text(json.dumps({"schema": 1, "title": "Prueba", **(settings or {})}), encoding="utf-8")
        return matter

    def add_authority(self, text: str, citation: str = "Norma de prueba", state: str = "unchanged",
                      verification: str = "full_text", as_of: str = "2026-01-01",
                      checked_at: str = "2026-11-25T08:00:00Z", metadata: Optional[dict] = None,
                      store: Optional[AuthorityStore] = None) -> Authority:
        """
        Register a synthetic authority whose snapshot is ``text``.

        Args:
            text (str): The snapshot text.
            citation (str): Its citation.
            state (str): State of its last check.
            verification (str): Verification level.
            as_of (str): Its ``as_of`` date.
            checked_at (str): When it was last checked.
            metadata (Optional[dict]): Its metadata.
            store (Optional[AuthorityStore]): Registry to use (default: the matter's).

        Returns:
            Authority: The registered entry.
        """
        store = store or self.store
        snapshot = store.save_snapshot(text)

        def build(authority_id: str) -> Authority:
            return Authority(
                id=authority_id, kind="web", citation=citation,
                source=SourceRef(system="web", id=f"https://www.boe.es/test/{authority_id}", url_fetched="https://www.boe.es/test"),
                as_of=as_of, as_of_reason="fecha de prueba", version=VersionInfo(), metadata=dict(metadata or {}),
                metadata_origin="official_page", verification=verification, snapshot=snapshot,
                last_check=CheckRecord(at=checked_at, tool_version=TOOL_VERSION, state=state),
                registered={"at": checked_at, "by": "test", "tool_version": TOOL_VERSION},
            )

        return store.add(build)

    def write_facts(self, rows: list[tuple[str, str, str, str]]) -> None:
        """
        Write ``facts/FACTS.md``.

        Args:
            rows (list[tuple[str, str, str, str]]): (id, date, fact, status) per row.
        """
        lines = ["| Id | Fecha | Hecho | Fuente | Estado |", "|---|---|---|---|---|"]
        lines += [f"| {i} | {d} | {h} | DOC-001 | {s} |" for i, d, h, s in rows]
        self.matter.facts_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_json(self, path: Path, data: dict) -> None:
        """
        Write a JSON file, creating its folder.

        Args:
            path (Path): Target file.
            data (dict): Content.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")




# ==============================
# FUNCTIONS
# ==============================

def fixture_bytes(name: str) -> bytes:
    """
    Read a recorded response from ``tests/fixtures``.

    Args:
        name (str): File name.

    Returns:
        bytes: Its content.
    """
    return (FIXTURES / name).read_bytes()


def ok(body: bytes, content_type: str = "application/json") -> HttpResponse:
    """
    Build a successful response for ``FakeHttp``.

    Args:
        body (bytes): Response body.
        content_type (str): ``Content-Type`` header.

    Returns:
        HttpResponse: A 200 response.
    """
    return HttpResponse(url="", status=200, body=body, headers={"content-type": content_type})
