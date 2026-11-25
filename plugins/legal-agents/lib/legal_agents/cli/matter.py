"""``legal-matter``: set up the workspace and manage matters.

  init            create legal/ (workspace.json, .gitignore, INDEX.md) in the current folder
  new TITLE       create legal/<YYYY>-<NNN>-<slug>/ from the templates
  list            matters and their status
  docs-inventory  hash the client's originals in documents/ → EVIDENCE.md (detects changes)
  index           regenerate legal/INDEX.md

Exit codes: 0 ok · 1 inventory found modified or missing originals · 2 usage · 3 workspace
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
from pathlib import Path
from typing import Optional

# Internal:
from .. import TOOL_VERSION
from ..clock import Clock, SystemClock, today
from ..errors import EXIT_CHECK_FAILED, EXIT_OK
from ..matter.inventory import take_inventory
from ..matter.setup import init_workspace, new_matter, write_index
from ..workspace import Workspace
from .common import Parser, add_json, add_matter, emit, open_matter, run, table




# ==============================
# CLASSES
# ==============================

class MatterCli:
    """
    The ``legal-matter`` subcommands. Each method takes the parsed arguments and returns an exit code.

    Args:
        clock (Optional[Clock]): Source of the current time (default: the system clock).
    """

    def __init__(self, clock: Optional[Clock]) -> None:
        self.clock = clock or SystemClock()

    def init(self, args: argparse.Namespace) -> int:
        """Create the workspace in the current folder (idempotent)."""
        workspace, created = init_workspace(Path.cwd())
        print(f"workspace: {workspace.legal_dir}")
        for name in created:
            print(f"created {name}")
        if not created:
            print("already initialized")
        return EXIT_OK

    def new(self, args: argparse.Namespace) -> int:
        """Create a matter from the templates."""
        workspace = Workspace.require()
        matter = new_matter(workspace, " ".join(args.title), args.year, today(self.clock))
        print(f"created matter {matter.slug} ({workspace.legal_dir.name}/{matter.slug}/)")
        return EXIT_OK

    def list(self, args: argparse.Namespace) -> int:
        """List the matters and their status."""
        workspace = Workspace.require()
        rows = []
        for matter in workspace.matters():
            settings = matter.settings()
            rows.append({"slug": matter.slug, "title": settings.title, "status": settings.status, "area": settings.area})
        emit(rows, args.json, lambda rs: table([[r["slug"], r["status"], r["area"], r["title"]] for r in rs],
                                               ["matter", "status", "area", "title"]) if rs else "no matters")
        return EXIT_OK

    def docs_inventory(self, args: argparse.Namespace) -> int:
        """Hash the originals and write ``EVIDENCE.md``; exit 1 if an original changed or disappeared."""
        _, matter = open_matter(args.matter)
        result = take_inventory(matter, self.clock)
        data = {"total": result.total, "new": result.new, "modified": result.modified, "missing": result.missing}
        emit(data, args.json, lambda d: "\n".join(
            [f"{d['total']} document(s) in the inventory; written EVIDENCE.md"]
            + ([f"new: {', '.join(d['new'])}"] if d["new"] else [])
            + ([f"MODIFIED since first seen: {', '.join(d['modified'])}"] if d["modified"] else [])
            + ([f"MISSING: {', '.join(d['missing'])}"] if d["missing"] else [])
        ))
        return EXIT_CHECK_FAILED if result.modified or result.missing else EXIT_OK

    def index(self, args: argparse.Namespace) -> int:
        """Regenerate ``legal/INDEX.md``."""
        workspace = Workspace.require()
        write_index(workspace)
        print(f"written {workspace.index_md}")
        return EXIT_OK




# ==============================
# FUNCTIONS
# ==============================

def build_parser() -> argparse.ArgumentParser:
    """
    Build the ``legal-matter`` argument parser.

    Returns:
        argparse.ArgumentParser: The parser with every subcommand.
    """
    parser = Parser(prog="legal-matter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"legal-matter {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    p = sub.add_parser("new")
    p.add_argument("title", nargs="+")
    p.add_argument("--year", type=int)
    p = sub.add_parser("list")
    add_json(p)
    p = sub.add_parser("docs-inventory")
    add_matter(p)
    add_json(p)
    sub.add_parser("index")
    return parser


def main(argv: list[str], clock: Optional[Clock] = None) -> int:
    """
    Run ``legal-matter``.

    Args:
        argv (list[str]): Command-line arguments (without the program name).
        clock (Optional[Clock]): Clock to use (for tests).

    Returns:
        int: The exit code.
    """
    args = build_parser().parse_args(argv)
    cli = MatterCli(clock)
    handler = getattr(cli, args.command.replace("-", "_"))
    return run(lambda: handler(args))
