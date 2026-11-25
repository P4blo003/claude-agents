"""Claude Code hooks for legal-agents.

* PreToolUse (``checks.py``): a chain of checks — privacy → outbound actions → write scopes.
  Fails closed: any exception denies the tool call. Never returns "allow".
* PostToolUse (``handlers.py``): citation check of memos and drafts. Fails open.
* SessionStart (``handlers.py``): upcoming deadlines and authorities that need attention. Fails open.

Activation: always for ``legal-agents:*`` subagents; for everything else only
when the project has ``legal/workspace.json``.
"""
