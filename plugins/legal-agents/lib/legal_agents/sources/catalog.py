"""Which adapter handles which kind. The only place that knows every source."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
from typing import Iterable

# Internal:
from ..errors import SourceError
from ..workspace import Matter
from .base import SourceAdapter
from .boe import BoeAdapter
from .cellar import CellarAdapter
from .hosts import HostPolicy
from .http import HttpClient
from .local_file import LocalFileAdapter
from .tc import TcAdapter
from .web import WebAdapter




# ==============================
# CLASSES
# ==============================

class Catalog:
    """
    Registry of source adapters by entry kind.

    Args:
        adapters (Iterable[SourceAdapter]): The adapters; each declares its ``kinds``.

    Raises:
        ValueError: Two adapters claim the same kind.
    """

    def __init__(self, adapters: Iterable[SourceAdapter]) -> None:
        self._by_kind: dict[str, SourceAdapter] = {}
        for adapter in adapters:
            for kind in adapter.kinds:
                if kind in self._by_kind:
                    raise ValueError(f"two adapters claim kind {kind!r}")
                self._by_kind[kind] = adapter

    def for_kind(self, kind: str) -> SourceAdapter:
        """
        Get the adapter of a kind.

        Args:
            kind (str): Entry kind.

        Returns:
            SourceAdapter: The adapter.

        Raises:
            SourceError: No adapter handles that kind.
        """
        try:
            return self._by_kind[kind]
        except KeyError:
            raise SourceError(f"no source adapter for kind {kind!r}") from None

    @property
    def kinds(self) -> tuple[str, ...]:
        """tuple[str, ...]: Every kind with an adapter."""
        return tuple(self._by_kind)




# ==============================
# FUNCTIONS
# ==============================

def default_catalog(http: HttpClient, matter: Matter, allowed_hosts: Iterable[str]) -> Catalog:
    """
    Build the catalog of every official source.

    Args:
        http (HttpClient): The HTTP client shared by the network adapters.
        matter (Matter): The matter (for client-supplied files).
        allowed_hosts (Iterable[str]): Official hosts allowed for generic web retrieval.

    Returns:
        Catalog: BOE, CELLAR, TC, web and local-file adapters.
    """
    return Catalog(
        [
            BoeAdapter(http),
            CellarAdapter(http),
            TcAdapter(http),
            WebAdapter(http, HostPolicy(allowed_hosts)),
            LocalFileAdapter(matter),
        ]
    )
