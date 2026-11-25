"""EU law through CELLAR, the Publications Office repository behind EUR-Lex.

EUR-Lex HTML pages refuse scripted clients (HTTP 202 with an empty body), but
CELLAR serves the same texts:

* ``GET https://publications.europa.eu/resource/celex/{CELEX}`` with
  ``Accept: application/xhtml+xml`` and ``Accept-Language: es``. This works
  for acts (``32016R0679``) and their consolidated versions (``02016R0679-20160504``).
* SPARQL ``https://publications.europa.eu/webapi/rdf/sparql`` for the list of
  consolidated versions and the in-force status (``resource_legal_in-force``,
  ``resource_legal_date_end-of-validity``, ``resource_legal_date_entry-into-force``).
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
from typing import Any, Optional

# Internal:
from ..errors import NotInForceError, SourceError
from ..registry.model import SourceRef, VersionInfo
from .base import Locator, Retrieval, VersionCandidate, select_version, version_states
from .htmltext import html_title, html_to_text
from .http import HttpClient, require_ok




# ==============================
# CONSTANTS
# ==============================

RESOURCE = "https://publications.europa.eu/resource/celex/{celex}"
SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"
EURLEX_HTML = "https://eur-lex.europa.eu/legal-content/{lang}/TXT/?uri=CELEX:{celex}"

# Sector digit + body (year, document type, number) + optional consolidation date.
CELEX = re.compile(r"^(?P<sector>[0-9])(?P<body>\d{4}[A-Z]{1,2}\d{4})(?:-(?P<date>\d{8}))?$")
CDM = "http://publications.europa.eu/ontology/cdm#"
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"

# End of validity CELLAR uses for acts still in force.
OPEN_END = "9999-12-31"




# ==============================
# CLASSES
# ==============================

class CellarApi:
    """
    HTTP and SPARQL calls to CELLAR. No legal logic.

    Args:
        http (HttpClient): The HTTP client.
    """

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def sparql(self, query: str, what: str) -> list[dict[str, Any]]:
        """
        Run a SPARQL query.

        Args:
            query (str): The query.
            what (str): What is requested, for error messages.

        Returns:
            list[dict[str, Any]]: The result bindings.

        Raises:
            SourceError: HTTP error or an unexpected response.
        """
        url = f"{SPARQL}?{urllib.parse.urlencode({'query': query})}"
        response = require_ok(self.http.get(url, {"Accept": "application/sparql-results+json"}), what)
        try:
            payload = json.loads(response.body.decode("utf-8"))
            return list(payload["results"]["bindings"])
        except (ValueError, KeyError, TypeError):
            raise SourceError(f"{what}: unexpected SPARQL response") from None

    def consolidated_versions(self, base: str) -> list[tuple[str, str]]:
        """
        List the consolidated versions of an act.

        Args:
            base (str): CELEX of the act (sector 3).

        Returns:
            list[tuple[str, str]]: (consolidated CELEX, ISO date) pairs, oldest first.

        Raises:
            SourceError: The query failed.
        """
        query = (
            f"PREFIX cdm: <{CDM}> SELECT DISTINCT ?celex WHERE {{ "
            f'?act cdm:resource_legal_id_celex "{base}"^^<{XSD_STRING}> . '
            "?cons cdm:act_consolidated_consolidates_resource_legal ?act . "
            "?cons cdm:resource_legal_id_celex ?celex . }"
        )
        # The relation also links consolidations of other acts (e.g. a repealed directive): keep only ours.
        prefix = "0" + base[1:] + "-"
        versions = []
        for row in self.sparql(query, f"consolidated versions of {base}"):
            value = row.get("celex", {}).get("value", "")
            if value.startswith(prefix):
                _, date = split_celex(value)
                if date:
                    versions.append((value, date))
        return sorted(set(versions), key=lambda v: v[1])

    def status(self, base: str) -> dict[str, list[str]]:
        """
        Get the in-force status properties of an act.

        CELLAR may give several values for one property (e.g. the dates of entry
        into force and of application).

        Args:
            base (str): CELEX of the act.

        Returns:
            dict[str, list[str]]: Every value of each property, sorted.

        Raises:
            SourceError: The query failed or CELLAR has no record of the act.
        """
        props = ("resource_legal_in-force", "resource_legal_date_end-of-validity",
                 "resource_legal_date_entry-into-force", "work_date_document")
        values = " ".join(f"<{CDM}{p}>" for p in props)
        query = (
            f"SELECT ?p ?o WHERE {{ ?act <{CDM}resource_legal_id_celex> \"{base}\"^^<{XSD_STRING}> . "
            f"?act ?p ?o . VALUES ?p {{ {values} }} }}"
        )
        out: dict[str, list[str]] = {}
        for row in self.sparql(query, f"status of {base}"):
            key = row.get("p", {}).get("value", "").rsplit("#", 1)[-1]
            value = row.get("o", {}).get("value", "")
            if value and value not in out.setdefault(key, []):
                out[key].append(value)
        if not out:
            raise SourceError(f"{base}: CELLAR has no record of this act")
        return {k: sorted(v) for k, v in out.items()}

    def text(self, celex: str, language: str) -> tuple[bytes, str]:
        """
        Get the XHTML text of a document.

        Args:
            celex (str): CELEX of the document.
            language (str): Language code, e.g. ``es``.

        Returns:
            tuple[bytes, str]: The XHTML and the URL it came from.

        Raises:
            SourceError: HTTP error or empty response.
        """
        url = RESOURCE.format(celex=celex)
        headers = {"Accept": "application/xhtml+xml", "Accept-Language": language}
        response = require_ok(self.http.get(url, headers), f"text of {celex}")
        return response.body, url


class CellarAdapter:
    """
    Source adapter for EU law: acts in the consolidated version in force on a date, and other documents.

    Args:
        http (HttpClient): The HTTP client.
        language (str): Language of the texts.

    Attributes:
        kinds (tuple[str, ...]): ``eu_celex``.
    """

    kinds = ("eu_celex",)

    def __init__(self, http: HttpClient, language: str = "es") -> None:
        self.api = CellarApi(http)
        self.language = language

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Fetch an EU act in the consolidated version in force on a date.

        Args:
            locator (Locator): The CELEX number (of the act or of one of its consolidations).
            as_of (dt.date): Date that decides the version.
            today (dt.date): The current date.

        Returns:
            Retrieval: The text, version, status and later versions.

        Raises:
            NotInForceError: The act was not in force on ``as_of``.
            SourceError: Invalid CELEX or CELLAR failure.
        """
        base, requested_date = split_celex(locator.id)
        if not base.startswith("3"):
            return self._document(base, as_of)
        warnings: list[str] = []
        if requested_date:
            warnings.append(f"{locator.id} is a consolidated version: the version in force on {as_of} was selected instead")
        status = self.api.status(base)
        entry_dates = [v[:10] for v in status.get("resource_legal_date_entry-into-force", [])]
        end_dates = [v[:10] for v in status.get("resource_legal_date_end-of-validity", [])]
        entry_into_force = min(entry_dates) if entry_dates else None
        end_of_validity = max(end_dates) if end_dates else None
        if len(entry_dates) > 1:
            warnings.append(
                f"CELLAR gives several entry-into-force dates ({', '.join(entry_dates)}): provisions may apply from "
                "different dates (e.g. entry into force and application). Check the act's final provisions."
            )
        if entry_into_force and dt.date.fromisoformat(entry_into_force) > as_of:
            raise NotInForceError(f"{base} entered into force on {entry_into_force}, after {as_of}")
        states: list[str] = []
        in_force_values = status.get("resource_legal_in-force", [])
        meta: dict[str, Any] = {
            "celex": base,
            "in_force": in_force_values[0] if len(in_force_values) == 1 else in_force_values,
            "entry_into_force": entry_into_force,
            "entry_into_force_dates": entry_dates,
            "end_of_validity": end_of_validity,
            "date_document": (status.get("work_date_document") or [""])[0][:10] or None,
            "language": self.language,
        }
        if end_of_validity and end_of_validity != OPEN_END:
            end = dt.date.fromisoformat(end_of_validity)
            derogated_on = (end + dt.timedelta(days=1)).isoformat()
            meta["fecha_derogacion"] = derogated_on
            if end < as_of:
                raise NotInForceError(f"{base} ceased to be valid on {end_of_validity}, before {as_of}")
            if end < today:
                states.append("derogated")
                warnings.append(f"no longer in force since {derogated_on}: check transitional provisions")
        elif str(meta["in_force"]).lower() in ("0", "false"):
            states.append("derogated")
            warnings.append("CELLAR marks this act as not in force, without an end date")

        consolidated = self.api.consolidated_versions(base)
        meta["consolidated_versions"] = [c for c, _ in consolidated]
        candidates = [VersionCandidate(id_norma=c, fecha_publicacion=d, fecha_vigencia=d) for c, d in consolidated]
        selected, later = select_version(candidates, as_of, today)
        retrieved = selected.id_norma if selected else base
        if selected is None and consolidated:
            warnings.append("no consolidated version on or before as_of: the original text (OJ) was used")
        states += version_states(later)

        body, url = self.api.text(retrieved or base, self.language)
        xhtml = body.decode("utf-8", errors="replace")
        text = html_to_text(xhtml)
        if not text:
            raise SourceError(f"{retrieved}: CELLAR returned no text")
        meta["celex_retrieved"] = retrieved
        meta["titulo"] = _doc_title(xhtml)
        return Retrieval(
            kind="eu_celex",
            source=SourceRef(
                system="cellar", id=base, url_fetched=url,
                url_html=EURLEX_HTML.format(lang=self.language.upper(), celex=retrieved),
            ),
            citation=meta["titulo"] or base,
            version=VersionInfo(
                id_norma=retrieved,
                fecha_publicacion=selected.fecha_publicacion if selected else meta["date_document"],
                fecha_vigencia=selected.fecha_vigencia if selected else entry_into_force,
                later_versions=later,
            ),
            metadata=meta,
            metadata_origin="official_api",
            verification="full_text",
            text=text,
            raw=body,
            raw_ext="xhtml",
            states=states,
            warnings=warnings,
        )

    def _document(self, celex: str, as_of: dt.date) -> Retrieval:
        """
        Fetch a non-legislative document (sector 6: CJEU case law, ...), which has no versions or in-force status.

        Args:
            celex (str): CELEX of the document.
            as_of (dt.date): Date it is relied on (not used to select a version).

        Returns:
            Retrieval: The document's text and title.

        Raises:
            SourceError: CELLAR failure or no text.
        """
        body, url = self.api.text(celex, self.language)
        xhtml = body.decode("utf-8", errors="replace")
        text = html_to_text(xhtml)
        if not text:
            raise SourceError(f"{celex}: CELLAR returned no text")
        title = _doc_title(xhtml) or celex
        return Retrieval(
            kind="eu_celex",
            source=SourceRef(system="cellar", id=celex, url_fetched=url,
                             url_html=EURLEX_HTML.format(lang=self.language.upper(), celex=celex)),
            citation=title,
            version=VersionInfo(id_norma=celex),
            metadata={"celex": celex, "celex_retrieved": celex, "titulo": title, "language": self.language},
            metadata_origin="official_api",
            verification="full_text",
            text=text,
            raw=body,
            raw_ext="xhtml",
            warnings=["EU document without version history (e.g. case law): changes are detected only as text changes"],
        )




# ==============================
# FUNCTIONS
# ==============================

def split_celex(celex: str) -> tuple[str, Optional[str]]:
    """
    Split a CELEX number into its base act and its consolidation date.

    Args:
        celex (str): A CELEX, e.g. ``32016R0679`` or ``02016R0679-20160504``.

    Returns:
        tuple[str, Optional[str]]: The base act's CELEX and the ISO consolidation date
        (None for an act), e.g. (``32016R0679``, ``2016-05-04``).

    Raises:
        SourceError: The value is not a CELEX number.
    """
    match = CELEX.match((celex or "").strip().upper())
    if not match:
        raise SourceError(f"not a CELEX number: {celex!r} (expected e.g. 32016R0679)")
    date = match.group("date")
    if match.group("sector") == "0":
        iso_date = f"{date[:4]}-{date[4:6]}-{date[6:]}" if date else None
        return "3" + match.group("body"), iso_date
    return match.group("sector") + match.group("body"), None


def _doc_title(xhtml: str) -> str:
    """
    Extract the title of an EU document.

    Args:
        xhtml (str): The document.

    Returns:
        str: The first lines of the official title, or the ``<title>`` as a fallback.
    """
    for pattern in (r'class="(?:oj-)?doc-ti"[^>]*>(.*?)</p>', r'class="title-doc-first"[^>]*>(.*?)</p>'):
        parts = re.findall(pattern, xhtml, flags=re.S)
        if parts:
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", " ".join(parts[:2]))).strip()
    return html_title(xhtml)
