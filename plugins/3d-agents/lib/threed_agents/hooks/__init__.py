"""Claude Code hooks for 3d-agents.

* PreToolUse (``checks.py``): blender-mcp tools (read-only, Blender code scan,
  third-party assets) → write scopes and command allowlists. Fails closed: any
  exception denies the tool call. Never returns "allow".
* SessionStart (``handlers.py``): assets, audits that are failing or stale,
  modified originals, pipeline approval. Fails open.

Activation: always for ``3d-agents:*`` subagents; for everything else only when
the project has ``art/workspace.json``.
"""
