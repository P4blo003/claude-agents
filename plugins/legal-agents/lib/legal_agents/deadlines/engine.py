"""The computation. Pure: no files, no network, no clock.

Weekdays are numbered as in Python: 0 = Monday … 6 = Sunday.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import calendar as _calendar
import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Optional

# Internal:
from ..errors import RulesError
from .calendar import Holiday, HolidayCalendar
from .regime import Sourced




# ==============================
# CONSTANTS
# ==============================

MAX_DAYS = 3660  # Ten years: anything longer is a modelling error.
WEEKDAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Place:
    """
    Where a holiday calendar applies.

    Attributes:
        regional (Optional[str]): Autonomous-community code, e.g. ``es-md``.
        local (Optional[str]): Municipality, e.g. ``madrid``.
    """

    regional: Optional[str] = None
    local: Optional[str] = None


@dataclass(frozen=True)
class Suspension:
    """
    A period during which the deadline does not run.

    Attributes:
        start (dt.date): First suspended day.
        end (dt.date): Last suspended day (inclusive).
        label (str): The facts that open and close it, e.g. ``H-009→H-010``.
        src (str): The authority that provides for the suspension.
    """

    start: dt.date
    end: dt.date
    label: str
    src: str


@dataclass
class DeadlineInput:
    """
    The facts of one deadline computation.

    Attributes:
        trigger_date (dt.date): Date of the triggering fact (dies a quo).
        trigger_time (Optional[str]): Its time ``HH:MM``, needed for hour deadlines.
        seat (Place): Where the authority or court sits.
        residence (Optional[Place]): Where the client lives (for regimes that combine both).
        filing_channel (str): ``court``, ``administrative_registry``, ``other``...
        suspensions (list[Suspension]): Periods the deadline does not run.
        target_margin_business_days (int): Business days of margin for the target date.
        timezone (str): IANA time zone of the place.
    """

    trigger_date: dt.date
    trigger_time: Optional[str]
    seat: Place
    residence: Optional[Place]
    filing_channel: str
    suspensions: list[Suspension] = field(default_factory=list)
    target_margin_business_days: int = 0
    timezone: str = "Europe/Madrid"


@dataclass
class TraceStep:
    """
    One line of the day-by-day trace.

    Attributes:
        date (str): The day (ISO).
        counted (bool): Whether the day counts towards the deadline.
        n (Optional[int]): Ordinal of the day when counted.
        reason (str): Why it counts or not, in Spanish.
        src (list[str]): Authorities behind the reason.
    """

    date: str
    counted: bool
    n: Optional[int]
    reason: str
    src: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """
        Serialize the step.

        Returns:
            dict[str, Any]: The JSON-ready step.
        """
        return {"date": self.date, "counted": self.counted, "n": self.n, "reason": self.reason, "src": self.src}


@dataclass
class DeadlineResult:
    """
    Outcome of one computation (one reading of the regime).

    Attributes:
        variant (Optional[str]): The reading, or None for the main one.
        effective_trigger (str): Date the counting is anchored to (ISO).
        due_date (str): Last day of the deadline (ISO).
        due_time (Optional[str]): Time limit on that day, if any.
        last_moment_date (str): Last day to file, grace period included (ISO).
        last_moment_time (Optional[str]): Time limit on that day, if any.
        target_date (Optional[str]): Recommended date, with the safety margin (ISO).
        timezone (str): IANA time zone of the place.
        sources (list[str]): Every authority that decided the result.
        trace (list[TraceStep]): The day-by-day trace.
        notes (list[str]): Remarks about the computation.
    """

    variant: Optional[str]
    effective_trigger: str
    due_date: str
    due_time: Optional[str]
    last_moment_date: str
    last_moment_time: Optional[str]
    target_date: Optional[str]
    timezone: str
    sources: list[str]
    trace: list[TraceStep]
    notes: list[str]

    def last_moment_key(self) -> tuple[str, str]:
        """
        Sort key of the last moment (a missing time counts as the end of the day).

        Returns:
            tuple[str, str]: (date, time).
        """
        return (self.last_moment_date, self.last_moment_time or "23:59")

    def to_dict(self) -> dict[str, Any]:
        """
        Serialize the result.

        Returns:
            dict[str, Any]: The JSON-ready result, trace included.
        """
        return {
            "variant": self.variant,
            "effective_trigger": self.effective_trigger,
            "due_date": self.due_date,
            "due_time": self.due_time,
            "last_moment_date": self.last_moment_date,
            "last_moment_time": self.last_moment_time,
            "target_date": self.target_date,
            "timezone": self.timezone,
            "sources": self.sources,
            "notes": self.notes,
            "trace": [t.to_dict() for t in self.trace],
        }


class DayClassifier:
    """
    Decide, with a reason and its sources, whether a day is a business day.

    Args:
        params (dict[str, Sourced]): The regime's parameters.
        calendars (list[HolidayCalendar]): The loaded holiday calendars.
        inputs (DeadlineInput): The places and suspensions of the deadline.

    Raises:
        RulesError: The regime needs a place the request does not give.
    """

    def __init__(self, params: dict[str, Sourced], calendars: list[HolidayCalendar], inputs: DeadlineInput) -> None:
        self.params = params
        weekdays = params.get("non_business_weekdays")
        self.weekdays = set(weekdays.value) if weekdays else set()
        self.weekdays_src = weekdays.src if weekdays else ""
        periods = params.get("excluded_periods")
        self.periods = [(p["from"], p["to"]) for p in periods.value] if periods else []
        self.periods_src = periods.src if periods else ""
        self.scopes = self._required_scopes(params, inputs)
        self.covered: set[tuple[str, int]] = set()
        self.holidays: dict[dt.date, list[Holiday]] = {}
        for cal in calendars:
            self.covered |= cal.covers
            for holiday in cal.holidays:
                if holiday.scope in self.scopes:
                    self.holidays.setdefault(holiday.date, []).append(holiday)
        self.suspensions = inputs.suspensions

    @staticmethod
    def _required_scopes(params: dict[str, Sourced], inputs: DeadlineInput) -> list[str]:
        """
        Holiday scopes that apply, from the regime's scope types and the request's places.

        Args:
            params (dict[str, Sourced]): The regime's parameters.
            inputs (DeadlineInput): The request's places.

        Returns:
            list[str]: Scopes such as ``national``, ``regional:es-md``, ``local:madrid``.

        Raises:
            RulesError: A required place (seat or residence, regional or local) is missing.
        """
        if "holiday_scopes" not in params:
            return []
        types = params["holiday_scopes"].value
        sites = [("sede", inputs.seat)]
        if params["combine"].value == "union":
            if inputs.residence is None:
                raise RulesError("this regime combines the holidays of the residence and the seat: the request needs places.residence")
            sites.append(("residencia", inputs.residence))
        scopes: list[str] = []
        for kind in types:
            if kind == "national":
                scopes.append("national")
                continue
            for label, place in sites:
                value = place.regional if kind == "regional" else place.local
                if not value:
                    raise RulesError(f"the request needs places.{'seat' if label == 'sede' else 'residence'}.{kind}")
                scopes.append(f"{kind}:{value.strip().lower()}")
        return list(dict.fromkeys(scopes))

    def _require_coverage(self, day: dt.date) -> None:
        """
        Fail when no loaded calendar is complete for the day's year in every scope.

        Args:
            day (dt.date): The day being classified.

        Raises:
            RulesError: Some scope has no calendar for that year.
        """
        missing = [s for s in self.scopes if (s, day.year) not in self.covered]
        if missing:
            raise RulesError(
                f"no loaded calendar covers {', '.join(missing)} in {day.year}: register the official holiday "
                "calendar for that year and add it to the request"
            )

    def in_excluded_period(self, day: dt.date) -> Optional[tuple[str, list[str]]]:
        """
        Check whether a day falls in an excluded period (e.g. August).

        Args:
            day (dt.date): The day.

        Returns:
            Optional[tuple[str, list[str]]]: (reason, sources), or None if it is not excluded.
        """
        for start, end in self.periods:
            if _in_period(day, start, end):
                return f"periodo inhábil {start}…{end}", [self.periods_src]
        return None

    def suspension(self, day: dt.date) -> Optional[Suspension]:
        """
        Find the suspension a day falls in.

        Args:
            day (dt.date): The day.

        Returns:
            Optional[Suspension]: The suspension, or None.
        """
        for item in self.suspensions:
            if item.start <= day <= item.end:
                return item
        return None

    def non_business_reason(self, day: dt.date) -> Optional[tuple[str, list[str]]]:
        """
        Classify a day.

        Args:
            day (dt.date): The day.

        Returns:
            Optional[tuple[str, list[str]]]: None for a business day, else (reason, sources).

        Raises:
            RulesError: No calendar covers the day's year in some scope.
        """
        if day.weekday() in self.weekdays:
            return WEEKDAY_NAMES[day.weekday()], [self.weekdays_src]
        self._require_coverage(day)
        if day in self.holidays:
            items = self.holidays[day]
            return "festivo " + "; ".join(f"{h.scope} ({h.name})" for h in items), sorted({h.src for h in items})
        return self.in_excluded_period(day)

    def next_business_day(self, day: dt.date, trace: list[TraceStep]) -> dt.date:
        """
        Move forward to the first business day, recording each skipped day.

        Args:
            day (dt.date): Starting day (returned as is if it is a business day).
            trace (list[TraceStep]): Trace to append the skipped days to.

        Returns:
            dt.date: The first business day on or after ``day``.

        Raises:
            RulesError: No business day within ten years.
        """
        for _ in range(MAX_DAYS):
            reason = self.non_business_reason(day)
            if reason is None:
                return day
            trace.append(TraceStep(day.isoformat(), False, None, f"inhábil: {reason[0]} → se pasa al siguiente hábil", reason[1]))
            day += dt.timedelta(days=1)
        raise RulesError("no business day found within ten years")

    def business_days_after(self, day: dt.date, count: int) -> dt.date:
        """
        Find the business day a number of business days after a day.

        Args:
            day (dt.date): Starting day (not counted).
            count (int): Business days to move.

        Returns:
            dt.date: The resulting business day.

        Raises:
            RulesError: Not found within ten years.
        """
        found = 0
        for _ in range(MAX_DAYS):
            day += dt.timedelta(days=1)
            if self.non_business_reason(day) is None:
                found += 1
                if found == count:
                    return day
        raise RulesError("no business day found within ten years")

    def business_days_before(self, day: dt.date, count: int, floor: dt.date) -> dt.date:
        """
        Find the business day a number of business days before a day, never on or before a floor.

        Args:
            day (dt.date): Starting day (not counted).
            count (int): Business days to move back.
            floor (dt.date): The result is always after this day.

        Returns:
            dt.date: The resulting day.
        """
        found = 0
        current = day
        while found < count:
            candidate = current - dt.timedelta(days=1)
            if candidate <= floor:
                break
            current = candidate
            if self.non_business_reason(current) is None:
                found += 1
        return current




# ==============================
# FUNCTIONS
# ==============================

def _in_period(day: dt.date, start: str, end: str) -> bool:
    """
    Check whether a day falls in a yearly ``MM-DD`` period.

    Args:
        day (dt.date): The day.
        start (str): First day of the period (``MM-DD``).
        end (str): Last day of the period (``MM-DD``), possibly in the next year.

    Returns:
        bool: True if the day is in the period (periods may wrap the new year, e.g. 12-24 … 01-06).
    """
    key = f"{day.month:02d}-{day.day:02d}"
    if start <= end:
        return start <= key <= end
    return key >= start or key <= end


def _days_between(first: dt.date, last: dt.date) -> list[dt.date]:
    """
    Every day from one date to another, both included.

    Args:
        first (dt.date): First day.
        last (dt.date): Last day.

    Returns:
        list[dt.date]: The days (empty if ``last`` is before ``first``).
    """
    return [first + dt.timedelta(days=i) for i in range((last - first).days + 1)]


def add_months(anchor: dt.date, months: int, missing_day: str) -> tuple[dt.date, bool]:
    """
    Add months to a date, keeping its day number.

    Args:
        anchor (dt.date): Starting date.
        months (int): Months to add.
        missing_day (str): ``last_day_of_month`` or ``first_day_next_month``, when the target month is too short.

    Returns:
        tuple[dt.date, bool]: The resulting date, and whether the day number was missing in that month.
    """
    index = anchor.month - 1 + months
    year, month = anchor.year + index // 12, index % 12 + 1
    last = _calendar.monthrange(year, month)[1]
    if anchor.day <= last:
        return dt.date(year, month, anchor.day), False
    if missing_day == "last_day_of_month":
        return dt.date(year, month, last), True
    return dt.date(year, month, last) + dt.timedelta(days=1), True


def _effective_trigger(params: dict[str, Sourced], inputs: DeadlineInput, trace: list[TraceStep], used: set[str]) -> dt.date:
    """
    Date the counting is anchored to (the trigger, or a deemed notification after some days).

    Args:
        params (dict[str, Sourced]): The regime's parameters.
        inputs (DeadlineInput): The deadline's facts.
        trace (list[TraceStep]): Trace to append to.
        used (set[str]): Sources used so far (updated).

    Returns:
        dt.date: The effective trigger date.
    """
    rule = params.get("trigger_effective")
    day = inputs.trigger_date
    if rule is None or rule.value == "as_is":
        trace.append(TraceStep(day.isoformat(), False, 0, "hecho desencadenante (dies a quo)"))
        return day
    days = rule.value["deemed_after_calendar_days"]
    effective = day + dt.timedelta(days=days)
    used.add(rule.src)
    trace.append(TraceStep(day.isoformat(), False, 0, "puesta a disposición (hecho desencadenante)"))
    trace.append(TraceStep(effective.isoformat(), False, 0, f"se tiene por practicada a los {days} días naturales", [rule.src]))
    return effective


def _count_days(params: dict[str, Sourced], inputs: DeadlineInput, classifier: DayClassifier,
                start: dt.date, trace: list[TraceStep], used: set[str]) -> dt.date:
    """
    Count business or calendar days.

    Args:
        params (dict[str, Sourced]): The regime's parameters.
        inputs (DeadlineInput): The deadline's facts.
        classifier (DayClassifier): Classifies each day.
        start (dt.date): Effective trigger date.
        trace (list[TraceStep]): Trace to append to.
        used (set[str]): Sources used so far (updated).

    Returns:
        dt.date: The day the count is reached.

    Raises:
        RulesError: The count is not reached within ten years.
    """
    unit = params["unit"].value
    amount = params["amount"].value
    used.update({params["unit"].src, params["amount"].src, params["start"].src})
    day = start if params["start"].value == "same_day" else start + dt.timedelta(days=1)
    skip_excluded = unit == "calendar_days" and "calendar_days_skip_excluded" in params and params["calendar_days_skip_excluded"].value
    if skip_excluded:
        used.add(params["calendar_days_skip_excluded"].src)
    counted = 0
    for _ in range(MAX_DAYS):
        suspended = classifier.suspension(day)
        if suspended is not None:
            trace.append(TraceStep(day.isoformat(), False, None, f"suspendido: {suspended.label}", [suspended.src]))
            used.add(suspended.src)
        else:
            if unit == "business_days":
                reason = classifier.non_business_reason(day)
            else:
                reason = classifier.in_excluded_period(day) if skip_excluded else None
            if reason is None:
                counted += 1
                trace.append(TraceStep(day.isoformat(), True, counted, f"día {counted} de {amount}"))
                if counted == amount:
                    return day
            else:
                trace.append(TraceStep(day.isoformat(), False, None, f"no se cuenta: {reason[0]}", reason[1]))
                used.update(reason[1])
        day += dt.timedelta(days=1)
    raise RulesError("the deadline does not end within ten years: check the regime")


def _months(params: dict[str, Sourced], classifier: DayClassifier, start: dt.date,
            trace: list[TraceStep], used: set[str]) -> dt.date:
    """
    Compute a deadline in months or years (date to date), with suspensions and excluded periods.

    Args:
        params (dict[str, Sourced]): The regime's parameters.
        classifier (DayClassifier): Classifies each day.
        start (dt.date): Effective trigger date (the anchor).
        trace (list[TraceStep]): Trace to append to.
        used (set[str]): Sources used so far (updated).

    Returns:
        dt.date: The due date, before the last-day rule is applied.
    """
    amount = params["amount"].value
    months = amount * (12 if params["unit"].value == "years" else 1)
    used.update({params["unit"].src, params["amount"].src, params["month_anchor"].src})
    due, missing = add_months(start, months, params["missing_day"].value)
    unit_label = "año(s)" if params["unit"].value == "years" else "mes(es)"
    trace.append(TraceStep(due.isoformat(), True, amount, f"{amount} {unit_label} de fecha a fecha desde {start.isoformat()}", [params["month_anchor"].src]))
    if missing:
        used.add(params["missing_day"].src)
        trace.append(TraceStep(due.isoformat(), True, None, "no hay día equivalente en el mes de vencimiento", [params["missing_day"].src]))
    if params["month_anchor"].value == "previous_day":
        due -= dt.timedelta(days=1)
        trace.append(TraceStep(due.isoformat(), True, None, "vence el día anterior al equivalente", [params["month_anchor"].src]))
    # Suspended days within the term extend it by as many days. The extension can itself reach
    # another suspension, so repeat until no new suspended day falls inside the term.
    suspended: set[dt.date] = set()
    while True:
        new_days = {
            day
            for item in classifier.suspensions
            for day in _days_between(max(item.start, start + dt.timedelta(days=1)), min(item.end, due))
            if day not in suspended
        }
        if not new_days:
            break
        suspended |= new_days
        due += dt.timedelta(days=len(new_days))
    if suspended:
        sources = sorted({s.src for s in classifier.suspensions})
        used.update(sources)
        trace.append(TraceStep(due.isoformat(), True, None, f"se añaden {len(suspended)} día(s) de suspensión", sources))
    effect = params["effect_on_months"].value if "effect_on_months" in params else "none"
    if classifier.periods and effect != "none":
        used.add(params["effect_on_months"].src)
        if effect == "end_moves_after_period":
            moved = False
            while classifier.in_excluded_period(due):
                due += dt.timedelta(days=1)
                moved = True
            if moved:
                trace.append(TraceStep(due.isoformat(), True, None, "el vencimiento caía en periodo inhábil: pasa al día siguiente al periodo", [params["effect_on_months"].src, classifier.periods_src]))
        elif effect == "period_not_counted":
            cursor, extra = start, 0
            while cursor < due:
                cursor += dt.timedelta(days=1)
                if classifier.in_excluded_period(cursor):
                    extra += 1
                    due += dt.timedelta(days=1)
            if extra:
                trace.append(TraceStep(due.isoformat(), True, None, f"no se computan {extra} día(s) de periodo inhábil", [params["effect_on_months"].src, classifier.periods_src]))
    return due


def _hours(params: dict[str, Sourced], inputs: DeadlineInput, classifier: DayClassifier,
           start: dt.date, trace: list[TraceStep], used: set[str]) -> tuple[dt.date, str]:
    """
    Count hours, skipping the hours of non-business days.

    Args:
        params (dict[str, Sourced]): The regime's parameters.
        inputs (DeadlineInput): The deadline's facts (the trigger time is required).
        classifier (DayClassifier): Classifies each day.
        start (dt.date): Effective trigger date.
        trace (list[TraceStep]): Trace to append to.
        used (set[str]): Sources used so far (updated).

    Returns:
        tuple[dt.date, str]: The due date and time ``HH:MM``.

    Raises:
        RulesError: No trigger time, or the count is not reached within ten years.
    """
    if not inputs.trigger_time:
        raise RulesError("an hours deadline needs the time of the triggering fact (Fecha 'YYYY-MM-DD HH:MM' in FACTS.md)")
    used.update({params["unit"].src, params["amount"].src})
    hour, minute = (int(x) for x in inputs.trigger_time.split(":"))
    moment = dt.datetime(start.year, start.month, start.day, hour, minute)
    remaining = dt.timedelta(hours=params["amount"].value)
    for _ in range(MAX_DAYS):
        day = moment.date()
        reason = classifier.non_business_reason(day)
        next_midnight = dt.datetime(day.year, day.month, day.day) + dt.timedelta(days=1)
        if reason is not None:
            trace.append(TraceStep(day.isoformat(), False, None, f"horas no hábiles: {reason[0]}", reason[1]))
            used.update(reason[1])
            moment = next_midnight
            continue
        available = next_midnight - moment
        if remaining <= available:
            moment += remaining
            trace.append(TraceStep(day.isoformat(), True, None, f"se completa a las {moment:%H:%M}"))
            return moment.date(), f"{moment:%H:%M}"
        remaining -= available
        # total_seconds(): a whole day is timedelta(days=1), whose .seconds is 0.
        trace.append(TraceStep(day.isoformat(), True, None, f"{int(available.total_seconds() // 3600)} h hábiles"))
        moment = next_midnight
    raise RulesError("the deadline does not end within ten years: check the regime")


def compute(params: dict[str, Sourced], calendars: list[HolidayCalendar], inputs: DeadlineInput,
            variant: Optional[str] = None) -> DeadlineResult:
    """
    Compute one deadline under one set of (already verified) parameters.

    Args:
        params (dict[str, Sourced]): The parameters of one reading of the regime.
        calendars (list[HolidayCalendar]): The holiday calendars.
        inputs (DeadlineInput): The deadline's facts.
        variant (Optional[str]): Id of the reading, or None for the main one.

    Returns:
        DeadlineResult: Due date, last moment, target date, sources and trace.

    Raises:
        RulesError: Missing places or calendars, or the deadline does not end within ten years.
    """
    trace: list[TraceStep] = []
    used: set[str] = set()
    notes: list[str] = []
    classifier = DayClassifier(params, calendars, inputs)
    if "holiday_scopes" in params:
        used.update({params["holiday_scopes"].src, params["combine"].src})
    if "non_business_weekdays" in params:
        used.add(params["non_business_weekdays"].src)
    effective = _effective_trigger(params, inputs, trace, used)
    unit = params["unit"].value
    due_time: Optional[str] = None
    if unit in ("business_days", "calendar_days"):
        due = _count_days(params, inputs, classifier, effective, trace, used)
    elif unit in ("months", "years"):
        due = _months(params, classifier, effective, trace, used)
    else:
        due, due_time = _hours(params, inputs, classifier, effective, trace, used)
        notes.append("horas computadas en hora local del lugar, sin ajuste por cambio de horario de verano")
    if unit in ("calendar_days", "months", "years") and params["end_if_non_business"].value == "next_business_day":
        used.add(params["end_if_non_business"].src)
        due = classifier.next_business_day(due, trace)
    if due_time is None and "end_time" in params:
        due_time = params["end_time"].value
        used.add(params["end_time"].src)
    last_date, last_time = due, due_time
    grace = params.get("grace")
    if grace is not None and inputs.filing_channel in grace.value["applies_to"]:
        last_date = classifier.business_days_after(due, grace.value["business_days_after"])
        last_time = grace.value["until"]
        used.add(grace.src)
        trace.append(TraceStep(last_date.isoformat(), False, None, f"plazo de gracia para presentar: hasta las {last_time}", [grace.src]))
    elif grace is not None:
        notes.append(f"el plazo de gracia del régimen no se aplica al canal '{inputs.filing_channel}'")
    target: Optional[str] = None
    if inputs.target_margin_business_days > 0 and unit != "hours":
        target = classifier.business_days_before(due, inputs.target_margin_business_days, effective).isoformat()
    used.update(src for step in trace for src in step.src)  # Every source that decided a day.
    return DeadlineResult(
        variant=variant,
        effective_trigger=effective.isoformat(),
        due_date=due.isoformat(),
        due_time=due_time,
        last_moment_date=last_date.isoformat(),
        last_moment_time=last_time,
        target_date=target,
        timezone=inputs.timezone,
        sources=sorted(s for s in used if s),
        trace=trace,
        notes=notes,
    )
