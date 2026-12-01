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
from typing import Any, Callable

# Internal:
from .. import TOOL_VERSION
from ..errors import EXIT_OK, EXIT_USAGE, ThreeDAgentsError




# ==============================
# FUNCTIONS
# ==============================

def parser(prog: str, description: str) -> argparse.ArgumentParser:
    """
    Build a parser with ``--version``.

    Args:
        prog (str): Program name (``art-asset``).
        description (str): One-line description.

    Returns:
        argparse.ArgumentParser: The parser.
    """
    result = argparse.ArgumentParser(prog=prog, description=description)
    result.add_argument("--version", action="version", version=f"{prog} {TOOL_VERSION}")
    return result


def print_json(data: Any) -> None:
    """
    Print data as pretty JSON.

    Args:
        data (Any): JSON-serializable data.
    """
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def run(prog: str, build: Callable[[], argparse.ArgumentParser], argv: list[str]) -> int:
    """
    Parse arguments and run the chosen subcommand, turning errors into exit codes.

    Each subparser sets ``func`` (a callable taking the parsed arguments and returning an exit code).

    Args:
        prog (str): Program name, for error messages.
        build (Callable[[], argparse.ArgumentParser]): Builds the parser.
        argv (list[str]): Arguments.

    Returns:
        int: Exit code.
    """
    arg_parser = build()
    try:
        args = arg_parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    if not hasattr(args, "func"):
        arg_parser.print_help(sys.stderr)
        return EXIT_USAGE
    try:
        code = args.func(args)
    except ThreeDAgentsError as exc:
        sys.stderr.write(f"{prog}: error: {exc}\n")
        return exc.exit_code
    return EXIT_OK if code is None else int(code)
