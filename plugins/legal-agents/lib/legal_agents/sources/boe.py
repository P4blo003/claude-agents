"""Boletín Oficial del Estado: open-data API (no key needed).

Endpoints used (https://www.boe.es/datosabiertos/api/api.php):

* ``/legislacion-consolidada?query=…&limit=…``            search (JSON)
* ``/legislacion-consolidada/id/{id}/metadatos``           status, dates, ELI (JSON)
* ``/legislacion-consolidada/id/{id}/analisis``            later references: MODIFICA, DEROGA… (JSON)
* ``/legislacion-consolidada/id/{id}/texto/indice``        blocks (JSON)
* ``/legislacion-consolidada/id/{id}/texto/bloque/{b}``    every version of a block (XML only)
* ``/boe/sumario/{YYYYMMDD}``                              the day's BOE (JSON)
* ``https://www.boe.es/diario_boe/xml.php?id={id}``        a document as published in the daily BOE (XML)

The consolidated database also covers regional laws (``ambito`` 2), but some
of them are marked ``Desactualizado``: the adapter reports that as
``consolidation_outdated`` and caps the verification level at ``partial``.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Iterator, Optional

# Internal:
from ..errors import NotInForceError, SourceError
from ..registry.model import SourceRef, VersionInfo
from .base import Locator, Retrieval, VersionCandidate, iso, select_version, version_states
from .http import HttpClient, require_ok




# ==============================
# CONSTANTS
# ==============================

API = "https://www.boe.es/datosabiertos/api"
DIARIO_XML = "https://www.boe.es/diario_boe/xml.php?id={id}"
HTML_DOC = "https://www.boe.es/diario_boe/txt.php?id={id}"

BOE_ID = re.compile(r"^BOE-[A-Z]-\d{4}-\d{1,6}$")
BLOCK_ID = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
NUMERO_OFICIAL = re.compile(r"^\d{1,5}/\d{4}$")
WORD = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñÀÈÒÏÇàèòïç·]+")

# ``ambito@codigo`` values of the consolidated database.
AMBITO_CODES = {"estatal": "1", "autonomico": "2"}

# Official metadata fields kept in registry entries.
NORM_FIELDS = (
    "identificador", "titulo", "rango", "numero_oficial", "ambito", "departamento",
    "fecha_disposicion", "fecha_publicacion", "fecha_vigencia", "estatus_derogacion",
    "fecha_derogacion", "estatus_anulacion", "fecha_anulacion", "vigencia_agotada",
    "estado_consolidacion", "fecha_actualizacion", "url_eli", "url_html_consolidada",
)
DATE_FIELDS = {"fecha_disposicion", "fecha_publicacion", "fecha_vigencia", "fecha_derogacion", "fecha_anulacion"}

# ``estado_consolidacion`` of an up-to-date consolidated text.
CONSOLIDATION_DONE = "Finalizado"




# ==============================
# CLASSES
# ==============================

class BoeApi:
    """
    HTTP calls to the BOE and their response envelopes. No legal logic.

    Args:
        http (HttpClient): The HTTP client.
    """

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def _json(self, url: str, what: str) -> Any:
        """
        GET a JSON endpoint and unwrap its envelope.

        Args:
            url (str): Endpoint URL.
            what (str): What is requested, for error messages.

        Returns:
            Any: The ``data`` member of the response.

        Raises:
            SourceError: HTTP error, invalid JSON or a BOE status other than 200.
        """
        response = require_ok(self.http.get(url, {"Accept": "application/json"}), what)
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except ValueError:
            raise SourceError(f"{what}: the BOE returned invalid JSON") from None
        status = str((payload.get("status") or {}).get("code", ""))
        if status != "200":
            text = (payload.get("status") or {}).get("text", "")
            raise SourceError(f"{what}: BOE status {status} {text}".strip())
        return payload.get("data")

    def metadata(self, boe_id: str) -> dict[str, Any]:
        """
        Get the metadata of a consolidated norm.

        Args:
            boe_id (str): BOE identifier (``BOE-A-…``).

        Returns:
            dict[str, Any]: The raw metadata object.

        Raises:
            SourceError: Invalid id, request failure, or the norm is not in the consolidated database.
        """
        data = self._json(f"{API}/legislacion-consolidada/id/{validate_boe_id(boe_id)}/metadatos", f"metadata of {boe_id}")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        raise SourceError(f"metadata of {boe_id}: not in the consolidated legislation database")

    def analysis(self, boe_id: str) -> dict[str, Any]:
        """
        Get the analysis of a consolidated norm (subjects, earlier and later references).

        Args:
            boe_id (str): BOE identifier.

        Returns:
            dict[str, Any]: The raw analysis object (empty if the BOE gives none).

        Raises:
            SourceError: Invalid id or request failure.
        """
        data = self._json(f"{API}/legislacion-consolidada/id/{validate_boe_id(boe_id)}/analisis", f"analysis of {boe_id}")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        return {}

    def index(self, boe_id: str) -> list[dict[str, Any]]:
        """
        List the blocks (articles, provisions) of a consolidated norm.

        Args:
            boe_id (str): BOE identifier.

        Returns:
            list[dict[str, Any]]: One object per block (``id``, ``titulo``, ``fecha_actualizacion``, ``url``).

        Raises:
            SourceError: Invalid id or request failure.
        """
        data = self._json(f"{API}/legislacion-consolidada/id/{validate_boe_id(boe_id)}/texto/indice", f"index of {boe_id}")
        blocks: list[dict[str, Any]] = []
        for item in data if isinstance(data, list) else [data]:
            raw = (item or {}).get("bloque", [])
            blocks.extend(raw if isinstance(raw, list) else [raw])
        return [b for b in blocks if isinstance(b, dict)]

    def block_xml(self, boe_id: str, block: str) -> tuple[bytes, str]:
        """
        Get every version of a block (the endpoint only serves XML).

        Args:
            boe_id (str): BOE identifier.
            block (str): Block id, from ``index``.

        Returns:
            tuple[bytes, str]: The XML and the URL it came from.

        Raises:
            SourceError: Invalid ids or request failure.
        """
        if not BLOCK_ID.match(block or ""):
            raise SourceError(f"not a BOE block id: {block!r} (see `legal-sources index <id>`)")
        url = f"{API}/legislacion-consolidada/id/{validate_boe_id(boe_id)}/texto/bloque/{block}"
        response = require_ok(self.http.get(url, {"Accept": "application/xml"}), f"block {block} of {boe_id}")
        return response.body, url

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        """
        Search the consolidated database.

        Args:
            query (str): A ``query_string`` (see ``build_query``).
            limit (int): Maximum number of results.

        Returns:
            list[dict[str, Any]]: The raw metadata of each result.

        Raises:
            SourceError: Request failure.
        """
        params = urllib.parse.urlencode(
            {"query": json.dumps({"query": {"query_string": {"query": query}}}), "limit": str(limit)}
        )
        data = self._json(f"{API}/legislacion-consolidada?{params}", "search")
        return [d for d in (data or []) if isinstance(d, dict)]

    def sumario(self, day: dt.date) -> dict[str, Any]:
        """
        Get the summary of the BOE published on a day.

        Args:
            day (dt.date): Publication date.

        Returns:
            dict[str, Any]: The raw summary (empty if nothing was published).

        Raises:
            SourceError: Request failure.
        """
        data = self._json(f"{API}/boe/sumario/{day:%Y%m%d}", f"BOE summary of {day}")
        return data if isinstance(data, dict) else {}

    def diario_xml(self, boe_id: str) -> tuple[bytes, str]:
        """
        Get a document as published in the daily BOE.

        Args:
            boe_id (str): BOE identifier.

        Returns:
            tuple[bytes, str]: The XML and the URL it came from.

        Raises:
            SourceError: Invalid id or request failure.
        """
        url = DIARIO_XML.format(id=validate_boe_id(boe_id))
        response = require_ok(self.http.get(url, {"Accept": "application/xml"}), f"BOE document {boe_id}")
        return response.body, url


class BoeAdapter:
    """
    Source adapter for the BOE: consolidated blocks, whole norms and daily documents.

    Args:
        http (HttpClient): The HTTP client.

    Attributes:
        kinds (tuple[str, ...]): ``boe_block``, ``boe_norm`` and ``boe_diario``.
    """

    kinds = ("boe_block", "boe_norm", "boe_diario")

    def __init__(self, http: HttpClient) -> None:
        self.api = BoeApi(http)

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Fetch a BOE unit in the version in force on a date.

        Args:
            locator (Locator): What to retrieve.
            as_of (dt.date): Date that decides the version.
            today (dt.date): The current date.

        Returns:
            Retrieval: The unit and everything detected about it.

        Raises:
            NotInForceError: Nothing was in force on ``as_of``.
            SourceError: The BOE failed or the locator is invalid.
        """
        if locator.kind == "boe_block":
            return self._block(locator, as_of, today)
        if locator.kind == "boe_norm":
            return self._norm(locator, as_of)
        if locator.kind == "boe_diario":
            return self._diario(locator, as_of)
        raise SourceError(f"BoeAdapter cannot retrieve kind {locator.kind!r}")

    def _norm_context(self, boe_id: str, as_of: dt.date) -> tuple[dict[str, Any], list[str], list[str]]:
        """
        Metadata, later references and states of the norm a unit belongs to.

        Args:
            boe_id (str): BOE identifier.
            as_of (dt.date): Date that decides the version.

        Returns:
            tuple[dict[str, Any], list[str], list[str]]: Flattened metadata, states and warnings.

        Raises:
            NotInForceError: The norm was derogated on or before ``as_of``.
        """
        meta = flatten_metadata(self.api.metadata(boe_id))
        meta["posterior_refs"] = posterior_refs(self.api.analysis(boe_id))
        states, warnings = norm_states(meta, as_of)
        return meta, states, warnings

    def _block(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Retrieve one block (article, provision) in the version in force on ``as_of``.

        Args:
            locator (Locator): The norm id and the block id.
            as_of (dt.date): Date that decides the version.
            today (dt.date): The current date.

        Returns:
            Retrieval: The block's text, version and states.

        Raises:
            NotInForceError: No version of the block was in force on ``as_of``.
            SourceError: Missing block id or BOE failure.
        """
        if not locator.block:
            raise SourceError("boe_block needs --block (see `legal-sources index <id>`)")
        meta, states, warnings = self._norm_context(locator.id, as_of)
        xml, url = self.api.block_xml(locator.id, locator.block)
        attrs, candidates = parse_block(xml)
        selected, later = select_version(candidates, as_of, today)
        if selected is None:
            first = min((c.fecha_vigencia or c.fecha_publicacion or "?") for c in candidates)
            raise NotInForceError(
                f"{locator.id} {locator.block} had no version in force on {as_of} (first version: {first})"
            )
        paragraphs, notes = selected.payload
        text = "\n".join(paragraphs)
        if not text:
            raise SourceError(f"{locator.id} {locator.block}: the selected version has no text")
        if re.search(r"\(\s*derogad[oa]\s*\)|^\s*\(?sin contenido\)?\s*$", text, re.IGNORECASE):
            warnings.append("the version in force on as_of says the provision is derogated or empty")
        states += version_states(later)
        meta.update({"block_titulo": attrs.get("titulo", ""), "block_tipo": attrs.get("tipo", ""), "notas": notes})
        consolidation_ok = "consolidation_outdated" not in states
        return Retrieval(
            kind="boe_block",
            source=SourceRef(
                system="boe", id=locator.id, block=locator.block, url_fetched=url,
                url_eli=meta.get("url_eli"), url_html=meta.get("url_html_consolidada"),
            ),
            citation=re.sub(r"\s+", " ", " — ".join(p for p in (meta.get("titulo", locator.id), attrs.get("titulo", "")) if p)),
            version=VersionInfo(
                id_norma=selected.id_norma, fecha_publicacion=selected.fecha_publicacion,
                fecha_vigencia=selected.fecha_vigencia, later_versions=later,
            ),
            metadata=meta,
            metadata_origin="official_api",
            verification="full_text" if consolidation_ok else "partial",
            text=text,
            raw=xml,
            raw_ext="xml",
            states=states,
            warnings=warnings,
        )

    def _norm(self, locator: Locator, as_of: dt.date) -> Retrieval:
        """
        Retrieve a whole norm as a metadata-only entry.

        Args:
            locator (Locator): The norm id.
            as_of (dt.date): Date that decides whether it was in force.

        Returns:
            Retrieval: The norm's metadata (its text is a summary of the metadata).

        Raises:
            NotInForceError: The norm was not in force on ``as_of``.
        """
        meta, states, warnings = self._norm_context(locator.id, as_of)
        starts = meta.get("fecha_vigencia") or meta.get("fecha_publicacion")
        if starts and dt.date.fromisoformat(starts) > as_of:
            raise NotInForceError(f"{locator.id} entered into force on {starts}, after {as_of}")
        summary = "\n".join(f"{k}: {meta[k]}" for k in NORM_FIELDS if meta.get(k) not in (None, ""))
        return Retrieval(
            kind="boe_norm",
            source=SourceRef(
                system="boe", id=locator.id, url_fetched=f"{API}/legislacion-consolidada/id/{locator.id}/metadatos",
                url_eli=meta.get("url_eli"), url_html=meta.get("url_html_consolidada"),
            ),
            citation=meta.get("titulo", locator.id),
            version=VersionInfo(id_norma=locator.id, fecha_publicacion=meta.get("fecha_publicacion"),
                                fecha_vigencia=meta.get("fecha_vigencia")),
            metadata=meta,
            metadata_origin="official_api",
            verification="metadata_only",
            text=summary,
            states=states,
            warnings=warnings + ["norm-level entry: register the specific blocks to quote their text"],
        )

    def _diario(self, locator: Locator, as_of: dt.date) -> Retrieval:
        """
        Retrieve a document as published in the daily BOE (resolutions, holiday calendars...).

        Args:
            locator (Locator): The document id.
            as_of (dt.date): Date it is relied on.

        Returns:
            Retrieval: The document's text and metadata.

        Raises:
            NotInForceError: The document was published after ``as_of``.
            SourceError: The document has no text or the BOE failed.
        """
        xml, url = self.api.diario_xml(locator.id)
        meta, text = parse_diario(xml)
        if not text:
            raise SourceError(f"{locator.id}: the document has no text")
        published = meta.get("fecha_publicacion")
        if published and dt.date.fromisoformat(published) > as_of:
            raise NotInForceError(f"{locator.id} was published on {published}, after {as_of}")
        return Retrieval(
            kind="boe_diario",
            source=SourceRef(system="boe", id=locator.id, url_fetched=url, url_html=HTML_DOC.format(id=locator.id)),
            citation=meta.get("titulo", locator.id),
            version=VersionInfo(id_norma=locator.id, fecha_publicacion=published,
                                fecha_vigencia=meta.get("fecha_vigencia") or published),
            metadata=meta,
            metadata_origin="official_api",
            verification="full_text",
            text=text,
            raw=xml,
            raw_ext="xml",
            warnings=["daily-BOE text as published: later amendments are not consolidated here"],
        )

    # -- read-only helpers used by the CLI ---------------------------------------
    def search(self, text: Optional[str], numero: Optional[str], ambito: Optional[str], limit: int) -> list[dict[str, Any]]:
        """
        Search consolidated legislation.

        Args:
            text (Optional[str]): Words of the title.
            numero (Optional[str]): Official number, e.g. ``39/2015``.
            ambito (Optional[str]): ``estatal`` or ``autonomico``.
            limit (int): Maximum number of results.

        Returns:
            list[dict[str, Any]]: Flattened metadata of each result.

        Raises:
            SourceError: Invalid search or BOE failure.
        """
        rows = self.api.search(build_query(text, numero, ambito), limit)
        return [flatten_metadata(r) for r in rows]

    def block_versions(self, boe_id: str, block: str, as_of: dt.date, today: dt.date) -> dict[str, Any]:
        """
        Describe every version of a block and the one in force on a date.

        Args:
            boe_id (str): BOE identifier.
            block (str): Block id.
            as_of (dt.date): Date that decides the version.
            today (dt.date): The current date.

        Returns:
            dict[str, Any]: The versions (with ``selected``), the later versions and the selected text.

        Raises:
            SourceError: Invalid ids or BOE failure.
        """
        xml, url = self.api.block_xml(boe_id, block)
        attrs, candidates = parse_block(xml)
        selected, later = select_version(candidates, as_of, today)
        return {
            "id": boe_id, "block": block, "titulo": attrs.get("titulo", ""), "url": url,
            "as_of": as_of.isoformat(),
            "versions": [
                {"id_norma": c.id_norma, "fecha_publicacion": c.fecha_publicacion, "fecha_vigencia": c.fecha_vigencia,
                 "selected": c is selected}
                for c in candidates
            ],
            "later_versions": later,
            "text": "\n".join(selected.payload[0]) if selected else None,
        }




# ==============================
# FUNCTIONS
# ==============================

def validate_boe_id(value: str) -> str:
    """
    Accept only a well-formed BOE identifier.

    Args:
        value (str): The identifier.

    Returns:
        str: The same identifier.

    Raises:
        SourceError: It is not a BOE identifier (e.g. ``BOE-A-2015-10565``).
    """
    if not BOE_ID.match(value or ""):
        raise SourceError(f"not a BOE identifier: {value!r} (expected e.g. BOE-A-2015-10565)")
    return value


def flatten_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    """
    Keep the official metadata fields in a flat form.

    ``{codigo, texto}`` objects become their ``texto`` and dates become ISO.

    Args:
        meta (dict[str, Any]): Raw metadata from the BOE.

    Returns:
        dict[str, Any]: The fields of ``NORM_FIELDS`` present in ``meta``.
    """
    out: dict[str, Any] = {}
    for key in NORM_FIELDS:
        if key not in meta:
            continue
        value = meta[key]
        if isinstance(value, dict) and "texto" in value:
            value = value["texto"]
        if key in DATE_FIELDS:
            value = iso(str(value))
        out[key] = value
    return out


def posterior_refs(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Extract the later norms that affect a norm (``referencias.posteriores``).

    Args:
        analysis (dict[str, Any]): Raw analysis from the BOE.

    Returns:
        list[dict[str, Any]]: One object per reference (``id_norma``, ``relacion``, ``texto``).
    """
    refs = (analysis.get("referencias") or {}).get("posteriores") or []
    found: list[dict[str, Any]] = []
    for group in refs if isinstance(refs, list) else [refs]:
        items = group.get("posterior", []) if isinstance(group, dict) else []
        for item in items if isinstance(items, list) else [items]:
            if not isinstance(item, dict):
                continue
            relacion = item.get("relacion")
            found.append(
                {
                    "id_norma": item.get("id_norma", ""),
                    "relacion": relacion.get("texto", "") if isinstance(relacion, dict) else str(relacion or ""),
                    "texto": item.get("texto", ""),
                }
            )
    return found


def element_text(element: ET.Element) -> str:
    """
    Extract the text of a BOE XML element.

    Tables keep one line per row and ``|`` between cells, so that a quote of a
    row still shows which column (e.g. which community) a mark belongs to.

    Args:
        element (ET.Element): A child of a ``<version>`` or ``<texto>`` element.

    Returns:
        str: The text, with single spaces.
    """
    if element.tag == "table":
        rows = []
        for row in element.iter("tr"):
            cells = [re.sub(r"\s+", " ", "".join(cell.itertext())).strip() for cell in row if cell.tag in ("td", "th")]
            if any(cells):
                rows.append(" | ".join(cells))
        return "\n".join(rows)
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip()


def _check_xml_status(root: ET.Element, what: str) -> None:
    """
    Fail on an XML response whose envelope reports an error.

    Args:
        root (ET.Element): Root of the response.
        what (str): What was requested, for the error message.

    Raises:
        SourceError: The envelope's status code is not 200.
    """
    code = root.findtext("status/code")
    if code is not None and code.strip() != "200":
        raise SourceError(f"{what}: BOE status {code.strip()} {root.findtext('status/text') or ''}".strip())


def parse_block(xml: bytes) -> tuple[dict[str, str], list[VersionCandidate]]:
    """
    Parse every version of a block.

    Args:
        xml (bytes): Response of the block endpoint.

    Returns:
        tuple[dict[str, str], list[VersionCandidate]]: The block's attributes (``id``, ``tipo``,
        ``titulo``) and one candidate per ``<version>``, whose payload is (paragraphs, editorial notes).

    Raises:
        SourceError: Invalid XML, an error status, or a block without versions.
    """
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError(f"invalid block XML: {exc}") from None
    _check_xml_status(root, "block")
    block = root.find("data/bloque")
    if block is None:
        raise SourceError("block XML without <bloque>")
    versions: list[VersionCandidate] = []
    for version in block.findall("version"):
        paragraphs: list[str] = []
        notes: list[str] = []
        for child in version:
            text = element_text(child)
            if not text:
                continue
            # Footnotes ("Se modifica por…") are editorial, not part of the law's text.
            (notes if child.get("class") == "nota_pie" else paragraphs).append(text)
        versions.append(
            VersionCandidate(
                id_norma=version.get("id_norma"),
                fecha_publicacion=iso(version.get("fecha_publicacion")),
                fecha_vigencia=iso(version.get("fecha_vigencia")),
                payload=(paragraphs, notes),
            )
        )
    if not versions:
        raise SourceError("block without versions")
    return dict(block.attrib), versions


def parse_diario(xml: bytes) -> tuple[dict[str, Any], str]:
    """
    Parse a daily-BOE document.

    Args:
        xml (bytes): Response of ``diario_boe/xml.php``.

    Returns:
        tuple[dict[str, Any], str]: The metadata (dates in ISO) and the text.

    Raises:
        SourceError: Invalid XML or no metadata.
    """
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError(f"invalid BOE document XML: {exc}") from None
    meta_el = root.find("metadatos")
    if meta_el is None:
        raise SourceError("BOE document without <metadatos>")
    meta: dict[str, Any] = {}
    for child in meta_el:
        value = (child.text or "").strip()
        meta[child.tag] = iso(value) if child.tag.startswith("fecha_") else value
    texto = root.find("texto")
    paragraphs = []
    for child in (texto if texto is not None else []):
        text = element_text(child)
        if text:
            paragraphs.append(text)
    return meta, "\n".join(paragraphs)


def iter_sumario_items(node: Any) -> Iterator[dict[str, Any]]:
    """
    Walk a BOE summary and yield every published item, wherever it sits in the tree.

    Args:
        node (Any): The summary, or any part of it.

    Yields:
        dict[str, Any]: Each item with a ``BOE-`` identifier and a title.
    """
    if isinstance(node, dict):
        if "identificador" in node and "titulo" in node and str(node.get("identificador", "")).startswith("BOE-"):
            yield node
        for value in node.values():
            yield from iter_sumario_items(value)
    elif isinstance(node, list):
        for value in node:
            yield from iter_sumario_items(value)


def build_query(text: Optional[str] = None, numero: Optional[str] = None, ambito: Optional[str] = None) -> str:
    """
    Build a BOE ``query_string`` from validated parts (titles are searched word by word).

    Args:
        text (Optional[str]): Words of the title.
        numero (Optional[str]): Official number, e.g. ``39/2015``.
        ambito (Optional[str]): ``estatal`` or ``autonomico``.

    Returns:
        str: The query, e.g. ``titulo:(arrendamientos y urbanos) and ambito@codigo:2``.

    Raises:
        SourceError: Invalid parts, or neither a text nor a number.
    """
    parts = []
    if numero:
        if not NUMERO_OFICIAL.match(numero):
            raise SourceError(f"invalid official number {numero!r} (expected e.g. 39/2015)")
        parts.append(f"numero_oficial:{numero}")
    if text:
        words = WORD.findall(text)
        if not words:
            raise SourceError("the search text has no words")
        parts.append("titulo:(" + " y ".join(words) + ")")
    if ambito:
        if ambito not in AMBITO_CODES:
            raise SourceError(f"ambito must be one of {sorted(AMBITO_CODES)}")
        parts.append(f"ambito@codigo:{AMBITO_CODES[ambito]}")
    if not parts:
        raise SourceError("give a text, an official number or both")
    return " and ".join(parts)


def norm_states(meta: dict[str, Any], as_of: dt.date) -> tuple[list[str], list[str]]:
    """
    Derive states and warnings from a norm's flattened metadata.

    Args:
        meta (dict[str, Any]): Flattened metadata.
        as_of (dt.date): Date that decides the version.

    Returns:
        tuple[list[str], list[str]]: States (``derogated``, ``annulled``, ``consolidation_outdated``) and warnings.

    Raises:
        NotInForceError: The whole norm was derogated on or before ``as_of``.
    """
    states: list[str] = []
    warnings: list[str] = []
    if meta.get("estatus_derogacion") == "S":
        derogated_on = meta.get("fecha_derogacion")
        if derogated_on and dt.date.fromisoformat(derogated_on) <= as_of:
            raise NotInForceError(
                f"{meta.get('identificador')} was derogated on {derogated_on}, on or before {as_of}. "
                "Register the provision that applied on that date instead."
            )
        states.append("derogated")
        warnings.append(
            f"derogated on {derogated_on}, after {as_of}: check transitional provisions"
            if derogated_on else "derogated (the BOE gives no date): check before relying on it"
        )
    if meta.get("estatus_anulacion") == "S":
        states.append("annulled")
        warnings.append("annulled according to the BOE")
    if meta.get("vigencia_agotada") == "S":
        warnings.append("vigencia agotada (spent) according to the BOE")
    consolidation = meta.get("estado_consolidacion")
    if consolidation and consolidation != CONSOLIDATION_DONE:
        states.append("consolidation_outdated")
        warnings.append(
            f"BOE consolidation status is '{consolidation}': the consolidated text may miss amendments. "
            "Check the amending norms (`legal-sources changes <id>`) and the official bulletin."
        )
    return states, warnings
