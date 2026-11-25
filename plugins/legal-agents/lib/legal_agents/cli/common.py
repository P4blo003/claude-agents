"""Helpers shared by the command-line tools."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import argparse
import json
import sys
from typing import Any, Callable, Iterable, Optional

# Internal:
from ..errors import LegalAgentsError, PrivacyError
from ..privacy import describe, scan
from ..workspace import Matter, Workspace




# ==============================
# CLASSES
# ==============================

class Parser(argparse.ArgumentParser):
    """
    ``argparse`` parser that exits with code 2 and a one-line message.
    """

    def error(self, message: str) -> None:  # type: ignore[override]
        """
        Print the usage and the error, then exit with code 2.

        Args:
            message (str): The error message.

        Raises:
            SystemExit: Always, with code 2.
        """
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(2)




# ==============================
# FUNCTIONS
# ==============================

def add_json(parser: argparse.ArgumentParser) -> None:
    """
    Add the ``--json`` flag.

    Args:
        parser (argparse.ArgumentParser): The (sub)parser.
    """
    parser.add_argument("--json", action="store_true", help="machine-readable output")


def add_matter(parser: argparse.ArgumentParser, required: bool = True) -> None:
    """
    Add the ``--matter`` option.

    Args:
        parser (argparse.ArgumentParser): The (sub)parser.
        required (bool): Whether the option is mandatory.
    """
    parser.add_argument("--matter", required=required, metavar="SLUG",
                        help="matter folder name, e.g. 2026-001-alquiler (a name, not a path)")


def emit(data: Any, as_json: bool, render: Optional[Callable[[Any], str]] = None) -> None:
    """
    Print a command's result.

    Args:
        data (Any): The result.
        as_json (bool): Print it as JSON.
        render (Optional[Callable[[Any], str]]): Human-readable renderer (JSON is used without one).
    """
    if as_json or render is None:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    else:
        text = render(data)
        if text:
            sys.stdout.write(text.rstrip("\n") + "\n")


def run(body: Callable[[], int]) -> int:
    """
    Run a command and map library errors to exit codes with a message on stderr.

    Args:
        body (Callable[[], int]): The command.

    Returns:
        int: The command's exit code, the error's ``exit_code``, or 130 on Ctrl-C.
    """
    try:
        return body()
    except LegalAgentsError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return exc.exit_code
    except KeyboardInterrupt:
        return 130


def open_matter(slug: str) -> tuple[Workspace, Matter]:
    """
    Open a matter of the current workspace.

    Args:
        slug (str): The matter's folder name.

    Returns:
        tuple[Workspace, Matter]: The workspace and the matter.

    Raises:
        WorkspaceError: No workspace, invalid slug or missing matter.
    """
    workspace = Workspace.require()
    return workspace, workspace.matter(slug)


def guard_outgoing(values: Iterable[Optional[str]], workspace: Optional[Workspace]) -> None:
    """
    Refuse to send personal data or any matter's confidential terms to an external service.

    Args:
        values (Iterable[Optional[str]]): Everything the request would send (queries, URLs).
        workspace (Optional[Workspace]): The workspace whose matters' terms are protected.

    Raises:
        PrivacyError: Sensitive data was found (the message names its kind, never the value).
    """
    confidential: list[str] = []
    searchable: list[str] = []
    if workspace is not None:
        for matter in workspace.matters():
            try:
                settings = matter.settings()
            except LegalAgentsError:
                continue
            confidential.extend(settings.confidential_terms)
            searchable.extend(settings.searchable_terms)
    text = " ".join(v for v in values if v)
    findings = scan(text, confidential, searchable)
    if findings:
        raise PrivacyError(
            f"refused: the request would send {describe(findings)} to an external service. "
            "Generalize it without personal or matter data."
        )


def table(rows: list[list[str]], headers: list[str]) -> str:
    """
    Render a plain-text table.

    Args:
        rows (list[list[str]]): The rows.
        headers (list[str]): The column headers.

    Returns:
        str: Columns aligned with spaces, a dashed rule under the headers.
    """
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(row: list[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()

    return "\n".join([fmt(headers), fmt(["-" * w for w in widths])] + [fmt(r) for r in rows])
