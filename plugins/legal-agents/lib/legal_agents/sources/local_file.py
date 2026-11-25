"""Files the client supplied (a CENDOJ judgment PDF, a DGT ruling, ...).

The metadata of these entries is ``user_supplied``: the tool hashes the file
and extracts its text, but cannot vouch for where it came from. Its origin URL
is recorded so a person can check it.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import mimetypes

# Internal:
from ..errors import SourceError
from ..registry.model import SourceRef, VersionInfo
from ..workspace import Matter
from .base import Locator, Retrieval
from .htmltext import html_to_text
from .normalize import sha256_hex
from .pdf import pdf_to_text




# ==============================
# CONSTANTS
# ==============================

TEXT_SUFFIXES = {".txt", ".md"}
HTML_SUFFIXES = {".html", ".htm", ".xhtml"}




# ==============================
# CLASSES
# ==============================

class LocalFileAdapter:
    """
    Source adapter for files inside the matter folder.

    Args:
        matter (Matter): The matter the files belong to.

    Attributes:
        kinds (tuple[str, ...]): ``file``.
    """

    kinds = ("file",)

    def __init__(self, matter: Matter) -> None:
        self.matter = matter

    def retrieve(self, locator: Locator, as_of: dt.date, today: dt.date) -> Retrieval:
        """
        Read a file the client supplied.

        Args:
            locator (Locator): ``path`` (inside the matter), ``citation`` and, ideally, ``origin_url``.
            as_of (dt.date): Date it is relied on.
            today (dt.date): The current date.

        Returns:
            Retrieval: The file's text and hash, as user-supplied metadata.

        Raises:
            SourceError: Missing path or citation, a path outside the matter, a missing file
                or an unsupported file type.
        """
        if not locator.path:
            raise SourceError("file entries need --path (relative to the matter folder)")
        if not locator.citation:
            raise SourceError("file entries need --citation (e.g. 'STS 1234/2024, Sala 1.ª, ECLI:ES:TS:2024:1234')")
        root = self.matter.path.resolve()
        path = (root / locator.path).resolve()
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError:
            raise SourceError("the file must be inside the matter folder") from None
        if not path.is_file():
            raise SourceError(f"file not found: {relative}")
        data = path.read_bytes()
        suffix = path.suffix.lower()
        warnings: list[str] = []
        if suffix == ".pdf" or data[:5] == b"%PDF-":
            text = pdf_to_text(data) or ""
            if not text:
                warnings.append("no text extracted (install pdftotext or provide a .txt export): quotes cannot be checked")
        elif suffix in HTML_SUFFIXES:
            text = html_to_text(data.decode("utf-8", errors="replace"))
        elif suffix in TEXT_SUFFIXES:
            text = data.decode("utf-8", errors="replace")
        else:
            raise SourceError(f"unsupported file type {suffix or '(none)'}: use PDF, HTML or text")
        if not locator.origin_url:
            warnings.append("no --origin-url: a person cannot check where the file came from")
        return Retrieval(
            kind="file",
            source=SourceRef(system="file", id=relative, url_fetched=locator.origin_url or ""),
            citation=locator.citation.strip(),
            version=VersionInfo(),
            metadata={
                "file_name": path.name,
                "size_bytes": len(data),
                "sha256_file": sha256_hex(data),
                "content_type": mimetypes.guess_type(path.name)[0] or "",
                "origin_url": locator.origin_url,
                "text_extracted": bool(text),
            },
            metadata_origin="user_supplied",
            verification="user_supplied",
            text=text,
            raw=None,  # The original stays in documents/; its hash is in the metadata.
            warnings=warnings,
        )
