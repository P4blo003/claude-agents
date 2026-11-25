"""Entry point for the legal-agents command-line tools.

The ``bin/`` wrappers run this file with ``python3 -I``. Isolated mode keeps
the user's environment (``PYTHONPATH``, user site-packages, the current
directory) out of the import path, so this file adds its own directory.
"""


# ==============================
# IMPORTS
# ==============================

# Standard:
import sys
from pathlib import Path




# ==============================
# CONSTANTS
# ==============================

# Oldest supported Python (the macOS system Python is 3.9).
MIN_PYTHON = (3, 9)




# ==============================
# FUNCTIONS
# ==============================

def main() -> int:
    """
    Dispatch ``run.py <program> [args...]`` to the matching CLI.

    Returns:
        int: Exit code of the program, or 2 when the Python version is too old.
    """
    if sys.version_info < MIN_PYTHON:
        sys.stderr.write("legal-agents: Python 3.9 or newer is required.\n")
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from legal_agents.cli import dispatch

    return dispatch(sys.argv[1:])




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    sys.exit(main())
