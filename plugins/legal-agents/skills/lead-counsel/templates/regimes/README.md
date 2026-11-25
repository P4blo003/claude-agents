# Plantillas de régimen de plazos

Estas plantillas **no traen valores**: solo la estructura y las disposiciones que hay que verificar. deadline-clerk copia la que corresponde a `deadlines/regimes/<id>.json` y rellena cada parámetro con:

- `value`: el valor que dice la norma,
- `src`: el `A-` registrado (por legal-researcher) que lo establece, en la versión vigente,
- `quote`: el texto literal de esa norma que lo dice (se comprueba contra el snapshot).

Hay que borrar los parámetros que no se usen. `legal-deadline regime validate` rechaza un régimen al que le falte algo, que tenga una cita que no aparece en la fuente o que se apoye en una autoridad derogada.

Además de los regímenes hay dos esqueletos más:

- `calendar.json` → `deadlines/calendars/<id>.json`: festivos por ámbito, cada uno con su cita literal de la resolución o del boletín oficial. `covers` dice para qué ámbitos y años está completo el calendario.
- `request.json` → `deadlines/requests/<id>.json`: la solicitud de cálculo (actuación, régimen, hecho desencadenante `H-`, calendarios, sede y residencia, canal de presentación, suspensiones y margen de seguridad). La fecha del hecho se lee de `facts/FACTS.md`, nunca de la solicitud.

| Plantilla | Para | Disposiciones a verificar (siempre en la versión vigente) |
|---|---|---|
| `administrativo.json` | Procedimiento administrativo común | Ley 39/2015: arts. 30 (cómputo), 31 (registros electrónicos), 43 (notificación electrónica no accedida); calendario de días inhábiles de la AGE o de la comunidad autónoma |
| `judicial-civil.json` | Plazos procesales civiles | LEC: arts. 130–136 (días y horas hábiles, cómputo, presentación de escritos) y 151 (actos de comunicación telemáticos); LOPJ: arts. 182–185 (días inhábiles, incluido lo que haya cambiado la LO 1/2025) |
| `contencioso-administrativo.json` | Jurisdicción contencioso-administrativa | LJCA: art. 128 y concordantes; LEC como supletoria |
| `social.json` | Jurisdicción social | LRJS: arts. 43 y 45; plazos de caducidad sustantivos del ET cuando apliquen |
| `tributario.json` | Procedimientos tributarios | LGT y su normativa de desarrollo; Ley 39/2015 como supletoria |
| `civil-sustantivo.json` | Plazos civiles (prescripción, caducidad, contractuales) | Código Civil: art. 5 (cómputo); la norma que fije cada plazo; derecho foral si aplica (vecindad civil) |

## Significado de cada parámetro

| Parámetro | Valores |
|---|---|
| `unit` | `business_days` · `calendar_days` · `months` · `years` · `hours` |
| `amount` | entero positivo |
| `start` | `next_day` (se empieza a contar el día siguiente al hecho) · `same_day` |
| `trigger_effective` | `"as_is"` · `{"deemed_after_calendar_days": N}` (notificación que se tiene por practicada a los N días naturales) |
| `non_business_weekdays` | lista de días de la semana inhábiles, 0 = lunes … 6 = domingo |
| `holiday_scopes` | lista con `national`, `regional`, `local` |
| `combine` | `union` (inhábil si lo es en la residencia **o** en la sede) · `seat_only` (solo la sede) |
| `excluded_periods` | lista de `{"from": "MM-DD", "to": "MM-DD"}` (admite periodos que cruzan el año, p. ej. `12-24` a `01-06`) |
| `calendar_days_skip_excluded` | `true` si los periodos excluidos tampoco cuentan en plazos de días naturales |
| `effect_on_months` | `none` · `end_moves_after_period` · `period_not_counted` |
| `month_anchor` | `same_day_number` (de fecha a fecha) · `previous_day` |
| `missing_day` | `last_day_of_month` · `first_day_next_month` |
| `end_if_non_business` | `next_business_day` · `none` |
| `end_time` | `HH:MM` (hora límite del último día, si la norma la fija) |
| `grace` | `{"applies_to": ["court"], "until": "HH:MM", "business_days_after": N}` (p. ej. presentación hasta cierta hora del día hábil siguiente) |

Si la norma admite dos lecturas razonables, se añade una entrada en `variants` con los parámetros que cambian y una `note`. La calculadora calcula todas y manda la fecha más temprana.
