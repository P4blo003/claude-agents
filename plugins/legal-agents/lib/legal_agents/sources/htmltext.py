"""Plain-text extraction from HTML (standard library ``html.parser``)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
from html.parser import HTMLParser
from typing import Optional




# ==============================
# CONSTANTS
# ==============================

# Elements that start a new line in the extracted text.
_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "header", "footer", "blockquote", "pre", "dd", "dt", "td", "th",
}
# Elements whose content is never text.
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head"}
# Elements without an end tag.
_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}




# ==============================
# CLASSES
# ==============================

class _Extractor(HTMLParser):
    """
    Collect the visible text of a document, or of one element's subtree.

    Args:
        root_id (Optional[str]): Only collect text inside the element with this ``id``.
    """

    def __init__(self, root_id: Optional[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.root_id = root_id
        self.inside_root = root_id is None
        self.root_depth = 0
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        """
        Track the root element, skipped elements and line breaks.

        Args:
            tag (str): The tag name.
            attrs (list): The tag's attributes as (name, value) pairs.
        """
        tag = tag.lower()
        if tag == "title":
            self.in_title = True
        if tag in _VOID_TAGS:
            if tag == "br" and self.inside_root and not self.skip_depth:
                self.parts.append("\n")
            return
        if self.root_id is not None:
            if not self.inside_root and dict(attrs).get("id") == self.root_id:
                self.inside_root = True
                self.root_depth = 0
            if self.inside_root:
                self.root_depth += 1
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
        elif tag in _BLOCK_TAGS and self.inside_root and not self.skip_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        """
        Close skipped elements, end blocks and leave the root element.

        Args:
            tag (str): The tag name.
        """
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        if tag in _VOID_TAGS:
            return
        if tag in _SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif tag in _BLOCK_TAGS and self.inside_root and not self.skip_depth:
            self.parts.append("\n")
        if self.root_id is not None and self.inside_root:
            self.root_depth -= 1
            if self.root_depth <= 0:
                self.inside_root = False

    def handle_data(self, data: str) -> None:
        """
        Collect text: the ``<title>`` separately, everything else when visible.

        Args:
            data (str): Text content.
        """
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.inside_root and not self.skip_depth:
            self.parts.append(data)




# ==============================
# FUNCTIONS
# ==============================

def _tidy(text: str) -> str:
    """
    Collapse spaces in each line and keep at most one empty line in a row.

    Args:
        text (str): Raw extracted text.

    Returns:
        str: The tidied text.
    """
    lines = [re.sub(r"[ \t\r\f\v ]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def html_to_text(html: str, root_id: Optional[str] = None) -> str:
    """
    Extract the visible text of an HTML document.

    Args:
        html (str): The document.
        root_id (Optional[str]): Only extract the subtree of the element with this ``id``.

    Returns:
        str: The text, one block per line.
    """
    parser = _Extractor(root_id)
    parser.feed(html)
    parser.close()
    return _tidy("".join(parser.parts))


def html_title(html: str) -> str:
    """
    Extract the ``<title>`` of an HTML document.

    Args:
        html (str): The document.

    Returns:
        str: The title, with single spaces (empty if there is none).
    """
    parser = _Extractor(root_id="\0never")  # A root that never matches: collect only the title.
    parser.feed(html)
    parser.close()
    return re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
