"""Shell command inspection.

``parse_simple`` accepts only one plain command — no operators, redirections,
substitutions, variables or here-documents — and is used to hold plugin
subagents to their command allowlist. ``words`` is a lenient tokenizer for
spotting outbound commands in arbitrary shell lines.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
import shlex
from typing import Optional




# ==============================
# CONSTANTS
# ==============================

_FORBIDDEN_CHARS = ("\n", "\r", "`", "$", "\\\n")
_OPERATOR_CHARS = set("();<>|&")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Programs that only wrap another command.
_WRAPPERS = ("sudo", "env", "command", "exec", "nohup", "time", "xargs")




# ==============================
# CLASSES
# ==============================

class UnsafeCommand(ValueError):
    """
    The command is not a single plain invocation.
    """




# ==============================
# FUNCTIONS
# ==============================

def parse_simple(command: str) -> list[str]:
    """
    Tokenize a command that must be one plain invocation.

    Args:
        command (str): The shell command.

    Returns:
        list[str]: Its tokens; the first one is the program.

    Raises:
        UnsafeCommand: Empty command, newlines, backticks, ``$``, here-documents,
            shell operators or a leading ``VAR=`` assignment.
    """
    if not command.strip():
        raise UnsafeCommand("empty command")
    for char in _FORBIDDEN_CHARS:
        if char in command:
            raise UnsafeCommand("newlines, backticks and $ (variables, substitutions) are not allowed")
    if "<<" in command:
        raise UnsafeCommand("here-documents are not allowed")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise UnsafeCommand(f"cannot parse the command: {exc}") from None
    for token in tokens:
        if token and set(token) <= _OPERATOR_CHARS:
            raise UnsafeCommand(f"shell operator {token!r} is not allowed: run one plain command")
    if not tokens:
        raise UnsafeCommand("empty command")
    if _ASSIGNMENT.match(tokens[0]):
        raise UnsafeCommand("environment assignments are not allowed")
    return tokens


def words(command: str) -> list[str]:
    """
    Tokenize any shell line, best effort (operators become separate tokens).

    Args:
        command (str): The shell line.

    Returns:
        list[str]: Its tokens (split on whitespace if it cannot be parsed).
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def segments(command: str) -> list[list[str]]:
    """
    Split a shell line into simple commands at ``;``, ``&&``, ``||``, ``|`` and ``&``.

    Args:
        command (str): The shell line.

    Returns:
        list[list[str]]: The tokens of each simple command.
    """
    out: list[list[str]] = [[]]
    for token in words(command):
        if token and set(token) <= set(";|&()"):
            out.append([])
        else:
            out[-1].append(token)
    return [s for s in out if s]


def program_of(segment: list[str]) -> Optional[str]:
    """
    Find the program a simple command runs.

    ``VAR=value`` prefixes and wrappers such as ``sudo`` or ``env`` are skipped.

    Args:
        segment (list[str]): Tokens of a simple command.

    Returns:
        Optional[str]: The program's base name, or None if there is none.
    """
    index = 0
    while index < len(segment) and _ASSIGNMENT.match(segment[index]):
        index += 1
    while index < len(segment) and segment[index] in _WRAPPERS:
        index += 1
        while index < len(segment) and segment[index].startswith("-"):
            index += 1
    if index >= len(segment):
        return None
    return segment[index].rsplit("/", 1)[-1]
