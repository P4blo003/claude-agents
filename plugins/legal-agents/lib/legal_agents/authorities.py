"""Application service: register and verify authorities.

It ties a source adapter (what the official source says) to the store (what
the matter keeps). Agents never write entries by hand: ``register`` builds
the entry from the official response, and ``verify`` re-checks it.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
from dataclasses import dataclass
from typing import Optional

# Internal:
from . import TOOL_VERSION
from .clock import Clock, iso_timestamp, today
from .errors import NotInForceError, RegistryError, SourceError
from .registry.model import Authority, CheckRecord, most_severe, parse_iso_date
from .registry.store import AuthorityStore
from .sources.base import Locator, compare, locator_from_entry
from .sources.catalog import Catalog
from .sources.normalize import tidy_spaces




# ==============================
# CONSTANTS
# ==============================

# A reason shorter than this cannot say why a date decides the applicable version.
MIN_REASON_CHARS = 5




# ==============================
# CLASSES
# ==============================

@dataclass
class Registration:
    """
    Result of a registration.

    Attributes:
        authority (Authority): The entry, new or already registered.
        created (bool): False when an identical entry already existed.
    """

    authority: Authority
    created: bool


class AuthorityService:
    """
    Register authorities from official sources and re-check them.

    Args:
        store (AuthorityStore): The matter's registry.
        catalog (Catalog): The source adapters by kind.
        clock (Clock): Source of the current time.
    """

    def __init__(self, store: AuthorityStore, catalog: Catalog, clock: Clock) -> None:
        self.store = store
        self.catalog = catalog
        self.clock = clock

    def register(
        self,
        locator: Locator,
        as_of: str,
        as_of_reason: str,
        pinpoint: str = "",
        registered_by: str = "unknown",
    ) -> Registration:
        """
        Retrieve the unit in force on ``as_of`` and add it to the registry.

        Registering the same unit for the same date twice returns the existing entry.

        Args:
            locator (Locator): What to retrieve.
            as_of (str): Date that decides the applicable version (``YYYY-MM-DD``).
            as_of_reason (str): Why that date (e.g. the fact it comes from).
            pinpoint (str): Exact part cited, e.g. ``art. 30.2``.
            registered_by (str): Name of the agent that registers it.

        Returns:
            Registration: The entry and whether it was created.

        Raises:
            RegistryError: Missing date or reason.
            NotInForceError: Nothing was in force on ``as_of``.
            SourceError: The source failed.
        """
        as_of_date = parse_iso_date(as_of)
        if as_of_date is None:
            raise RegistryError("--as-of is required (YYYY-MM-DD)")
        if len(as_of_reason.strip()) < MIN_REASON_CHARS:
            raise RegistryError("--as-of-reason must say why this date decides the applicable version (e.g. 'fecha del contrato, H-003')")
        adapter = self.catalog.for_kind(locator.kind)
        fresh = adapter.retrieve(locator, as_of_date, today(self.clock))
        existing = self.store.find_same(fresh.kind, fresh.source.system, fresh.source.id, fresh.source.block, as_of_date.isoformat())
        if existing is not None:
            return Registration(existing, created=False)
        snapshot = self.store.save_snapshot(fresh.text, fresh.raw, fresh.raw_ext)
        now = iso_timestamp(self.clock)

        def build(authority_id: str) -> Authority:
            return Authority(
                id=authority_id,
                kind=fresh.kind,
                citation=tidy_spaces(fresh.citation),
                pinpoint=pinpoint.strip(),
                source=fresh.source,
                as_of=as_of_date.isoformat(),
                as_of_reason=as_of_reason.strip(),
                version=fresh.version,
                metadata=fresh.metadata,
                metadata_origin=fresh.metadata_origin,
                verification=fresh.verification,
                snapshot=snapshot,
                last_check=CheckRecord(at=now, tool_version=TOOL_VERSION, state=most_severe(fresh.states), details=list(fresh.warnings)),
                registered={"at": now, "by": registered_by or "unknown", "tool_version": TOOL_VERSION},
                warnings=list(fresh.warnings),
            )

        return Registration(self.store.add(build), created=True)

    def check(self, entry: Authority) -> CheckRecord:
        """
        Re-retrieve an entry at its ``as_of`` and compare it with what was registered.

        Source failures are reported as a state, never raised.

        Args:
            entry (Authority): The registered entry.

        Returns:
            CheckRecord: The state found and its details.
        """
        now = iso_timestamp(self.clock)
        try:
            adapter = self.catalog.for_kind(entry.kind)
            fresh = adapter.retrieve(locator_from_entry(entry), entry.as_of_date, today(self.clock))
        except NotInForceError as exc:
            return CheckRecord(at=now, tool_version=TOOL_VERSION, state="derogated", details=[f"the source now says: {exc}"])
        except SourceError as exc:
            return CheckRecord(at=now, tool_version=TOOL_VERSION, state="unreachable", details=[str(exc)])
        result = compare(entry, fresh)
        return CheckRecord(at=now, tool_version=TOOL_VERSION, state=result.state, details=result.details)

    def verify(self, entry: Authority, record: bool) -> CheckRecord:
        """
        Check an entry and, optionally, store the result in it.

        Args:
            entry (Authority): The registered entry.
            record (bool): Write the result to the entry's ``last_check``.

        Returns:
            CheckRecord: The state found and its details.
        """
        outcome = self.check(entry)
        if record:
            entry.last_check = outcome
            self.store.update(entry)
        return outcome




# ==============================
# FUNCTIONS
# ==============================

def check_age_days(entry: Authority, now: dt.datetime) -> Optional[int]:
    """
    Days since an entry was last checked.

    Args:
        entry (Authority): The registered entry.
        now (dt.datetime): The current time (timezone-aware).

    Returns:
        Optional[int]: Whole days since the last check, or None if its timestamp is unreadable.
    """
    try:
        checked = dt.datetime.strptime(entry.last_check.at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    return (now - checked).days
