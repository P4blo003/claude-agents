"""Injectable clocks, so that everything that depends on "now" is testable."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
from typing import Protocol

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - zoneinfo is standard from Python 3.9
    ZoneInfo = None  # type: ignore[assignment,misc]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]




# ==============================
# CONSTANTS
# ==============================

# Deadlines and versions are judged on the calendar of the place, not of UTC.
DEFAULT_TIMEZONE = "Europe/Madrid"




# ==============================
# CLASSES
# ==============================

class Clock(Protocol):
    """
    Source of the current time.
    """

    def now(self) -> dt.datetime:
        """
        Return the current time.

        Returns:
            dt.datetime: Current time, timezone-aware, in UTC.
        """
        ...


class SystemClock:
    """
    The real clock.
    """

    def now(self) -> dt.datetime:
        """
        Return the current time.

        Returns:
            dt.datetime: Current time, timezone-aware, in UTC.
        """
        return dt.datetime.now(dt.timezone.utc)


class FixedClock:
    """
    A clock frozen at a given instant (for tests and reproducible runs).

    Args:
        instant (dt.datetime): The instant to return. A naive value is taken as UTC.
    """

    def __init__(self, instant: dt.datetime) -> None:
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=dt.timezone.utc)
        self._instant = instant

    def now(self) -> dt.datetime:
        """
        Return the frozen instant.

        Returns:
            dt.datetime: The instant given at construction.
        """
        return self._instant




# ==============================
# FUNCTIONS
# ==============================

def iso_timestamp(clock: Clock) -> str:
    """
    Format the clock's current time as an ISO 8601 UTC timestamp.

    Args:
        clock (Clock): Source of the current time.

    Returns:
        str: The time as ``YYYY-MM-DDTHH:MM:SSZ``.
    """
    return clock.now().astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today(clock: Clock, timezone: str = DEFAULT_TIMEZONE) -> dt.date:
    """
    Return the clock's current date in a time zone.

    Between midnight and 01:00/02:00 in Madrid it is still the previous day in
    UTC, so the date must be taken in the place's own time zone.

    Args:
        clock (Clock): Source of the current time.
        timezone (str): IANA time zone (default ``Europe/Madrid``; ``Atlantic/Canary`` in the Canary Islands).

    Returns:
        dt.date: Current date in that time zone (in UTC if the zone is unknown to the system).
    """
    now = clock.now()
    if ZoneInfo is not None:
        try:
            return now.astimezone(ZoneInfo(timezone)).date()
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return now.astimezone(dt.timezone.utc).date()
