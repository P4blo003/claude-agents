"""``legal-hook <pre-tool-use|post-tool-use|session-start>``: reads the hook JSON on stdin.

PreToolUse fails closed (any error → deny). PostToolUse and SessionStart
fail open (an error never blocks the session; it is reported to stderr).
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import sys
from typing import Optional, TextIO

# Internal:
from ..hooks.handlers import fail_closed, post_tool_use, pre_tool_use, session_start
from ..hooks.protocol import HookInput




# ==============================
# CONSTANTS
# ==============================

EVENTS = {"pre-tool-use", "post-tool-use", "session-start"}




# ==============================
# FUNCTIONS
# ==============================

def main(argv: list[str], stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
    """
    Run one hook.

    Args:
        argv (list[str]): The event name (``pre-tool-use``, ``post-tool-use``, ``session-start``).
        stdin (Optional[TextIO]): Where the hook input is read from (default: ``sys.stdin``).
        stdout (Optional[TextIO]): Where the output is written (default: ``sys.stdout``).

    Returns:
        int: 0 (the decision travels in the output), or 2 for an unknown event.
    """
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    event = argv[0] if argv else ""
    if event not in EVENTS:
        sys.stderr.write(f"usage: legal-hook {{{'|'.join(sorted(EVENTS))}}}\n")
        return 2
    try:
        hook_input = HookInput.parse(stdin.read())
        if event == "pre-tool-use":
            output = pre_tool_use(hook_input)
        elif event == "post-tool-use":
            output = post_tool_use(hook_input)
        else:
            output = session_start(hook_input)
    except Exception as exc:  # noqa: BLE001 - the fail modes are the point
        if event == "pre-tool-use":
            stdout.write(fail_closed(type(exc).__name__ + ": " + str(exc)[:200]) + "\n")
        else:
            sys.stderr.write(f"legal-agents hook {event} failed (ignored): {exc}\n")
        return 0
    if output:
        stdout.write(output + "\n")
    return 0
