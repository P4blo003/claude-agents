"""Source adapters (offline, with recorded official responses) and the register/verify service."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import CLOCK, FakeHttp, WorkspaceCase, fixture_bytes, ok

# Internal:
from legal_agents.authorities import AuthorityService
from legal_agents.errors import NotInForceError, RegistryError, SourceError
from legal_agents.registry.store import AuthorityStore
from legal_agents.sources.base import Locator, VersionCandidate, select_version
from legal_agents.sources.boe import BoeAdapter, build_query, parse_block, parse_diario
from legal_agents.sources.catalog import default_catalog
from legal_agents.sources.cellar import CellarAdapter, split_celex
from legal_agents.sources.hosts import HostPolicy
from legal_agents.sources.http import HttpResponse
from legal_agents.sources.tc import TcAdapter
from legal_agents.sources.web import WebAdapter




# ==============================
# CONSTANTS
# ==============================

TODAY = dt.date(2026, 11, 25)
API = "datosabiertos/api/legislacion-consolidada/id/"




# ==============================
# CLASSES
# ==============================

class VersionSelectionTests(unittest.TestCase):
    """
    Choosing the version in force on a date, and flagging later and pending versions.
    """

    def test_selects_the_version_in_force_and_flags_later_ones(self) -> None:
        _, candidates = parse_block(fixture_bytes("boe_bloque_et_a34.xml"))
        selected, later = select_version(candidates, dt.date(2020, 1, 1), TODAY)
        self.assertEqual(selected.id_norma, "BOE-A-2019-3481")  # type: ignore[union-attr]
        self.assertEqual([v["id_norma"] for v in later], ["BOE-A-2023-15135"])
        self.assertFalse(later[0]["pending"])

    def test_future_versions_are_pending(self) -> None:
        candidates = [VersionCandidate("X", "2026-01-01", "2026-01-02"), VersionCandidate("Y", "2026-11-01", "2027-01-01")]
        selected, later = select_version(candidates, dt.date(2026, 6, 1), TODAY)
        self.assertEqual(selected.id_norma, "X")  # type: ignore[union-attr]
        self.assertTrue(later[0]["pending"])

    def test_nothing_in_force_before_the_first_version(self) -> None:
        candidates = [VersionCandidate("X", "2016-10-02", "2016-10-02")]
        self.assertIsNone(select_version(candidates, dt.date(2015, 1, 1), TODAY)[0])


class BoeAdapterTests(unittest.TestCase):
    """
    The BOE adapter against recorded API responses.
    """

    def setUp(self) -> None:
        self.http = FakeHttp(boe_routes())
        self.adapter = BoeAdapter(self.http)

    def test_block_retrieval_builds_metadata_from_the_official_response(self) -> None:
        result = self.adapter.retrieve(Locator("boe_block", "BOE-A-2015-10565", block="a30"), dt.date(2026, 3, 1), TODAY)
        self.assertIn("Ley 39/2015", result.citation)
        self.assertIn("Artículo 30", result.citation)
        self.assertEqual(result.version.fecha_vigencia, "2016-10-02")
        self.assertEqual(result.verification, "full_text")
        self.assertIn("Cuando el último día del plazo sea inhábil", result.text)
        self.assertEqual(result.metadata["url_eli"], "https://www.boe.es/eli/es/l/2015/10/01/39")
        self.assertEqual(result.states, [])

    def test_older_as_of_selects_the_older_wording_and_reports_later_versions(self) -> None:
        result = self.adapter.retrieve(Locator("boe_block", "BOE-A-2015-11430", block="a34"), dt.date(2020, 1, 1), TODAY)
        self.assertEqual(result.version.id_norma, "BOE-A-2019-3481")
        self.assertIn("newer_version", result.states)

    def test_derogated_before_as_of_is_refused(self) -> None:
        with self.assertRaises(NotInForceError):
            self.adapter.retrieve(Locator("boe_norm", "BOE-A-1992-26318"), dt.date(2026, 3, 1), TODAY)

    def test_derogated_after_as_of_is_registered_with_a_state(self) -> None:
        result = self.adapter.retrieve(Locator("boe_norm", "BOE-A-1992-26318"), dt.date(2015, 1, 1), TODAY)
        self.assertIn("derogated", result.states)
        self.assertEqual(result.metadata["fecha_derogacion"], "2021-04-02")
        self.assertEqual(result.verification, "metadata_only")

    def test_outdated_consolidation_caps_verification(self) -> None:
        meta = json.loads(fixture_bytes("boe_metadatos_l39.json"))
        meta["data"][0]["estado_consolidacion"] = {"codigo": "1", "texto": "Desactualizado"}
        http = FakeHttp(boe_routes(**{API + "BOE-A-2015-10565/metadatos": json.dumps(meta).encode()}))
        result = BoeAdapter(http).retrieve(Locator("boe_block", "BOE-A-2015-10565", block="a30"), dt.date(2026, 3, 1), TODAY)
        self.assertIn("consolidation_outdated", result.states)
        self.assertEqual(result.verification, "partial")

    def test_tables_keep_their_columns(self) -> None:
        xml = ("<documento><metadatos><titulo>Fiestas</titulo><fecha_publicacion>20251028</fecha_publicacion></metadatos>"
               "<texto><p>ANEXO</p><table><tr><th>Fecha</th><th>Madrid</th><th>Murcia</th></tr>"
               "<tr><td>2 Fiesta de la Comunidad de Madrid.</td><td>***</td><td></td></tr></table></texto></documento>").encode()
        meta, text = parse_diario(xml)
        self.assertEqual(meta["fecha_publicacion"], "2025-10-28")
        self.assertIn("Fecha | Madrid | Murcia\n2 Fiesta de la Comunidad de Madrid. | *** |", text)

    def test_daily_document(self) -> None:
        result = self.adapter.retrieve(Locator("boe_diario", "BOE-A-2026-24607"), dt.date(2026, 11, 25), TODAY)
        self.assertEqual(result.verification, "full_text")
        self.assertIn("inconstitucionalidad", result.citation.lower())

    def test_identifiers_and_queries_are_validated(self) -> None:
        with self.assertRaises(SourceError):
            self.adapter.retrieve(Locator("boe_block", "../etc", block="a30"), TODAY, TODAY)
        with self.assertRaises(SourceError):
            self.adapter.retrieve(Locator("boe_block", "BOE-A-2015-10565", block="a30/../x"), TODAY, TODAY)
        self.assertEqual(build_query("arrendamientos urbanos", None, "autonomico"),
                         "titulo:(arrendamientos y urbanos) and ambito@codigo:2")
        self.assertEqual(build_query(None, "39/2015", None), "numero_oficial:39/2015")
        with self.assertRaises(SourceError):
            build_query(None, "39-2015", None)

    def test_http_errors_are_source_errors(self) -> None:
        http = FakeHttp({API: HttpResponse(url="", status=503, body=b"")})
        with self.assertRaises(SourceError):
            BoeAdapter(http).retrieve(Locator("boe_norm", "BOE-A-2015-10565"), TODAY, TODAY)


class CellarTests(unittest.TestCase):
    """
    The CELLAR adapter against recorded SPARQL and XHTML responses.
    """

    def setUp(self) -> None:
        self.http = FakeHttp({
            "rdf/sparql?query=PREFIX": ok(fixture_bytes("cellar_sparql_versions_gdpr.json")),
            "rdf/sparql?query=SELECT": ok(fixture_bytes("cellar_sparql_status_gdpr.json")),
            "resource/celex/02016R0679-20160504": ok(fixture_bytes("cellar_text_gdpr_cons.xhtml"), "application/xhtml+xml"),
        })

    def test_split_celex(self) -> None:
        self.assertEqual(split_celex("02016R0679-20160504"), ("32016R0679", "2016-05-04"))
        self.assertEqual(split_celex("62014CJ0362"), ("62014CJ0362", None))
        with self.assertRaises(SourceError):
            split_celex("2016/679")

    def test_selects_consolidated_version_and_keeps_only_its_own_versions(self) -> None:
        result = CellarAdapter(self.http).retrieve(Locator("eu_celex", "32016R0679"), dt.date(2026, 1, 10), TODAY)
        self.assertEqual(result.version.id_norma, "02016R0679-20160504")
        self.assertEqual(result.metadata["consolidated_versions"], ["02016R0679-20160504"])  # 01995L0046 is filtered out.
        self.assertEqual(result.metadata["entry_into_force"], "2016-05-24")
        self.assertTrue(any("several entry-into-force dates" in w for w in result.warnings))
        self.assertIn("REGLAMENTO (UE) 2016/679", result.citation)
        self.assertIn("El presente Reglamento establece las normas", result.text)


class TcAndWebTests(unittest.TestCase):
    """
    The Tribunal Constitucional and generic web adapters.
    """

    TC_HTML = (
        "<html><head><title>Sistema HJ - Resolución: SENTENCIA 1/2024</title></head><body>"
        "<div id='menu'>Buscador</div><div id='complete_resolucion'><h2>SENTENCIA 1/2024, de 8 de enero de 2024</h2>"
        "<p>ECLI:ES:TC:2024:1</p><p>" + "Fundamento jurídico de prueba. " * 60 + "</p></div></body></html>"
    ).encode()

    def test_tc_resolution(self) -> None:
        http = FakeHttp({"Resolucion/Show/31000": ok(self.TC_HTML, "text/html; charset=utf-8")})
        result = TcAdapter(http).retrieve(Locator("tc", "31000"), TODAY, TODAY)
        self.assertEqual(result.citation, "TC, SENTENCIA 1/2024 (ECLI:ES:TC:2024:1)")
        self.assertEqual(result.metadata["fecha"], "2024-01-08")
        self.assertNotIn("Buscador", result.text)
        with self.assertRaises(SourceError):
            TcAdapter(http).retrieve(Locator("tc", "../x"), TODAY, TODAY)

    def test_web_only_on_allowed_hosts_including_redirects(self) -> None:
        policy = HostPolicy(["gencat.cat"])
        http = FakeHttp({"dogc.gencat.cat": ok(b"<html><title>DOGC</title><body><p>Texto oficial</p></body></html>", "text/html")})
        result = WebAdapter(http, policy).retrieve(Locator("web", "https://dogc.gencat.cat/x"), TODAY, TODAY)
        self.assertEqual(result.text, "Texto oficial")
        self.assertEqual(result.verification, "partial")
        for url in ("https://evil.example/x", "https://gencat.cat.evil.example/", "file:///etc/passwd", "https://u:p@gencat.cat/"):
            self.assertFalse(policy.allows(url), url)


class ServiceTests(WorkspaceCase):
    """
    Registering from a source and verifying against it later.
    """

    def service(self, http: FakeHttp) -> AuthorityService:
        """
        Build the registry service of the test matter.

        Args:
            http (FakeHttp): The fake HTTP client.

        Returns:
            AuthorityService: The service.
        """
        return AuthorityService(AuthorityStore(self.matter), default_catalog(http, self.matter, ["boe.es"]), CLOCK)

    def test_register_is_idempotent_and_verify_detects_changes(self) -> None:
        service = self.service(FakeHttp(boe_routes()))
        locator = Locator("boe_block", "BOE-A-2015-10565", block="a30")
        first = service.register(locator, "2026-03-01", "fecha de notificación, H-001", "art. 30.4", "test")
        again = service.register(locator, "2026-03-01", "otra razón", "", "test")
        self.assertTrue(first.created)
        self.assertFalse(again.created)
        self.assertEqual(first.authority.id, again.authority.id)
        self.assertEqual(service.check(first.authority).state, "unchanged")

        changed_xml = fixture_bytes("boe_bloque_l39_a30.xml").replace("se entenderá prorrogado".encode(), "se entenderá ampliado".encode())
        analysis = json.loads(fixture_bytes("boe_analisis_l39.json"))
        analysis["data"][0].setdefault("referencias", {})["posteriores"] = [
            {"posterior": [{"id_norma": "BOE-A-2099-1", "relacion": {"texto": "MODIFICA"}, "texto": "art. 30"}]}
        ]
        changed = self.service(FakeHttp(boe_routes(**{
            API + "BOE-A-2015-10565/texto/bloque/a30": changed_xml,
            API + "BOE-A-2015-10565/analisis": json.dumps(analysis).encode(),
        })))
        outcome = changed.verify(first.authority, record=True)
        self.assertEqual(outcome.state, "text_corrected")
        self.assertTrue(any("BOE-A-2099-1" in d for d in outcome.details))
        self.assertEqual(changed.store.get(first.authority.id).last_check.state, "text_corrected")

    def test_unreachable_source_is_reported_not_raised(self) -> None:
        entry = self.service(FakeHttp(boe_routes())).register(
            Locator("boe_block", "BOE-A-2015-10565", block="a30"), "2026-03-01", "fecha de prueba", "", "test").authority
        self.assertEqual(self.service(FakeHttp({})).check(entry).state, "unreachable")

    def test_register_requires_a_reason(self) -> None:
        with self.assertRaises(RegistryError):
            self.service(FakeHttp(boe_routes())).register(Locator("boe_block", "BOE-A-2015-10565", block="a30"), "2026-03-01", "", "", "t")

    def test_local_file_stays_inside_the_matter(self) -> None:
        (self.matter.documents_dir / "sts.txt").write_text("Sentencia de prueba con fundamento jurídico.", encoding="utf-8")
        service = self.service(FakeHttp({}))
        entry = service.register(Locator("file", path="documents/sts.txt", origin_url="https://www.poderjudicial.es/x",
                                         citation="STS de prueba"), "2026-01-01", "doctrina aplicable", "", "test").authority
        self.assertEqual(entry.verification, "user_supplied")
        self.assertEqual(entry.metadata_origin, "user_supplied")
        with self.assertRaises(SourceError):
            service.register(Locator("file", path="../../outside.txt", citation="x"), "2026-01-01", "fuera del asunto", "", "t")




# ==============================
# FUNCTIONS
# ==============================

def boe_routes(**overrides: bytes) -> dict:
    """
    Routes of the recorded BOE responses.

    Args:
        **overrides (bytes): Bodies that replace a route (keyed by URL substring).

    Returns:
        dict: Routes for ``FakeHttp``.
    """
    routes = {
        API + "BOE-A-2015-10565/metadatos": ok(fixture_bytes("boe_metadatos_l39.json")),
        API + "BOE-A-2015-10565/analisis": ok(fixture_bytes("boe_analisis_l39.json")),
        API + "BOE-A-2015-10565/texto/bloque/a30": ok(fixture_bytes("boe_bloque_l39_a30.xml"), "application/xml"),
        API + "BOE-A-2015-11430/metadatos": ok(fixture_bytes("boe_metadatos_et.json")),
        API + "BOE-A-2015-11430/analisis": ok(b'{"status":{"code":"200"},"data":[{}]}'),
        API + "BOE-A-2015-11430/texto/bloque/a34": ok(fixture_bytes("boe_bloque_et_a34.xml"), "application/xml"),
        API + "BOE-A-1992-26318/metadatos": ok(fixture_bytes("boe_metadatos_l30_1992.json")),
        API + "BOE-A-1992-26318/analisis": ok(b'{"status":{"code":"200"},"data":[{}]}'),
        "diario_boe/xml.php?id=BOE-A-2026-24607": ok(fixture_bytes("boe_diario_example.xml"), "application/xml"),
    }
    for key, body in overrides.items():
        routes[key] = ok(body, "application/xml" if body.lstrip().startswith(b"<") else "application/json")
    return routes




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
