"""The functions a shell script writes out in full, each with the lines of its body (GitHub #1203).

A call says nothing about what it does, so a caller that wants to know reads the body here and
judges it itself. Only a plain definition is read: ``name() { ... }`` alone on one line, or
``name() {`` with the body on lines of its own up to a line that is a lone ``}``. A name that is
defined a second time anywhere, or that an ``unset`` may take away, is left out, and so is one
that stands in a quoted text of a script that runs a text.

Known limit: a file the script reads into itself may define the same name again.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Final

#: A line without the blanks around it, and what of it stands in no quoted text.
Line = tuple[str, str]

DEFINES: Final = re.compile(
    r"(?<![\w-])(?:function\s+(?P<word>[A-Za-z_][\w-]*)(?:\s*\(\s*\))?"
    r"|(?P<name>[A-Za-z_][\w-]*)\s*\(\s*\))\s*"
)
_TAKES_AWAY: Final = re.compile(r"\bunset\b(?P<names>[^;&|]*)")
_COMPUTED: Final = re.compile(r"[$`'\"\\]")
#: What runs a text as commands of this script.
_RUNS_A_TEXT: Final = re.compile(r"\b(?:eval|source)\b|(?:\A|[\s;&|({])\.\s")
_WORD: Final = re.compile(r"[A-Za-z_][\w-]*")
_COMMENT: Final = "#"
_OPENS: Final = "{"
_CLOSES: Final = "}"


def function_bodies(lines: Sequence[Line]) -> dict[str, tuple[Line, ...]]:
    """The body of each function that is defined once, by its name, in the order of ``lines``."""
    code = [commands for _, commands in lines if not commands.startswith(_COMMENT)]
    taken = [found["names"] for commands in code for found in _TAKES_AWAY.finditer(commands)]
    if any(_COMPUTED.search(names) for names in taken):
        return {}
    gone = {name for names in taken for name in names.split()} | _named_in_run_text(lines, code)
    times = Counter(name_of(found) for commands in code for found in DEFINES.finditer(commands))
    bodies: dict[str, tuple[Line, ...]] = {}
    at = 0
    while at < len(lines):
        text, commands = lines[at]
        at += 1
        found = DEFINES.match(commands)
        if found is None or not commands.startswith(_OPENS, found.end()):
            continue
        inside = found.end() + 1
        if commands[inside:].strip():
            body = _on_one_line(text, commands, inside)
        else:
            end = _closing_line(lines, at)
            body = None if end is None else tuple(lines[at:end])
            at = at if end is None else end + 1
        if body is not None and times[name_of(found)] == 1 and name_of(found) not in gone:
            bodies[name_of(found)] = body
    return bodies


def _named_in_run_text(lines: Sequence[Line], code: Sequence[str]) -> set[str]:
    """The words in a quoted text of a script that runs some text, which may define them anew."""
    if not any(_RUNS_A_TEXT.search(commands) for commands in code):
        return set()
    named: set[str] = set()
    for text, commands in lines:
        quoted = Counter(_WORD.findall(text)) - Counter(_WORD.findall(commands))
        named |= quoted.keys()
    return named


def name_of(found: re.Match[str]) -> str:
    return found["word"] or found["name"]


def _on_one_line(text: str, commands: str, inside: int) -> tuple[Line, ...] | None:
    """The body between the braces of one line; None when something stands behind them."""
    if not commands.endswith(_CLOSES) or len(text) != len(commands):
        return None
    if commands.count(_OPENS) != commands.count(_CLOSES) or not _is_one_group(commands, inside):
        return None
    body = slice(inside, len(commands) - 1)
    return ((text[body].strip(), commands[body].strip()),)


def _is_one_group(commands: str, inside: int) -> bool:
    """Whether the brace before ``inside`` closes at the end of ``commands`` and not earlier."""
    depth = 1
    for at in range(inside, len(commands) - 1):
        depth += (commands[at] == _OPENS) - (commands[at] == _CLOSES)
        if depth == 0:
            return False
    return True


def _closing_line(lines: Sequence[Line], start: int) -> int | None:
    """The first line from ``start`` on that begins with a closing brace, when it is alone there."""
    for at in range(start, len(lines)):
        commands = lines[at][1]
        if commands.startswith(_CLOSES):
            return at if commands == _CLOSES else None
    return None


__all__ = ["DEFINES", "Line", "function_bodies", "name_of"]
