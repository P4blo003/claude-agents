"""threed_agents: tooling for the 3d-agents team (Blender → Unity URP).

Standard library only; Python 3.9+ outside Blender. The ``blender`` subpackage
runs inside Blender (bpy, bmesh) and imports only the pure modules below.

* ``workspace`` — the ``art/`` workspace and its assets (``AST-NNN``)
* ``pipeline``  — the technical contract: presets, budgets per asset class, naming
* ``assets``    — creating, importing and indexing assets; protected originals
* ``geometry``  — pure mesh/UV measurements, shared by Blender and the tests
* ``audit``     — rules that turn Blender statistics into findings against the pipeline
* ``blender``   — code that runs inside Blender: statistics collector, Unity FBX export
* ``hooks``     — the Claude Code safety hooks (Blender code scan, third-party assets, write scopes)
* ``cli``       — the ``art-asset``, ``art-audit``, ``art-export`` and ``art-hook`` commands
"""


# ==============================
# CONSTANTS
# ==============================

# Version of the tools, recorded in every report and manifest.
TOOL_VERSION = "1.0.0"

# Plugin name: namespace of its subagents (``3d-agents:rigger``) and of its MCP tools.
PLUGIN_NAME = "3d-agents"
