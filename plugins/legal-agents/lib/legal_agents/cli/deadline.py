"""``legal-deadline``: compute deadlines from sourced regimes and calendars.

  regime validate    check a regime file and every quote behind it
  calendar validate  check a holiday calendar and every quote behind it
  compute            compute (or recompute) the deadline of a request → P-NNN, DEADLINES.md
  explain            day-by-day trace of a deadline
  recheck            recompute open deadlines with the current rules and report differences
  render             regenerate DEADLINES.md
  upcoming           open deadlines that are overdue or within the horizon
  set-status         propuesto | confirmado (needs --decision D-NNN) | cumplido | vencido | cancelado

Exit codes: 0 ok · 1 recheck found differences · 2 usage · 3 workspace · 6 rules not backed by sources
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
from typing import Any, Optional

# Internal:
from .. import TOOL_VERSION
from ..clock import Clock, SystemClock, today
from ..deadlines.calendar import load_calendar
from ..deadlines.service import DeadlineService
from ..deadlines.store import STATUSES, DeadlineStore, upcoming
from ..errors import EXIT_CHECK_FAILED, EXIT_OK, RulesError
from ..matter.setup import write_index
from ..workspace import Workspace
from .common import Parser, add_json, add_matter, emit, open_matter, run, table




# ==============================
# CLASSES
# ==============================

class DeadlineCli:
    """
    The ``legal-deadline`` subcommands. Each method takes the parsed arguments and returns an exit code.

    Args:
        clock (Optional[Clock]): Source of the current time (default: the system clock).
    """

    def __init__(self, clock: Optional[Clock]) -> None:
        self.clock = clock or SystemClock()

    def _service(self, slug: str) -> DeadlineService:
        """
        Build the deadline service of a matter.

        Args:
            slug (str): The matter's folder name.

        Returns:
            DeadlineService: The service.
        """
        _, matter = open_matter(slug)
        return DeadlineService(matter, self.clock)

    def regime(self, args: argparse.Namespace) -> int:
        """Validate a regime and every quote behind it; exit 6 if it is not usable."""
        service = self._service(args.matter)
        regime = service.regimes.load(args.id)
        errors, warnings = service.check_regime(regime)
        emit({"id": regime.id, "chain": regime.chain, "errors": errors, "warnings": warnings}, args.json,
             lambda d: "\n".join([f"regime {d['id']} ({' → '.join(d['chain'])})"] + [f"error: {e}" for e in d["errors"]]
                                 + [f"warning: {w}" for w in d["warnings"]] + ["ok" if not d["errors"] else "NOT usable"]))
        return EXIT_OK if not errors else RulesError.exit_code

    def calendar(self, args: argparse.Namespace) -> int:
        """Validate a holiday calendar and every quote behind it; exit 6 if it is not usable."""
        service = self._service(args.matter)
        cal = load_calendar(service.matter.calendars_dir, args.id)
        errors, warnings = service.check_calendar(cal)
        covers = sorted(f"{s} {y}" for s, y in cal.covers)
        emit({"id": cal.id, "covers": covers, "holidays": len(cal.holidays), "errors": errors, "warnings": warnings}, args.json,
             lambda d: "\n".join([f"calendar {d['id']}: {d['holidays']} holidays, covers {', '.join(d['covers'])}"]
                                 + [f"error: {e}" for e in d["errors"]] + [f"warning: {w}" for w in d["warnings"]]
                                 + ["ok" if not d["errors"] else "NOT usable"]))
        return EXIT_OK if not errors else RulesError.exit_code

    def compute(self, args: argparse.Namespace) -> int:
        """Compute (or recompute) the deadline of a request, then refresh ``DEADLINES.md`` and ``INDEX.md``."""
        record, created = self._service(args.matter).compute(args.request)
        write_index(Workspace.require())
        emit(record, args.json, lambda r: ("nuevo " if created else "recalculado ") + _render_record(r))
        return EXIT_OK

    def explain(self, args: argparse.Namespace) -> int:
        """Print the day-by-day trace of a deadline, for every reading."""
        _, matter = open_matter(args.matter)
        record = DeadlineStore(matter).get(args.deadline)

        def render(r: dict[str, Any]) -> str:
            out = [_render_record(r), ""]
            for result in r["results"]:
                out.append(f"— lectura {result['variant'] or 'principal'} —")
                out += [f"  nota: {n}" for n in result.get("notes", []) if n]
                for step in result["trace"]:
                    mark = f"{step['n']:>3}" if step["counted"] and step["n"] else ("  ✓" if step["counted"] else "  ·")
                    src = f" [{', '.join(step['src'])}]" if step["src"] else ""
                    out.append(f"  {step['date']} {mark} {step['reason']}{src}")
            return "\n".join(out)

        emit(record, args.json, render)
        return EXIT_OK

    def recheck(self, args: argparse.Namespace) -> int:
        """Recompute open deadlines with the current rules; exit 1 if any changed or failed."""
        workspace = Workspace.require()
        slugs = [m.slug for m in workspace.matters()] if args.all_matters else [args.matter]
        report = []
        for slug in slugs:
            for entry in self._service(slug).recheck():
                report.append({"matter": slug, **entry})

        def render(rows: list[dict[str, Any]]) -> str:
            lines = []
            for r in rows:
                if r["error"]:
                    lines.append(f"{r['matter']} {r['id']}: ERROR — {r['error']}")
                elif r["changed"]:
                    lines.append(f"{r['matter']} {r['id']}: CHANGED — {r['old'].get('last_moment_date')} → {r['new'].get('last_moment_date')}")
                else:
                    lines.append(f"{r['matter']} {r['id']}: unchanged ({r['new'].get('last_moment_date')})")
            return "\n".join(lines) or "no open deadlines"

        emit(report, args.json, render)
        return EXIT_CHECK_FAILED if any(r["changed"] or r["error"] for r in report) else EXIT_OK

    def render(self, args: argparse.Namespace) -> int:
        """Regenerate ``DEADLINES.md``."""
        service = self._service(args.matter)
        service.render()
        print(f"written {service.matter.relative(service.matter.deadlines_md)}")
        return EXIT_OK

    def upcoming(self, args: argparse.Namespace) -> int:
        """List open deadlines that are overdue or within the horizon, in one matter or all."""
        workspace = Workspace.require()
        horizon = args.horizon if args.horizon is not None else workspace.config().deadline_horizon_days
        matters = [workspace.matter(args.matter)] if args.matter else workspace.matters()
        rows = []
        for matter in matters:
            records, _ = DeadlineStore(matter).all_lenient()
            rows += [{"matter": matter.slug, **r} for r in upcoming(records, today(self.clock, matter.settings().timezone), horizon)]
        rows.sort(key=lambda r: (r["days_left"] is not None, r["days_left"] or 0))  # Unreadable dates first.
        emit(rows, args.json, lambda rs: table(
            [[r["matter"], r["id"], "?" if r["days_left"] is None else str(r["days_left"]), r["last_moment"],
              r["target_date"] or "—", r["status"], r["action"][:60]] for r in rs],
            ["matter", "id", "days", "last moment", "target", "status", "action"],
        ) if rs else f"no open deadlines within {horizon} days")
        return EXIT_OK

    def set_status(self, args: argparse.Namespace) -> int:
        """Change the status of a deadline (confirming needs the client's decision), then refresh ``INDEX.md``."""
        record = self._service(args.matter).set_status(args.deadline, args.status, args.decision)
        write_index(Workspace.require())
        print(f"{record['id']}: {record['status']}" + (f" ({record['decision']})" if record.get("decision") else ""))
        return EXIT_OK




# ==============================
# FUNCTIONS
# ==============================

def _render_record(record: dict[str, Any]) -> str:
    """
    Summarize a deadline record for people.

    Args:
        record (dict[str, Any]): The record.

    Returns:
        str: Trigger, due date, last moment, target date, readings, sources and warnings.
    """
    binding = record["binding"]
    lines = [
        f"{record['id']} ({record['status']}): {record['action']}",
        f"dies a quo: {record['trigger']['date']} ({record['trigger']['fact']}, {record['trigger']['fact_status']})",
        f"vence: {binding['due_date']} {binding.get('due_time') or ''}".rstrip(),
        f"último momento: {binding['last_moment_date']} {binding.get('last_moment_time') or ''} {binding.get('timezone') or ''}".rstrip(),
    ]
    if binding.get("target_date"):
        lines.append(f"fecha objetivo: {binding['target_date']}")
    if len(record["results"]) > 1:
        for result in record["results"]:
            lines.append(f"  lectura {result['variant'] or 'principal'}: último momento {result['last_moment_date']} {result.get('last_moment_time') or ''}".rstrip())
    lines.append("fuentes: " + ", ".join(record["sources"]))
    lines += [f"aviso: {w}" for w in record.get("warnings", [])]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """
    Build the ``legal-deadline`` argument parser.

    Returns:
        argparse.ArgumentParser: The parser with every subcommand.
    """
    parser = Parser(prog="legal-deadline", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"legal-deadline {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("regime", "calendar"):
        p = sub.add_parser(name, help=f"{name} files")
        inner = p.add_subparsers(dest="action", required=True)
        v = inner.add_parser("validate")
        add_matter(v)
        v.add_argument("id")
        add_json(v)

    p = sub.add_parser("compute")
    add_matter(p)
    p.add_argument("--request", required=True, help="request id (deadlines/requests/<id>.json)")
    add_json(p)

    p = sub.add_parser("explain")
    add_matter(p)
    p.add_argument("deadline", help="P-NNN")
    add_json(p)

    p = sub.add_parser("recheck")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--matter", metavar="SLUG")
    group.add_argument("--all-matters", action="store_true")
    add_json(p)

    p = sub.add_parser("render")
    add_matter(p)

    p = sub.add_parser("upcoming")
    add_matter(p, required=False)
    p.add_argument("--horizon", type=int, help="days (default: deadline_horizon_days in workspace.json)")
    add_json(p)

    p = sub.add_parser("set-status")
    add_matter(p)
    p.add_argument("deadline")
    p.add_argument("status", choices=STATUSES)
    p.add_argument("--decision", help="D-NNN, required to confirm")
    return parser


def main(argv: list[str], clock: Optional[Clock] = None) -> int:
    """
    Run ``legal-deadline``.

    Args:
        argv (list[str]): Command-line arguments (without the program name).
        clock (Optional[Clock]): Clock to use (for tests).

    Returns:
        int: The exit code.
    """
    args = build_parser().parse_args(argv)
    cli = DeadlineCli(clock)
    handler = getattr(cli, args.command.replace("-", "_"))
    return run(lambda: handler(args))
