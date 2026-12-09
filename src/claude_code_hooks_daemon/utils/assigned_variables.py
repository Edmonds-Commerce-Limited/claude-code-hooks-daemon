"""Views of a Bash command with its own literal variable assignments substituted.

GitHub #484: ``x=<first part>; y=<rest>; cat $x$y`` reads a file no single word
of the command spells, because each assignment holds only part of the name.
:func:`assigned_variable_views` returns copies of the command with every
``$NAME`` / ``${NAME}`` whose NAME the command itself assigns a plain literal
replaced by that value, so the joined word is judged like any other.

Every literal assignment counts, wherever it sits: the reading never decides
which one bash would have used, so a name assigned twice yields a view per
value. Past :data:`MAX_ASSIGNED_VIEWS` combinations it raises
:class:`AssignedViewsCapError`, a resolution failure the caller denies.
A value that is not a plain literal (a substitution, a glob, whitespace) is
not substituted: the command is still judged as written, as before.
"""

import itertools
import re
from typing import Final

from claude_code_hooks_daemon.utils.resolution_failure import ResolutionFailedError
from claude_code_hooks_daemon.utils.shell_expansion import normalise_word

#: Combinations of assigned values judged before the reading gives up and denies.
MAX_ASSIGNED_VIEWS: Final[int] = 16

_NAME: Final[str] = r"[A-Za-z_][A-Za-z0-9_]*"

#: ``NAME=`` at the start of a shell word.
_ASSIGNMENT_RE: Final[re.Pattern[str]] = re.compile(rf"(?:^|(?<=[\s;&|(`]))({_NAME})=")

#: ``$NAME`` or ``${NAME}``; a name runs as far as name characters do, as in bash.
_REFERENCE_RE: Final[re.Pattern[str]] = re.compile(rf"\$(?:\{{({_NAME})\}}|({_NAME}))")

#: A value substituted into the command: no quoting, expansion, glob or blank.
_PLAIN_VALUE_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._/~+@%,:=-]*")

#: What ends an unquoted shell word.
_WORD_END_CHARS: Final[frozenset[str]] = frozenset(" \t\n;&|()<>")


class AssignedViewsCapError(ResolutionFailedError):
    """More combinations of assigned values than :data:`MAX_ASSIGNED_VIEWS`; deny."""


def _quoted_end(command: str, start: int, quote: str) -> int:
    """The index after the ``quote`` closing the span opened at ``start``, or the end."""
    i = start + 1
    while i < len(command):
        if command[i] == "\\" and quote != "'":
            i += 2
            continue
        if command[i] == quote:
            return i + 1
        i += 1
    return len(command)


def _ansi_c_end(command: str, start: int) -> int:
    """The index after the ``'`` closing the ``$'...'`` span at ``start``, or the end."""
    i = start + 2
    while i < len(command):
        if command[i] == "\\":
            i += 2
            continue
        if command[i] == "'":
            return i + 1
        i += 1
    return len(command)


def _value_end(command: str, start: int) -> int:
    """The end of the shell word whose value starts at ``start``."""
    i = start
    while i < len(command):
        ch = command[i]
        if ch in _WORD_END_CHARS:
            return i
        if ch == "\\":
            i += 2
        elif command.startswith("$'", i):
            i = _ansi_c_end(command, i)
        elif ch in "'\"":
            i = _quoted_end(command, i, ch)
        else:
            i += 1
    return len(command)


def _assigned_values(command: str) -> dict[str, list[str]]:
    """Each name the command assigns a plain literal, with every such value in order."""
    values: dict[str, list[str]] = {}
    for match in _ASSIGNMENT_RE.finditer(command):
        raw = command[match.end() : _value_end(command, match.end())]
        value = normalise_word(raw)
        if _PLAIN_VALUE_RE.fullmatch(value) is None:
            continue
        seen = values.setdefault(match.group(1), [])
        if value not in seen:
            seen.append(value)
    return values


def _references(command: str, names: frozenset[str]) -> list[tuple[int, int, str]]:
    """``(start, end, name)`` of each expansion of one of ``names`` bash would expand."""
    found: list[tuple[int, int, str]] = []
    in_double = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\":
            i += 2
            continue
        if not in_double and command.startswith("$'", i):
            i = _ansi_c_end(command, i)
            continue
        if not in_double and ch == "'":
            i = _quoted_end(command, i, ch)
            continue
        if ch == '"':
            in_double = not in_double
            i += 1
            continue
        reference = _REFERENCE_RE.match(command, i) if ch == "$" else None
        if reference is not None:
            name = reference.group(1) or reference.group(2)
            if name in names:
                found.append((reference.start(), reference.end(), name))
            i = reference.end()
            continue
        i += 1
    return found


def assigned_variable_views(command: str) -> list[str]:
    """Copies of ``command`` with its literally assigned variables substituted.

    Empty when no expansion names a variable the command assigns a plain
    literal. Raises :class:`AssignedViewsCapError` past
    :data:`MAX_ASSIGNED_VIEWS` combinations.
    """
    if "$" not in command:
        return []
    values = _assigned_values(command)
    references = _references(command, frozenset(values))
    if not references:
        return []
    names = sorted({name for _start, _end, name in references})
    combinations = 1
    for name in names:
        combinations *= len(values[name])
    if combinations > MAX_ASSIGNED_VIEWS:
        raise AssignedViewsCapError(
            f"{combinations} combinations of assigned values exceed {MAX_ASSIGNED_VIEWS}"
        )
    views: list[str] = []
    for chosen in itertools.product(*(values[name] for name in names)):
        by_name = dict(zip(names, chosen, strict=True))
        view = command
        for start, end, name in reversed(references):
            view = view[:start] + by_name[name] + view[end:]
        if view not in views:
            views.append(view)
    return views
