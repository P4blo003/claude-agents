"""Deadline calculator: sourced regimes, calendars, engine rules and the service.

The regimes here are synthetic: their "law" is a test norm stored as a snapshot,
so the tests exercise the mechanism without asserting anything about real law.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import unittest
from typing import Any, Optional

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import CLOCK, WorkspaceCase

# Internal:
from legal_agents.deadlines.service import DeadlineService
from legal_agents.errors import RulesError




# ==============================
# CONSTANTS
# ==============================

# Text of the synthetic norm (A-001): every quote of the regimes below is taken from it.
NORM = (
    "Norma de prueba. Artículo 1. Los plazos de esta norma se cuentan por días hábiles. "
    "Artículo 2. El plazo es de diez días. Artículo 3. El cómputo empieza el día siguiente al de la notificación. "
    "Artículo 4. Son inhábiles los sábados y los domingos. "
    "Artículo 5. Son inhábiles los festivos nacionales, autonómicos y locales. "
    "Artículo 6. Se considera inhábil el día que lo sea en la residencia del interesado o en la sede del órgano. "
    "Artículo 7. Si el último día es inhábil, el plazo se prorroga al primer día hábil siguiente. "
    "Artículo 8. Los plazos por meses se computan de fecha a fecha. "
    "Artículo 9. Si en el mes de vencimiento no hay día equivalente, el plazo expira el último día del mes. "
    "Artículo 10. Agosto es inhábil. Artículo 11. Si el vencimiento cae en agosto, se traslada al primer día siguiente. "
    "Artículo 12. Los escritos pueden presentarse hasta las quince horas del día hábil siguiente al del vencimiento. "
    "Artículo 13. El plazo es de un mes. Artículo 14. El plazo es de veinticuatro horas. "
    "Artículo 15. La notificación se entiende practicada a los diez días naturales de su puesta a disposición. "
    "Artículo 16. Solo se consideran los festivos de la sede. "
    "Artículo 17. Del 24 de diciembre al 6 de enero es inhábil. "
    "Artículo 18. Otra lectura: el cómputo puede empezar el mismo día. "
    "Artículo 19. El plazo se suspende mientras dure la mediación. "
    "Artículo 20. El plazo es de tres días."
)
# Text of the synthetic holiday resolution (A-002).
CALENDAR_TEXT = (
    "Resolución de prueba: 8 de diciembre, Inmaculada Concepción. 25 de diciembre, Natividad del Señor. "
    "1 de enero, Año Nuevo. Comunidad de residencia: 3 de diciembre, fiesta regional de la residencia."
)




# ==============================
# FUNCTIONS
# ==============================

def P(value: Any, quote: str, src: str = "A-001") -> dict[str, Any]:
    """
    Build a sourced regime parameter.

    Args:
        value (Any): The parameter's value.
        quote (str): Literal text of the source.
        src (str): The source's id.

    Returns:
        dict[str, Any]: ``{value, src, quote}``.
    """
    return {"value": value, "src": src, "quote": quote}




# ==============================
# FIXTURES
# ==============================

BUSINESS = {
    "unit": P("business_days", "se cuentan por días hábiles"),
    "amount": P(10, "El plazo es de diez días"),
    "start": P("next_day", "El cómputo empieza el día siguiente"),
    "non_business_weekdays": P([5, 6], "Son inhábiles los sábados y los domingos"),
    "holiday_scopes": P(["national", "regional", "local"], "Son inhábiles los festivos nacionales, autonómicos y locales"),
    "combine": P("union", "Se considera inhábil el día que lo sea en la residencia del interesado o en la sede del órgano"),
}
MONTHS = {
    "unit": P("months", "Los plazos por meses se computan de fecha a fecha"),
    "amount": P(1, "El plazo es de un mes"),
    "month_anchor": P("same_day_number", "Los plazos por meses se computan de fecha a fecha"),
    "missing_day": P("last_day_of_month", "el plazo expira el último día del mes"),
    "end_if_non_business": P("next_business_day", "se prorroga al primer día hábil siguiente"),
    "non_business_weekdays": BUSINESS["non_business_weekdays"],
    "holiday_scopes": P(["national"], "Son inhábiles los festivos nacionales"),
    "combine": P("seat_only", "Solo se consideran los festivos de la sede"),
}




# ==============================
# CLASSES
# ==============================

class DeadlineCase(WorkspaceCase):
    """
    A matter with the synthetic norm (A-001), its holiday resolution (A-002), dated facts and two calendars.
    """

    def setUp(self) -> None:
        super().setUp()
        self.norm = self.add_authority(NORM)  # A-001
        self.calendar_source = self.add_authority(CALENDAR_TEXT, citation="Resolución de festivos de prueba")  # A-002
        self.write_facts([
            ("H-001", "2026-12-04", "Notificación (viernes)", "documentado"),
            ("H-002", "2026-11-30", "Notificación (lunes)", "documentado"),
            ("H-003", "2026-01-31", "Notificación a final de mes", "documentado"),
            ("H-004", "2026-07-15", "Notificación en julio", "documentado"),
            ("H-005", "2026-12-09", "Inicio de mediación", "documentado"),
            ("H-006", "2026-12-10", "Fin de mediación", "documentado"),
            ("H-007", "2026-12-04 10:00", "Notificación con hora", "documentado"),
            ("H-008", "2026-11-20", "Puesta a disposición", "documentado"),
            ("H-009", "2026-12-22", "Notificación antes de Navidad", "documentado"),
            ("H-010", "2026-12-20", "Notificación tardía", "documentado"),
            ("H-011", "2026-12-04", "Notificación según el cliente", "declarado por el cliente"),
        ])
        self.calendar("cal-2026", [2026])
        self.calendar("cal-2026-2027", [2026, 2027])
        self.service = DeadlineService(self.matter, CLOCK)

    def calendar(self, calendar_id: str, years: list[int]) -> None:
        """
        Write a calendar with the synthetic holidays for some years.

        Args:
            calendar_id (str): Calendar id.
            years (list[int]): Years it covers, for every scope.
        """
        scopes = ["national", "regional:es-md", "local:madrid", "regional:es-ct", "local:barcelona"]
        holidays = []
        for year in years:
            holidays += [
                {"date": f"{year}-12-08", "scope": "national", "name": "Inmaculada", "quote": "8 de diciembre, Inmaculada Concepción"},
                {"date": f"{year}-12-25", "scope": "national", "name": "Navidad", "quote": "25 de diciembre, Natividad del Señor"},
                {"date": f"{year}-01-01", "scope": "national", "name": "Año Nuevo", "quote": "1 de enero, Año Nuevo"},
                {"date": f"{year}-12-03", "scope": "regional:es-ct", "name": "Fiesta regional", "quote": "3 de diciembre, fiesta regional de la residencia"},
            ]
        self.write_json(self.matter.calendars_dir / f"{calendar_id}.json", {
            "schema": 1, "id": calendar_id, "src": "A-002",
            "covers": [{"scope": s, "year": y} for s in scopes for y in years], "holidays": holidays,
        })

    def regime(self, regime_id: str, params: dict, variants: Optional[list] = None, extends: Optional[str] = None) -> None:
        """
        Write a regime file.

        Args:
            regime_id (str): Regime id.
            params (dict): Its sourced parameters.
            variants (Optional[list]): Its alternative readings.
            extends (Optional[str]): Parent regime.
        """
        data: dict[str, Any] = {"schema": 1, "id": regime_id, "title": regime_id, "nature": "administrativo", "params": params}
        if variants:
            data["variants"] = variants
        if extends:
            data["extends"] = extends
        self.write_json(self.matter.regimes_dir / f"{regime_id}.json", data)

    def request(self, request_id: str, regime: str, trigger: str, **extra: Any) -> None:
        """
        Write a request file (seat in Madrid, residence in Barcelona unless overridden).

        Args:
            request_id (str): Request id.
            regime (str): Regime id.
            trigger (str): Triggering fact.
            **extra (Any): Other request keys (calendars, places, filing_channel, events...).
        """
        data = {
            "schema": 1, "id": request_id, "action": f"Actuación {request_id}", "regime": regime, "trigger": trigger,
            "calendars": extra.pop("calendars", ["cal-2026"]),
            "places": extra.pop("places", {"seat": {"regional": "es-md", "local": "madrid"},
                                           "residence": {"regional": "es-ct", "local": "barcelona"}}),
            "filing_channel": extra.pop("filing_channel", "administrative_registry"),
            **extra,
        }
        self.write_json(self.matter.requests_dir / f"{request_id}.json", data)

    def compute(self, regime_params: dict, trigger: str = "H-001", variants: Optional[list] = None, **extra: Any) -> dict:
        """
        Write a regime and a request, and evaluate them without saving a record.

        Args:
            regime_params (dict): The regime's parameters.
            trigger (str): Triggering fact.
            variants (Optional[list]): Alternative readings.
            **extra (Any): Other request keys.

        Returns:
            dict: The evaluation (results, binding, sources, warnings).
        """
        self.regime("r", regime_params, variants)
        self.request("q", "r", trigger, **extra)
        return self.service.evaluate(self.service.load_request("q"))


class EngineRuleTests(DeadlineCase):
    """
    The computation rules, one by one (expected dates worked out by hand).
    """

    def test_business_days_skip_weekends_and_holidays(self) -> None:
        result = self.compute(BUSINESS)
        self.assertEqual(result["binding"]["due_date"], "2026-12-21")
        trace = result["results"][0]["trace"]
        reasons = {t["date"]: t["reason"] for t in trace}
        self.assertIn("festivo", reasons["2026-12-08"])
        self.assertEqual(reasons["2026-12-05"], "no se cuenta: sábado")
        self.assertIn("A-002", result["sources"])

    def test_union_of_residence_and_seat_holidays(self) -> None:
        three = {**BUSINESS, "amount": P(3, "El plazo es de tres días")}
        self.assertEqual(self.compute(three, "H-002")["binding"]["due_date"], "2026-12-04")
        seat_only = {**three, "combine": P("seat_only", "Solo se consideran los festivos de la sede")}
        self.assertEqual(self.compute(seat_only, "H-002")["binding"]["due_date"], "2026-12-03")

    def test_months_missing_day_and_next_business_day(self) -> None:
        result = self.compute(MONTHS, "H-003")
        self.assertEqual(result["binding"]["due_date"], "2026-03-02")  # 28 Feb is a Saturday.

    def test_holiday_sources_are_listed_when_a_holiday_moves_the_end(self) -> None:
        self.write_facts([("H-020", "2026-11-08", "Notificación", "documentado")])
        result = self.compute(MONTHS, "H-020")  # One month → 8 Dec, a holiday.
        self.assertEqual(result["binding"]["due_date"], "2026-12-09")
        self.assertIn("A-002", result["sources"])

    def test_end_in_excluded_period_moves_after_it(self) -> None:
        params = {**MONTHS,
                  "excluded_periods": P([{"from": "08-01", "to": "08-31"}], "Agosto es inhábil"),
                  "effect_on_months": P("end_moves_after_period", "Si el vencimiento cae en agosto, se traslada al primer día siguiente")}
        self.assertEqual(self.compute(params, "H-004")["binding"]["due_date"], "2026-09-01")

    def test_grace_period_applies_only_to_its_channel(self) -> None:
        params = {**BUSINESS, "grace": P({"applies_to": ["court"], "until": "15:00", "business_days_after": 1},
                                          "hasta las quince horas del día hábil siguiente al del vencimiento")}
        court = self.compute(params, filing_channel="court")["binding"]
        self.assertEqual((court["due_date"], court["last_moment_date"], court["last_moment_time"]), ("2026-12-21", "2026-12-22", "15:00"))
        registry = self.compute(params, filing_channel="administrative_registry")["binding"]
        self.assertEqual(registry["last_moment_date"], "2026-12-21")

    def test_uncovered_year_is_refused(self) -> None:
        params = {**BUSINESS, "amount": P(10, "El plazo es de diez días")}
        with self.assertRaises(RulesError) as raised:
            self.compute(params, "H-010")
        self.assertIn("2027", str(raised.exception))
        self.assertEqual(self.compute(params, "H-010", calendars=["cal-2026-2027"])["binding"]["due_date"], "2027-01-05")

    def test_variants_compute_every_reading_and_the_earliest_binds(self) -> None:
        variant = {"id": "b", "note": "lectura alternativa", "params": {"start": P("same_day", "el cómputo puede empezar el mismo día")}}
        result = self.compute({**BUSINESS, "amount": P(3, "El plazo es de tres días")}, "H-002", variants=[variant])
        self.assertEqual(len(result["results"]), 2)
        self.assertEqual(result["binding"]["variant"], "b")
        self.assertEqual(result["binding"]["due_date"], "2026-12-02")

    def test_suspension_days_are_not_counted(self) -> None:
        events = [{"type": "suspension", "from": "H-005", "to": "H-006", "src": "A-001", "quote": "El plazo se suspende mientras dure la mediación"}]
        self.assertEqual(self.compute(BUSINESS, events=events)["binding"]["due_date"], "2026-12-23")

    def test_hours_skip_non_business_days(self) -> None:
        params = {**BUSINESS, "unit": P("hours", "El plazo es de veinticuatro horas"), "amount": P(24, "El plazo es de veinticuatro horas")}
        params.pop("start")
        binding = self.compute(params, "H-007")["binding"]
        self.assertEqual((binding["due_date"], binding["due_time"]), ("2026-12-07", "10:00"))

    def test_hours_trace_counts_whole_days(self) -> None:
        params = {**BUSINESS, "unit": P("hours", "El plazo es de veinticuatro horas"), "amount": P(48, "El plazo es de veinticuatro horas")}
        params.pop("start")
        result = self.compute(params, "H-007")  # Friday 10:00 → 14 h Fri, Mon 7 a whole day, Tue 8 is a holiday.
        reasons = [t["reason"] for t in result["results"][0]["trace"] if t["counted"]]
        self.assertIn("14 h hábiles", reasons)
        self.assertIn("24 h hábiles", reasons)
        self.assertEqual((result["binding"]["due_date"], result["binding"]["due_time"]), ("2026-12-09", "10:00"))

    def test_month_suspensions_reached_by_an_earlier_extension_also_count(self) -> None:
        self.write_facts([
            ("H-030", "2026-03-01", "Notificación", "documentado"),
            ("H-031", "2026-03-20", "Inicio mediación 1", "documentado"), ("H-032", "2026-03-29", "Fin mediación 1", "documentado"),
            ("H-033", "2026-04-05", "Inicio mediación 2", "documentado"), ("H-034", "2026-04-08", "Fin mediación 2", "documentado"),
        ])
        quote = "El plazo se suspende mientras dure la mediación"
        events = [{"type": "suspension", "from": "H-031", "to": "H-032", "src": "A-001", "quote": quote},
                  {"type": "suspension", "from": "H-033", "to": "H-034", "src": "A-001", "quote": quote}]
        # 1 month → 04-01; +10 days of the first suspension → 04-11, which reaches the second (+4) → 04-15.
        self.assertEqual(self.compute(MONTHS, "H-030", events=events)["binding"]["due_date"], "2026-04-15")

    def test_deemed_notification(self) -> None:
        params = {**BUSINESS, "trigger_effective": P({"deemed_after_calendar_days": 10}, "se entiende practicada a los diez días naturales")}
        result = self.compute(params, "H-008")["binding"]
        self.assertEqual((result["effective_trigger"], result["due_date"]), ("2026-11-30", "2026-12-16"))

    def test_periods_that_wrap_the_new_year(self) -> None:
        params = {**BUSINESS, "amount": P(3, "El plazo es de tres días"), "holiday_scopes": P(["national"], "Son inhábiles los festivos nacionales"),
                  "combine": P("seat_only", "Solo se consideran los festivos de la sede"),
                  "excluded_periods": P([{"from": "12-24", "to": "01-06"}], "Del 24 de diciembre al 6 de enero es inhábil")}
        self.assertEqual(self.compute(params, "H-009", calendars=["cal-2026-2027"])["binding"]["due_date"], "2027-01-08")

    def test_target_date_keeps_a_margin(self) -> None:
        self.assertEqual(self.compute(BUSINESS, target_margin_business_days=3)["binding"]["target_date"], "2026-12-16")

    def test_invariants_due_is_business_day_and_monotonic(self) -> None:
        weekend_or_holiday = {dt.date(2026, 12, 8), dt.date(2026, 12, 25), dt.date(2027, 1, 1), dt.date(2026, 12, 3)}
        for trigger in ("H-001", "H-002", "H-008"):
            previous = None
            for amount in range(1, 26):
                params = {**BUSINESS, "amount": P(amount, "El plazo es de diez días")}
                due = dt.date.fromisoformat(self.compute(params, trigger, calendars=["cal-2026-2027"])["binding"]["due_date"])
                self.assertLess(due.weekday(), 5)
                self.assertNotIn(due, weekend_or_holiday)
                if previous:
                    self.assertGreater(due, previous)
                previous = due


class SourcingTests(DeadlineCase):
    """
    Nothing is computed from rules that the registry does not back.
    """

    def test_a_quote_that_is_not_in_the_source_blocks_the_computation(self) -> None:
        params = {**BUSINESS, "amount": P(15, "El plazo es de quince días")}
        with self.assertRaises(RulesError) as raised:
            self.compute(params)
        self.assertIn("quote not found in A-001", str(raised.exception))

    def test_unusable_authorities_block_the_computation(self) -> None:
        derogated = self.add_authority("Norma derogada: el plazo es de diez días.", state="derogated")
        metadata_only = self.add_authority("Ficha sin texto: el plazo es de diez días.", verification="metadata_only")
        for entry in (derogated, metadata_only):
            params = {**BUSINESS, "amount": P(10, "el plazo es de diez días", src=entry.id)}
            with self.assertRaises(RulesError):
                self.compute(params)
        params = {**BUSINESS, "amount": P(10, "El plazo es de diez días", src="A-099")}
        with self.assertRaises(RulesError):
            self.compute(params)

    def test_holidays_need_their_own_quotes(self) -> None:
        self.write_json(self.matter.calendars_dir / "bad.json", {
            "schema": 1, "id": "bad", "src": "A-002", "covers": [{"scope": "national", "year": 2026}],
            "holidays": [{"date": "2026-12-09", "scope": "national", "name": "Inventado", "quote": "9 de diciembre, fiesta inventada"}],
        })
        with self.assertRaises(RulesError):
            self.compute(BUSINESS, calendars=["bad"])

    def test_schema_errors(self) -> None:
        with self.assertRaises(RulesError):
            self.compute({**BUSINESS, "amont": P(1, "x")})  # Typo.
        with self.assertRaises(RulesError):
            self.compute({k: v for k, v in BUSINESS.items() if k != "non_business_weekdays"})  # Incomplete.
        with self.assertRaises(RulesError):
            self.compute({**BUSINESS, "non_business_weekdays": P([7], "Son inhábiles los sábados y los domingos")})
        calendar_days = {
            "unit": P("calendar_days", "El plazo es de diez días"), "amount": P(10, "El plazo es de diez días"),
            "start": BUSINESS["start"], "end_if_non_business": P("none", "El plazo es de diez días"),
            "holiday_scopes": P(["national"], "Son inhábiles los festivos nacionales"),
        }
        with self.assertRaises(RulesError):  # holiday_scopes without combine
            self.compute(calendar_days)

    def test_impossible_fact_dates_are_reported_by_fact(self) -> None:
        self.write_facts([("H-001", "2026-02-30", "Fecha imposible", "documentado")])
        with self.assertRaises(RulesError) as raised:
            self.compute(BUSINESS)
        self.assertIn("H-001", str(raised.exception))
        self.write_facts([("H-001", "2026-12-04 25:00", "Hora imposible", "documentado")])
        with self.assertRaises(RulesError):
            self.compute(BUSINESS)

    def test_extends_and_loops(self) -> None:
        self.regime("base", BUSINESS)
        self.regime("hija", {"amount": P(3, "El plazo es de tres días")}, extends="base")
        self.request("q2", "hija", "H-002")
        self.assertEqual(self.service.evaluate(self.service.load_request("q2"))["binding"]["due_date"], "2026-12-04")
        self.regime("a", BUSINESS, extends="b")
        self.regime("b", BUSINESS, extends="a")
        with self.assertRaises(RulesError):
            self.service.regimes.load("a")


class ServiceTests(DeadlineCase):
    """
    Records, status changes, rechecks and ``DEADLINES.md``.
    """

    def test_compute_record_status_and_rendering(self) -> None:
        self.regime("r", BUSINESS)
        self.request("q", "r", "H-011")
        record, created = self.service.compute("q")
        self.assertTrue(created)
        self.assertEqual((record["id"], record["status"]), ("P-001", "propuesto"))
        self.assertTrue(any("declarado por el cliente" in w for w in record["warnings"]))
        markdown = self.matter.deadlines_md.read_text(encoding="utf-8")
        self.assertIn("| P-001 | propuesto | Actuación q |", markdown)

        with self.assertRaises(RulesError):
            self.service.set_status("P-001", "confirmado", None)
        self.service.set_status("P-001", "confirmado", "D-002")

        again, created = self.service.compute("q")
        self.assertFalse(created)
        self.assertEqual(again["status"], "confirmado")  # Same result: it stays confirmed.

        self.regime("r", {**BUSINESS, "amount": P(3, "El plazo es de tres días")})
        report = self.service.recheck()
        self.assertTrue(report[0]["changed"])
        changed, _ = self.service.compute("q")
        self.assertEqual(changed["status"], "propuesto")
        self.assertIn("cambió desde la confirmación", changed["warnings"][0])

    def test_open_deadlines_with_unreadable_dates_are_never_hidden(self) -> None:
        from legal_agents.deadlines.store import upcoming

        records = [
            {"id": "P-001", "status": "propuesto", "binding": {"last_moment_date": "2026-11-30"}},
            {"id": "P-002", "status": "confirmado", "binding": {"last_moment_date": None}},
            {"id": "P-003", "status": "propuesto", "binding": {"last_moment_date": "no es una fecha"}},
            {"id": "P-004", "status": "cumplido", "binding": {"last_moment_date": None}},
        ]
        rows = upcoming(records, dt.date(2026, 11, 25), 15)
        self.assertEqual([r["id"] for r in rows], ["P-002", "P-003", "P-001"])
        self.assertIsNone(rows[0]["days_left"])




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
