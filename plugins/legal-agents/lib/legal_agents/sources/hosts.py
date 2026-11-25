"""Allowlist of official hosts for generic web retrieval."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import urllib.parse
from typing import Iterable

# Internal:
from ..errors import SourceError




# ==============================
# CLASSES
# ==============================

class HostPolicy:
    """
    Decide which URLs generic web retrieval may fetch.

    A URL is allowed when it uses HTTP(S), has no credentials, and its host
    equals, or is a subdomain of, an allowed domain.

    Args:
        allowed_domains (Iterable[str]): The allowed domains (e.g. ``boe.es``).
    """

    def __init__(self, allowed_domains: Iterable[str]) -> None:
        self.allowed = tuple(d.lower().lstrip(".") for d in allowed_domains if d)

    def allows(self, url: str) -> bool:
        """
        Check a URL against the allowlist.

        Args:
            url (str): The URL.

        Returns:
            bool: True if the URL may be fetched.
        """
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return False
        if parts.scheme not in ("https", "http") or not parts.hostname:
            return False
        if parts.username or parts.password:
            return False
        host = parts.hostname.lower().rstrip(".")
        return any(host == d or host.endswith("." + d) for d in self.allowed)

    def require(self, url: str) -> str:
        """
        Accept only an allowed URL.

        Args:
            url (str): The URL.

        Returns:
            str: The same URL.

        Raises:
            SourceError: The host is not allowed.
        """
        if not self.allows(url):
            host = urllib.parse.urlsplit(url).hostname or url
            raise SourceError(
                f"{host} is not an allowed official host. Allowed domains are listed in "
                "legal/workspace.json (allowed_hosts); only the client can add one."
            )
        return url
