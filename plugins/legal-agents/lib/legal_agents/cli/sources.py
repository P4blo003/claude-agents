"""``legal-sources``: search, read, register and verify official legal sources.

Read-only:   search, show-norm, index, show-block, changes, sumario, eu-versions, fetch,
             list, show, quote-check, cite-check, verify (without --record)
Writing:     register, verify --record, supersede

Exit codes: 0 ok · 1 check found problems · 2 usage · 3 workspace/registry · 4 source · 5 privacy refusal
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Any, Optional

# Internal:
from .. import TOOL_VERSION
from ..authorities import AuthorityService
from ..citations import CitationChecker
from ..clock import Clock, SystemClock, today
from ..errors import EXIT_CHECK_FAILED, EXIT_OK, EXIT_SOURCE, RegistryError, SourceError
from ..registry.model import CHANGE_STATES, Authority
from ..registry.store import AuthorityStore
from ..sources.base import Locator
from ..sources.boe import BoeAdapter, BoeApi, flatten_metadata, iter_sumario_items, norm_states, posterior_refs
from ..sources.catalog import default_catalog
from ..sources.cellar import CellarApi, split_celex
from ..sources.hosts import HostPolicy
from ..sources.htmltext import html_title, html_to_text
from ..sources.http import HttpClient, default_client, require_ok
from ..sources.normalize import quote_in_text
from ..sources.pdf import pdf_to_text
from ..workspace import DEFAULT_ALLOWED_HOSTS, Workspace
from .common import Parser, add_json, add_matter, emit, guard_outgoing, open_matter, run, table




# ==============================
# CONSTANTS
# ==============================

# ``register`` kinds on the command line → registry kinds.
REGISTER_KINDS = {
    "boe-block": "boe_block",
    "boe-norm": "boe_norm",
    "boe-diario": "boe_diario",
    "celex": "eu_celex",
    "tc": "tc",
    "web": "web",
    "file": "file",
}
DEFAULT_FETCH_CHARS = 20000

# Subcommand → method of ``SourcesCli``.
COMMANDS = {
    "search": "search", "show-norm": "show_norm", "index": "index", "show-block": "show_block",
    "changes": "changes", "sumario": "sumario", "eu-versions": "eu_versions", "fetch": "fetch",
    "register": "register", "list": "list", "show": "show", "quote-check": "quote_check",
    "cite-check": "cite_check", "verify": "verify", "supersede": "supersede",
}




# ==============================
# CLASSES
# ==============================

class SourcesCli:
    """
    The ``legal-sources`` subcommands. Each method takes the parsed arguments and returns an exit code.

    Args:
        http (Optional[HttpClient]): HTTP client (default: built on first use).
        clock (Optional[Clock]): Source of the current time (default: the system clock).
    """

    def __init__(self, http: Optional[HttpClient], clock: Optional[Clock]) -> None:
        self._http = http
        self.clock = clock or SystemClock()

    @property
    def http(self) -> HttpClient:
        """HttpClient: The HTTP client, built on first use."""
        if self._http is None:
            self._http = default_client()
        return self._http

    # -- read-only commands ------------------------------------------------------
    def search(self, args: argparse.Namespace) -> int:
        """Search BOE consolidated legislation (the search text passes the privacy check first)."""
        guard_outgoing([args.text, args.numero], Workspace.locate())
        rows = BoeAdapter(self.http).search(args.text, args.numero, args.ambito, max(1, min(args.limit, 50)))
        emit(rows, args.json, lambda rs: table(
            [[r.get("identificador", ""), r.get("estado_consolidacion", ""), r.get("titulo", "")[:110]] for r in rs],
            ["id", "consolidación", "título"],
        ) if rs else "no results")
        return EXIT_OK

    def show_norm(self, args: argparse.Namespace) -> int:
        """Show the metadata, later references and states of a BOE norm at a date."""
        api = BoeApi(self.http)
        meta = flatten_metadata(api.metadata(args.id))
        meta["posterior_refs"] = posterior_refs(api.analysis(args.id))
        as_of = _date(args.as_of, "--as-of") if args.as_of else today(self.clock)
        try:
            states, warnings = norm_states(meta, as_of)
        except SourceError as exc:
            states, warnings = ["derogated"], [str(exc)]
        data = {"metadata": meta, "as_of": as_of.isoformat(), "states": states, "warnings": warnings}
        emit(data, args.json, lambda d: "\n".join(
            [f"{k}: {v}" for k, v in d["metadata"].items() if k != "posterior_refs"]
            + [f"later references: {len(d['metadata']['posterior_refs'])} (see `changes`)"]
            + [f"state: {s}" for s in d["states"]] + [f"warning: {w}" for w in d["warnings"]]
        ))
        return EXIT_OK

    def index(self, args: argparse.Namespace) -> int:
        """List the blocks (articles, provisions) of a BOE consolidated norm."""
        blocks = BoeApi(self.http).index(args.id)
        emit(blocks, args.json, lambda bs: table(
            [[b.get("id", ""), b.get("fecha_actualizacion", ""), b.get("titulo", "")] for b in bs],
            ["block", "updated", "title"],
        ))
        return EXIT_OK

    def show_block(self, args: argparse.Namespace) -> int:
        """Show every version of a block, marking the one in force on ``--as-of``, and its text."""
        as_of = _date(args.as_of, "--as-of") if args.as_of else today(self.clock)
        data = BoeAdapter(self.http).block_versions(args.id, args.block, as_of, today(self.clock))

        def render(d: dict[str, Any]) -> str:
            lines = [f"{d['id']} {d['block']} — {d['titulo']}", f"as of {d['as_of']}:"]
            for v in d["versions"]:
                mark = "*" if v["selected"] else " "
                lines.append(f" {mark} {v['id_norma']}  published {v['fecha_publicacion']}  in force from {v['fecha_vigencia']}")
            for v in d["later_versions"]:
                lines.append(f"   later: {v['id_norma']} from {v['fecha_vigencia']}{' (PENDING)' if v['pending'] else ''}")
            lines += ["", d["text"] or "(no version in force on that date)"]
            return "\n".join(lines)

        emit(data, args.json, render)
        return EXIT_OK

    def changes(self, args: argparse.Namespace) -> int:
        """List the later norms that modify or derogate a BOE norm."""
        refs = posterior_refs(BoeApi(self.http).analysis(args.id))
        emit(refs, args.json, lambda rs: table(
            [[r["relacion"], r["id_norma"], r["texto"][:100]] for r in rs], ["relation", "by", "what"],
        ) if rs else "no later references")
        return EXIT_OK

    def sumario(self, args: argparse.Namespace) -> int:
        """List the items published in the BOE on a day."""
        day = _date(args.date, "date")
        items = [
            {"id": i.get("identificador"), "titulo": i.get("titulo")}
            for i in iter_sumario_items(BoeApi(self.http).sumario(day))
        ]
        emit(items, args.json, lambda its: "\n".join(f"{i['id']}  {i['titulo']}" for i in its) or "nothing published")
        return EXIT_OK

    def eu_versions(self, args: argparse.Namespace) -> int:
        """Show the in-force status and the consolidated versions of an EU act."""
        base, _ = split_celex(args.celex)
        api = CellarApi(self.http)
        data = {"celex": base, "status": api.status(base),
                "consolidated_versions": [{"celex": c, "date": d} for c, d in api.consolidated_versions(base)]}
        emit(data, args.json, lambda d: "\n".join(
            [f"{d['celex']}"] + [f"{k}: {', '.join(v)}" for k, v in d["status"].items()]
            + [f"consolidated: {v['celex']} ({v['date']})" for v in d["consolidated_versions"]]
        ))
        return EXIT_OK

    def fetch(self, args: argparse.Namespace) -> int:
        """Read an official page or PDF on an allowlisted host (the URL passes the privacy check first)."""
        workspace = Workspace.locate()
        hosts = workspace.config().allowed_hosts if workspace else DEFAULT_ALLOWED_HOSTS
        guard_outgoing([args.url], workspace)
        policy = HostPolicy(hosts)
        response = require_ok(self.http.get(policy.require(args.url), {"Accept-Language": "es"}), f"page {args.url}")
        policy.require(response.url)
        if response.content_type == "application/pdf" or response.body[:5] == b"%PDF-":
            title, text = "", pdf_to_text(response.body) or "(no text extracted: pdftotext is not installed or failed)"
        else:
            html = response.text()
            title, text = html_title(html), html_to_text(html)
        truncated = len(text) > args.max_chars
        data = {"url": response.url, "title": title, "truncated": truncated, "text": text[: args.max_chars]}
        emit(data, args.json, lambda d: "\n".join(
            [f"{d['url']}", d["title"], ""] + [d["text"]] + (["", "[truncated: use --max-chars]"] if d["truncated"] else [])
        ))
        return EXIT_OK

    # -- registry commands -----------------------------------------------------------
    def _service(self, slug: str) -> tuple[Workspace, AuthorityService, AuthorityStore]:
        """
        Build the registry service of a matter.

        Args:
            slug (str): The matter's folder name.

        Returns:
            tuple[Workspace, AuthorityService, AuthorityStore]: The workspace, the service and the store.
        """
        workspace, matter = open_matter(slug)
        store = AuthorityStore(matter)
        catalog = default_catalog(self.http, matter, workspace.config().allowed_hosts)
        return workspace, AuthorityService(store, catalog, self.clock), store

    def register(self, args: argparse.Namespace) -> int:
        """Register an authority, building the entry from the official response."""
        kind = REGISTER_KINDS[args.kind]
        workspace, service, _ = self._service(args.matter)
        if kind == "web":
            if not args.url:
                raise RegistryError("register web needs --url")
            guard_outgoing([args.url], workspace)
            locator = Locator(kind="web", id=args.url, citation=args.citation, verification=args.verification)
        elif kind == "file":
            locator = Locator(kind="file", path=args.path, origin_url=args.origin_url, citation=args.citation)
        else:
            if not args.id:
                raise RegistryError(f"register {args.kind} needs --id")
            if args.citation:
                raise RegistryError("--citation is only for web and file entries: official citations come from the source")
            locator = Locator(kind=kind, id=args.id.strip(), block=args.block)
        result = service.register(locator, args.as_of, args.as_of_reason, args.pinpoint, args.registered_by)
        data = dict(_summary(result.authority), created=result.created)
        emit(data, args.json, lambda d: "\n".join(
            [f"{'registered' if d['created'] else 'already registered'}: {d['id']} — {d['citation']}",
             f"version in force on {d['as_of']}: {d['version']} (from {d['in_force_from']}) · verification: {d['verification']} · state: {d['state']}"]
            + [f"later version: {v['id_norma']} from {v['fecha_vigencia']}{' (PENDING)' if v.get('pending') else ''}" for v in d["later_versions"]]
            + [f"warning: {w}" for w in d["warnings"]]
        ))
        return EXIT_OK

    def list(self, args: argparse.Namespace) -> int:
        """List the authorities of a matter."""
        _, matter = open_matter(args.matter)
        entries = [_summary(e) for e in AuthorityStore(matter).all()]
        emit(entries, args.json, lambda es: table(
            [[e["id"], e["status"].replace("superseded_by:", "→"), e["kind"], e["as_of"], e["verification"],
              e["state"], e["checked"][:10], (e["citation"] + (f" [{e['pinpoint']}]" if e["pinpoint"] else ""))[:80]] for e in es],
            ["id", "status", "kind", "as_of", "verification", "state", "checked", "citation"],
        ) if es else "no authorities registered")
        return EXIT_OK

    def show(self, args: argparse.Namespace) -> int:
        """Show one authority entry, optionally with its snapshot text."""
        _, matter = open_matter(args.matter)
        store = AuthorityStore(matter)
        entry = store.get(args.authority)
        data = entry.to_dict()
        if args.text:
            data["text"] = store.snapshot_text(entry)
        emit(data, args.json)
        return EXIT_OK

    def quote_check(self, args: argparse.Namespace) -> int:
        """Exit 0 if the quote appears literally in the authority's snapshot, 1 otherwise."""
        _, matter = open_matter(args.matter)
        store = AuthorityStore(matter)
        entry = store.get(args.authority)
        found = quote_in_text(args.quote, store.snapshot_text(entry))
        sys.stdout.write(("found" if found else "NOT FOUND") + f" in {entry.id} ({entry.citation})\n")
        return EXIT_OK if found else EXIT_CHECK_FAILED

    def cite_check(self, args: argparse.Namespace) -> int:
        """Check the citations of memos and drafts; exit 1 on errors (or on warnings with --strict)."""
        workspace, matter = open_matter(args.matter)
        checker = CitationChecker(matter, AuthorityStore(matter), workspace.config(), self.clock.now())
        paths = [_matter_file(matter.path, f) for f in args.files] if args.files else checker.current_files()
        report = []
        for path in paths:
            for finding in checker.check_file(path):
                report.append({"file": matter.relative(path), "line": finding.line, "level": finding.level, "message": finding.message})
        errors = sum(1 for r in report if r["level"] == "error")
        warnings = len(report) - errors
        emit({"files": [matter.relative(p) for p in paths], "findings": report, "errors": errors, "warnings": warnings},
             args.json, lambda d: "\n".join(
                 [f"{r['file']}:{r['line']}: {r['level']}: {r['message']}" for r in d["findings"]]
                 + [f"{len(d['files'])} file(s): {d['errors']} error(s), {d['warnings']} warning(s)"]))
        failed = errors > 0 or (args.strict and warnings > 0)
        return EXIT_CHECK_FAILED if failed else EXIT_OK

    def verify(self, args: argparse.Namespace) -> int:
        """Re-check authorities against their sources; exit 1 on changes, 4 on unreachable sources."""
        workspace = Workspace.require()
        slugs = [m.slug for m in workspace.matters()] if args.all_matters else [args.matter]
        results = []
        for slug in slugs:
            _, service, store = self._service(slug)
            entries = [store.get(a) for a in args.authorities] if args.authorities else [e for e in store.all() if e.is_active]
            for entry in entries:
                outcome = service.verify(entry, record=args.record)
                results.append({"matter": slug, "id": entry.id, "citation": entry.citation, "state": outcome.state, "details": outcome.details})
        emit(results, args.json, lambda rs: "\n".join(
            f"{r['matter']} {r['id']}: {r['state']} — {r['citation'][:70]}" + "".join(f"\n    {d}" for d in r["details"])
            for r in rs) or "no authorities to verify")
        if any(r["state"] in CHANGE_STATES for r in results):
            return EXIT_CHECK_FAILED
        if any(r["state"] == "unreachable" for r in results):
            return EXIT_SOURCE
        return EXIT_OK

    def supersede(self, args: argparse.Namespace) -> int:
        """Mark an authority as replaced by a newer entry."""
        _, matter = open_matter(args.matter)
        old = AuthorityStore(matter).supersede(args.old, args.new)
        sys.stdout.write(f"{old.id} is now {old.status}\n")
        return EXIT_OK




# ==============================
# FUNCTIONS
# ==============================

def _date(value: Optional[str], name: str) -> dt.date:
    """
    Parse a date argument.

    Args:
        value (Optional[str]): The argument (``YYYY-MM-DD``).
        name (str): Its name, for error messages.

    Returns:
        dt.date: The date.

    Raises:
        RegistryError: Missing or invalid date.
    """
    if not value:
        raise RegistryError(f"{name} is required (YYYY-MM-DD)")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise RegistryError(f"{name}: invalid date {value!r} (YYYY-MM-DD)") from None


def _summary(entry: Authority) -> dict[str, Any]:
    """
    Summarize an entry for listings.

    Args:
        entry (Authority): The entry.

    Returns:
        dict[str, Any]: Its main fields.
    """
    return {
        "id": entry.id,
        "status": entry.status,
        "kind": entry.kind,
        "citation": entry.citation,
        "pinpoint": entry.pinpoint,
        "as_of": entry.as_of,
        "version": entry.version.id_norma,
        "in_force_from": entry.version.fecha_vigencia,
        "later_versions": entry.version.later_versions,
        "verification": entry.verification,
        "state": entry.last_check.state,
        "checked": entry.last_check.at,
        "warnings": entry.warnings,
    }


def _matter_file(root: Path, name: str) -> Path:
    """
    Resolve a file argument that must be inside the matter.

    Args:
        root (Path): The matter folder.
        name (str): Path relative to the matter, or absolute.

    Returns:
        Path: The resolved file.

    Raises:
        RegistryError: The file is outside the matter or does not exist.
    """
    path = (root / name).resolve() if not Path(name).is_absolute() else Path(name).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        raise RegistryError(f"{name} is outside the matter folder") from None
    if not path.is_file():
        raise RegistryError(f"file not found: {name}")
    return path


def build_parser() -> argparse.ArgumentParser:
    """
    Build the ``legal-sources`` argument parser.

    Returns:
        argparse.ArgumentParser: The parser with every subcommand.
    """
    parser = Parser(prog="legal-sources", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"legal-sources {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("search", help="search BOE consolidated legislation (state and regional)")
    p.add_argument("text", nargs="?", help="words of the title")
    p.add_argument("--numero", help="official number, e.g. 39/2015")
    p.add_argument("--ambito", choices=["estatal", "autonomico"])
    p.add_argument("--limit", type=int, default=10)
    add_json(p)

    p = sub.add_parser("show-norm", help="metadata and status of a BOE norm")
    p.add_argument("id", help="BOE identifier, e.g. BOE-A-2015-10565")
    p.add_argument("--as-of", help="date to evaluate the status at (default: today)")
    add_json(p)

    p = sub.add_parser("index", help="blocks (articles, provisions) of a BOE consolidated norm")
    p.add_argument("id")
    add_json(p)

    p = sub.add_parser("show-block", help="every version of a block, and the one in force on --as-of")
    p.add_argument("id")
    p.add_argument("block", help="block id from `index`, e.g. a30")
    p.add_argument("--as-of", help="default: today")
    add_json(p)

    p = sub.add_parser("changes", help="later norms that modify or derogate a BOE norm")
    p.add_argument("id")
    add_json(p)

    p = sub.add_parser("sumario", help="items published in the BOE on a day")
    p.add_argument("date", help="YYYY-MM-DD")
    add_json(p)

    p = sub.add_parser("eu-versions", help="in-force status and consolidated versions of an EU act (CELLAR)")
    p.add_argument("celex", help="e.g. 32016R0679")
    add_json(p)

    p = sub.add_parser("fetch", help="read an official page or PDF (allowlisted hosts only)")
    p.add_argument("url")
    p.add_argument("--max-chars", type=int, default=DEFAULT_FETCH_CHARS)
    add_json(p)

    p = sub.add_parser("register", help="add an authority to a matter, built from the official response")
    p.add_argument("kind", choices=sorted(REGISTER_KINDS))
    add_matter(p)
    p.add_argument("--id", help="BOE id, CELEX or TC resolution number")
    p.add_argument("--block", help="boe-block: block id from `index`")
    p.add_argument("--url", help="web: official page or PDF")
    p.add_argument("--path", help="file: path inside the matter folder, e.g. documents/sts-2024-1234.pdf")
    p.add_argument("--origin-url", help="file: where the client downloaded it")
    p.add_argument("--citation", help="web/file only: how to cite it (recorded as agent- or user-supplied)")
    p.add_argument("--verification", choices=["full_text", "partial"], help="web only (default partial)")
    p.add_argument("--as-of", required=True, help="date that decides the applicable version (YYYY-MM-DD)")
    p.add_argument("--as-of-reason", required=True, help="why that date, e.g. 'fecha de notificación, H-004'")
    p.add_argument("--pinpoint", default="", help="e.g. 'art. 30.2'")
    p.add_argument("--registered-by", default="unknown", help="agent name")
    add_json(p)

    p = sub.add_parser("list", help="authorities of a matter")
    add_matter(p)
    add_json(p)

    p = sub.add_parser("show", help="one authority entry")
    add_matter(p)
    p.add_argument("authority")
    p.add_argument("--text", action="store_true", help="also print the snapshot text")
    add_json(p)

    p = sub.add_parser("quote-check", help="exit 0 if the quote appears literally in the authority's snapshot")
    add_matter(p)
    p.add_argument("authority")
    p.add_argument("quote")

    p = sub.add_parser("cite-check", help="check the citations of memos and drafts")
    add_matter(p)
    p.add_argument("files", nargs="*", help="default: every current file in analysis/ and drafts/")
    p.add_argument("--strict", action="store_true", help="warnings also fail (use before gates G3 and G4)")
    add_json(p)

    p = sub.add_parser("verify", help="re-check authorities against their sources")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--matter", metavar="SLUG")
    group.add_argument("--all-matters", action="store_true")
    p.add_argument("authorities", nargs="*", help="default: every active authority")
    p.add_argument("--record", action="store_true", help="store the result in each entry (last_check)")
    add_json(p)

    p = sub.add_parser("supersede", help="mark an authority as replaced by a newer entry")
    add_matter(p)
    p.add_argument("old")
    p.add_argument("new")
    return parser


def main(argv: list[str], http: Optional[HttpClient] = None, clock: Optional[Clock] = None) -> int:
    """
    Run ``legal-sources``.

    Args:
        argv (list[str]): Command-line arguments (without the program name).
        http (Optional[HttpClient]): HTTP client to use (for tests).
        clock (Optional[Clock]): Clock to use (for tests).

    Returns:
        int: The exit code.
    """
    args = build_parser().parse_args(argv)
    cli = SourcesCli(http, clock)
    return run(lambda: getattr(cli, COMMANDS[args.command])(args))
