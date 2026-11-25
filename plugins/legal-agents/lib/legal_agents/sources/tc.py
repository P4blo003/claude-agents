"""Tribunal Constitucional: the HJ case-law system.

``https://hj.tribunalconstitucional.es/HJ/es/Resolucion/Show/{n}`` serves the
full text of a resolution (``#complete_resolucion``) with its ECLI.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import re
from typing import Optional

# Internal:
from ..errors import SourceError
from ..registry.model import SourceRef, VersionInfo
from .base import Locator, Retrieval
from .htmltext import html_title, html_to_text
from .http import HttpClient, require_ok




# ==============================
# CONSTANTS
# ==============================

SHOW = "https://hj.tribunalconstitucional.es/HJ/es/Resolucion/Show/{n}"
ECLI = re.compile(r"ECLI:ES:TC:\d{4}:\d+[A-Z]?")
SPANISH_DATE = re.compile(
    r"\b(\d{1,2}) de (enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre) de (\d{4})\b",
    re.IGNORECASE,
)
MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

# Pages with less text than this are recorded as partial, not full text.
FULL_TEXT_MIN_CHARS = 1000




# ==============================
# CLASSES
# ==============================

class TcAdapter:
    """
    Source adapter for Tribunal Constitucional resolutions.

    Args:
        http (HttpClient): The HTTP client.

    Attributes:
        kinds (tuple[str, ...]): ``tc``.
    """

    kinds = ("tc",)

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Fetch a resolution by its HJ number.

        Args:
            locator (Locator): The HJ number (digits) in ``id``.
            as_of (dt.date): Date it is relied on (rulings have no versions).
            today (dt.date): The current date.

        Returns:
            Retrieval: The resolution's text, title, ECLI and date.

        Raises:
            SourceError: Invalid number, HTTP failure or no text.
        """
        if not (locator.id or "").isdigit():
            raise SourceError(f"TC resolutions are identified by their HJ number (digits), got {locator.id!r}")
        url = SHOW.format(n=locator.id)
        response = require_ok(self.http.get(url, {"Accept-Language": "es"}), f"TC resolution {locator.id}")
        html = response.text()
        title = html_title(html)
        label = title.split("Resolución:", 1)[-1].strip() if "Resolución:" in title else title
        text = html_to_text(html, root_id="complete_resolucion") or html_to_text(html)
        if not text:
            raise SourceError(f"TC resolution {locator.id}: no text found")
        ecli = ECLI.search(text) or ECLI.search(html)
        date = first_spanish_date(text)
        warnings = []
        if not ecli:
            warnings.append("no ECLI found on the page")
        verification = "full_text" if len(text) >= FULL_TEXT_MIN_CHARS else "partial"
        return Retrieval(
            kind="tc",
            source=SourceRef(system="tc", id=locator.id, url_fetched=url, url_html=url),
            citation=f"TC, {label}" + (f" ({ecli.group(0)})" if ecli else ""),
            version=VersionInfo(id_norma=ecli.group(0) if ecli else None, fecha_publicacion=date, fecha_vigencia=date),
            metadata={"titulo": label, "ecli": ecli.group(0) if ecli else None, "fecha": date},
            metadata_origin="official_page",
            verification=verification,
            text=text,
            raw=response.body,
            raw_ext="html",
            warnings=warnings,
        )




# ==============================
# FUNCTIONS
# ==============================

def first_spanish_date(text: str) -> Optional[str]:
    """
    Find the first full date written in Spanish (``4 de diciembre de 2023``).

    Args:
        text (str): The text to search.

    Returns:
        Optional[str]: The date in ISO, or None if there is no valid one.
    """
    match = SPANISH_DATE.search(text)
    if not match:
        return None
    day, month, year = int(match.group(1)), MONTHS[match.group(2).lower()], int(match.group(3))
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None
