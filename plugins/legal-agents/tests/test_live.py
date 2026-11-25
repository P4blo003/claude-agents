"""Live smoke tests against the real official sources. Opt-in: LEGAL_AGENTS_LIVE=1.

They check that the recorded formats still match what the sources serve today,
and that the system Python can talk TLS to them.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import os
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import CLOCK, WorkspaceCase

# Internal:
from legal_agents.authorities import AuthorityService
from legal_agents.errors import NotInForceError
from legal_agents.registry.store import AuthorityStore
from legal_agents.sources.base import Locator
from legal_agents.sources.catalog import default_catalog
from legal_agents.sources.http import UrllibClient, default_client, require_ok
from legal_agents.sources.normalize import quote_in_text




# ==============================
# CONSTANTS
# ==============================

LIVE = os.environ.get("LEGAL_AGENTS_LIVE") == "1"




# ==============================
# CLASSES
# ==============================

@unittest.skipUnless(LIVE, "set LEGAL_AGENTS_LIVE=1 to run live checks against official sources")
class LiveSourcesTests(WorkspaceCase):
    """
    Registration against the real BOE, CELLAR and Tribunal Constitucional.
    """

    def setUp(self) -> None:
        super().setUp()
        catalog = default_catalog(default_client(), self.matter, ["boe.es"])
        self.service = AuthorityService(AuthorityStore(self.matter), catalog, CLOCK)

    def test_python_tls_reaches_the_sources(self) -> None:
        client = UrllibClient(timeout_s=30)
        for url in ("https://www.boe.es/datosabiertos/api/legislacion-consolidada/id/BOE-A-2015-10565/metadatos",
                    "https://hj.tribunalconstitucional.es/HJ/es/Resolucion/Show/30000"):
            require_ok(client.get(url, {"Accept": "application/json"}), url)

    def test_boe_versions_by_date(self) -> None:
        locator = Locator("boe_block", "BOE-A-2015-10565", block="a30")
        entry = self.service.register(locator, "2026-03-01", "prueba en vivo", "art. 30", "live-test").authority
        text = self.service.store.snapshot_text(entry)
        self.assertTrue(quote_in_text("Cuando el último día del plazo sea inhábil, se entenderá prorrogado al primer día hábil siguiente", text))
        with self.assertRaises(NotInForceError):
            self.service.register(locator, "2016-01-01", "antes de la entrada en vigor", "", "live-test")
        old = self.service.register(Locator("boe_block", "BOE-A-2015-11430", block="a34"), "2020-01-01", "prueba", "", "live-test").authority
        new = self.service.register(Locator("boe_block", "BOE-A-2015-11430", block="a34"), "2024-01-01", "prueba", "", "live-test").authority
        self.assertNotEqual(old.version.id_norma, new.version.id_norma)
        self.assertEqual(self.service.check(entry).state, "unchanged")

    def test_eu_and_constitutional_court(self) -> None:
        gdpr = self.service.register(Locator("eu_celex", "32016R0679"), "2026-01-10", "prueba", "art. 6", "live-test").authority
        self.assertTrue(gdpr.version.id_norma.startswith("02016R0679"))  # type: ignore[union-attr]
        tc = self.service.register(Locator("tc", "30000"), "2026-01-10", "prueba", "", "live-test").authority
        self.assertIn("ECLI:ES:TC:", tc.citation)




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
