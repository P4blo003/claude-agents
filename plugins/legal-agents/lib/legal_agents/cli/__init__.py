"""Command-line entry points: ``run.py <program> [args]``."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import sys




# ==============================
# CONSTANTS
# ==============================

# Programs ``run.py`` dispatches to (one ``bin/legal-<program>`` wrapper each).
PROGRAMS = ("sources", "deadline", "matter", "hook")




# ==============================
# FUNCTIONS
# ==============================

def dispatch(argv: list[str]) -> int:
    """
    Run one of the command-line programs.

    The program's module is imported only when it runs, so each command loads
    only what it needs.

    Args:
        argv (list[str]): The program name followed by its arguments.

    Returns:
        int: The program's exit code, or 2 for an unknown program.
    """
    if not argv or argv[0] not in PROGRAMS:
        sys.stderr.write(f"usage: run.py {{{','.join(PROGRAMS)}}} [args...]\n")
        return 2
    program, rest = argv[0], argv[1:]
    if program == "sources":
        from .sources import main
    elif program == "deadline":
        from .deadline import main
    elif program == "matter":
        from .matter import main
    else:
        from .hook import main
    return main(rest)
