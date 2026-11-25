"""Deadline calculator: the mechanism is code, the law is data.

* ``regime.py``   — a deadline regime (unit, start rule, non-business days, …) where every
                     parameter carries ``src`` (an ``A-`` id) and a literal ``quote`` from it
* ``calendar.py`` — holiday calendars by scope (national, regional, local), each holiday sourced
* ``sources.py``  — checks every ``src``/``quote`` pair against the registry snapshots
* ``engine.py``   — the pure computation, with a day-by-day trace
* ``store.py``    — ``deadlines/P-NNN.json`` records, ``DEADLINES.md`` rendering, upcoming deadlines
* ``service.py``  — compute / recheck / status changes, tying everything together

No legal rule is written in this package. If a regime parameter, a holiday or
an event is not backed by a verified authority whose text contains the quote,
nothing is computed.
"""
