"""Official web pages and PDFs on allowlisted hosts (regional and provincial bulletins, ...)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt

# Internal:
from ..errors import SourceError
from ..registry.model import SourceRef, VersionInfo
from .base import Locator, Retrieval
from .hosts import HostPolicy
from .htmltext import html_title, html_to_text
from .http import HttpClient, require_ok
from .pdf import pdf_to_text




# ==============================
# CONSTANTS
# ==============================

# Levels an agent may declare for a web page (the tool cannot know if the page holds the whole text).
WEB_VERIFICATION_LEVELS = ("full_text", "partial")




# ==============================
# CLASSES
# ==============================

class WebAdapter:
    """
    Source adapter for official pages and PDFs on allowlisted hosts.

    Args:
        http (HttpClient): The HTTP client.
        hosts (HostPolicy): The hosts that may be fetched.

    Attributes:
        kinds (tuple[str, ...]): ``web``.
    """

    kinds = ("web",)

    def __init__(self, http: HttpClient, hosts: HostPolicy) -> None:
        self.http = http
        self.hosts = hosts

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Fetch an official page or PDF.

        Args:
            locator (Locator): The URL in ``id``; optional ``citation`` and ``verification``.
            as_of (dt.date): Date it is relied on (pages have no version history).
            today (dt.date): The current date.

        Returns:
            Retrieval: The page's text and title.

        Raises:
            SourceError: Host not allowed (also after redirects), HTTP failure or unsupported content.
        """
        url = self.hosts.require(locator.id)
        response = require_ok(self.http.get(url, {"Accept-Language": "es"}), f"page {url}")
        self.hosts.require(response.url)  # Redirects must stay on official hosts too.
        ctype = response.content_type
        title = ""
        warnings: list[str] = []
        if ctype == "application/pdf" or response.body[:5] == b"%PDF-":
            text = pdf_to_text(response.body) or ""
            raw_ext = "pdf"
            if not text:
                warnings.append("no text extracted from the PDF (install pdftotext): quotes cannot be checked")
        elif "html" in ctype or response.body.lstrip()[:1] == b"<":
            html = response.text()
            title = html_title(html)
            text = html_to_text(html)
            raw_ext = "html"
        elif ctype.startswith("text/") or ctype.endswith("xml") or ctype.endswith("json"):
            text = response.text()
            raw_ext = "txt"
        else:
            raise SourceError(f"{url}: unsupported content type {ctype or 'unknown'}")
        level = locator.verification or "partial"
        if level not in WEB_VERIFICATION_LEVELS:
            raise SourceError(f"web verification must be one of {WEB_VERIFICATION_LEVELS}")
        if not text:
            level = "metadata_only"
        citation = (locator.citation or title or url).strip()
        return Retrieval(
            kind="web",
            source=SourceRef(system="web", id=url, url_fetched=response.url, url_html=response.url),
            citation=citation,
            version=VersionInfo(),
            metadata={
                "page_title": title,
                "content_type": ctype,
                "final_url": response.url,
                "citation_origin": "agent" if locator.citation else "page_title",
                "verification_declared_by": "agent",
            },
            metadata_origin="official_page",
            verification=level,
            text=text,
            raw=response.body,
            raw_ext=raw_ext,
            warnings=warnings + ["generic web page: no version history, so later changes are detected only as text changes"],
        )
