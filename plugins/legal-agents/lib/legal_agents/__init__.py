"""legal-agents: tooling for a legal advisory team of Claude Code agents.

The package uses only the standard library and supports Python 3.9+:

* ``sources``   — clients for official legal sources (BOE, CELLAR, TC, official web pages, local files)
* ``registry``  — the per-matter registry of verified authorities (``A-NNN``)
* ``deadlines`` — a deadline calculator whose legal rules are sourced data, never code
* ``matter``    — workspace and matter management
* ``hooks``     — the Claude Code safety hooks (privacy, outbound actions, write scopes, citations)
* ``cli``       — the ``legal-sources``, ``legal-deadline``, ``legal-matter`` and ``legal-hook`` commands
"""


# ==============================
# CONSTANTS
# ==============================

# Version of the tools, recorded in every registry entry and deadline record.
TOOL_VERSION = "1.0.0"
