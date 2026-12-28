"""What runs in front of the lines an Edit leaves in a shell script (GitHub #1227).

An edit that adds no line may still change what a line reads: a change of the folder that stood in
front of it stands behind it now, or in a block that does not always run. This module compares, for
each line that may read, the lines in front of it that matter to it: those that change the folder,
set a value, open or close a block, or leave. All other lines may pass each other.

A function is compared by itself, so it may move as a whole when it is defined only once.

Known limits: a call of a name that this script does not define is a line like any other;
two values that change places in front of a read count as changed.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.added_checks import (
    any_of,
    blocks_left_open,
    changed_window,
    commands_begun,
    defined_names,
    joined_lines,
    moves,
    skips_a_move,
)
from claude_code_hooks_daemon.utils.printing_functions import DEFINES, Line, name_of

_COMMENT: Final = "#"
_DONE: Final = "done"
#: The place behind the last line of a function or script, as a line.
_END: Final[Line] = ("", "")

_BLOCK_WORDS: Final = frozenset(
    {
        *("if", "then", "elif", "else", "fi", "case", "esac", "for", "select", "while"),
        *("until", "do", _DONE),
    }
)
_SETS: Final = frozenset(
    {
        *("read", "mapfile", "readarray", "getopts", "let", "unset", "shift", "exec", "trap"),
        *("alias", "unalias", "declare", "typeset", "local", "export", "readonly", "hash"),
        *("enable", "umask", "wait", "coproc"),
    }
)
_LEAVES: Final = frozenset({"return", "break", "continue", "exit"})
_LOCAL: Final = "local"
_TRAP: Final = "trap"
_ASSIGNS: Final = re.compile(r"(?<![\w$./-])[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
_SETS_INSIDE: Final = re.compile(r"\$\{[^}]*=|\$?\(\(|\$\[|\bprintf\s+-v")
_BRACKETS: Final = re.compile(r"[(){}]")
_GOES_ON: Final = "|"
_NEXT_CASE: Final = ";;"
_OTHER_BRANCH: Final = frozenset({"else", "elif", "esac"})
_PAIRS: Final = (("if", "fi"), ("do", _DONE), ("case", "esac"))

#: What starts no program and reads no file, when nothing is computed on its line.
_QUIET: Final = frozenset(
    {
        *("cd", "pushd", "popd", "set", "shopt", "shift", "unset", ":", "true", "false"),
        *("declare", "typeset", "local", "export", "readonly", "test", "[", "[[", "{", "}"),
        *_LEAVES,
        *_BLOCK_WORDS - {"for", "select", "case"},
    }
)
_PRINTS: Final = frozenset({"echo", "printf"})
_COMPUTES: Final = re.compile(r"[$<>]\(|`|(?<!\|)\|(?!\|)|(?<!&)&(?!&)|[<>]")
_PATTERN: Final = re.compile(r"[*?\[]")
_COMMAND_ENDS: Final = re.compile(r"&&|\|\||;")


class _Function(NamedTuple):
    """A definition in a script: its name, how many of that name stand before it, its lines."""

    name: str
    nth: int
    lines: range


#: What stands outside every function; no function can have this name.
_SCRIPT: Final = ("", 0)


class _Place(NamedTuple):
    """A line, and whether what runs behind it depends on it."""

    line: Line
    is_held: bool
    holding: re.Pattern[str] | None


def checks_moved_in_front(before: Sequence[Line], edited: Sequence[Line]) -> Counter[Line] | None:
    """The held lines of ``edited`` that now stand in front of a line that may read.

    The caller judges them like added ones. None when a line that stays has lost, or got
    in another order, one of the held lines in front of it.
    """
    before, edited = _whole_commands(before), _whole_commands(edited)
    if before == edited:
        return Counter()
    was, now = _functions(before), _functions(edited)
    if _is_called_too_early(before, edited, was, now):
        return None
    if _is_gone_but_named(edited, was, now):
        return None
    holding = any_of(_holding_names(before, was) | _holding_names(edited, now))
    old, new = _scopes(before, was, holding), _scopes(edited, now, holding)
    put_in = Counter(edited) - Counter(before)
    moved: Counter[Line] = Counter()
    for scope, places in new.items():
        in_front = _compare(old.get(scope, []), places, put_in)
        if in_front is None:
            return None
        moved |= in_front
    if moved and skips_a_move(edited, moved, changed_window(before, edited)):
        return None
    return moved


def _compare(
    old: Sequence[_Place], new: Sequence[_Place], put_in: Counter[Line]
) -> Counter[Line] | None:
    """The held lines that stand in front of a line of ``new`` and did not in ``old``.

    Each line that may read is looked up in ``old``: the held lines that stood in front of it
    there have to be in front of it still, in the same order and in no added block.
    """
    if old == new:
        return Counter()
    held = [place.line for place in old if place.is_held]
    stood = _reads_by_place(old)
    lasting = _lasting(old)
    front: list[Line] = []
    #: How much of ``front`` it takes to hold the first lines of ``held``, by their number.
    reached = [0]
    depth = 0
    extra: Counter[Line] = Counter()
    for line, is_held, holding in new:
        if line == _END:
            if lasting >= len(reached):
                return None
            at = reached[lasting]
            extra |= Counter(front[:at]) - Counter(held[:lasting])
            extra |= Counter(front[at:]) - Counter(held[lasting:])
        elif _reads(_Place(line, is_held, holding)):
            found = _put_in_front(line, stood, held, front, reached)
            if found is not None:
                extra |= found
            elif put_in[line] > 0:
                put_in[line] -= 1
            else:
                return None
        if not is_held:
            continue
        front.append(line)
        matched = len(reached) - 1
        if depth == 0 and matched < len(held) and held[matched] == line:
            reached.append(len(front))
        else:
            depth += blocks_left_open(line[1])
            if depth < 0:
                return None
    return extra


def _put_in_front(
    line: Line,
    stood: dict[Line, list[int]],
    held: Sequence[Line],
    front: Sequence[Line],
    reached: Sequence[int],
) -> Counter[Line] | None:
    """The lines of ``front`` that are new in front of ``line``, or None if one is missing."""
    places = stood.get(line, [])
    for place in reversed(places):
        if place >= len(reached):
            continue
        at = reached[place]
        if _ends_where_it_begins(front[at:]):
            places.remove(place)
            if at == len(front) == place:
                return Counter()
            return Counter(front) - Counter(held[:place])
    return None


def _ends_where_it_begins(lines: Iterable[Line]) -> bool:
    """Whether what follows the lines is in the same branch of the same blocks as they are."""
    depth = 0
    for _, commands in lines:
        changes = blocks_left_open(commands)
        if depth == 0 and changes == 0 and _begins_another_branch(commands):
            return False
        depth += changes
        if depth < 0:
            return False
    return depth == 0


def _begins_another_branch(commands: str) -> bool:
    first = next(commands_begun(commands), "")
    return first in _OTHER_BRANCH or _NEXT_CASE in commands or _leaves_a_bracket_open(commands)


def _lasting(places: Sequence[_Place]) -> int:
    """How many held lines there are up to the last one that changes something behind a call."""
    held = lasting = 0
    for place in places:
        held += place.is_held
        if place.is_held and _lasts(place.line, place.holding):
            lasting = held
    return lasting


def _reads_by_place(places: Iterable[_Place]) -> dict[Line, list[int]]:
    """For each line that may read, how many held lines stand in front of it, each time."""
    stood: dict[Line, list[int]] = {}
    held = 0
    for place in places:
        if _reads(place):
            stood.setdefault(place.line, []).append(held)
        held += place.is_held
    return stood


def _reads(place: _Place) -> bool:
    """Whether what stands in front of the line may matter to it.

    The end of a loop counts too: what stands there runs in front of the next turn.
    """
    return place.line == _END or _ends_a_loop(place.line) or not _is_quiet(*place.line)


def _ends_a_loop(line: Line) -> bool:
    return line[1].startswith(_DONE)


def _is_quiet(text: str, commands: str) -> bool:
    if commands.startswith(_COMMENT):
        return True
    if _COMPUTES.search(commands) is not None or "$(" in text or "`" in text:
        return False
    return all(_is_quiet_command(part.split()) for part in _COMMAND_ENDS.split(commands))


def _is_quiet_command(words: list[str]) -> bool:
    while words and (words[0] in _BLOCK_WORDS - {"for", "select", "case"} or words[0] in "!{}"):
        words = words[1:]
    if not words or words[0] in _QUIET:
        return True
    if words[0] in _PRINTS:
        return not any(_PATTERN.search(word) for word in words)
    return all(_ASSIGNS.match(word) is not None and "(" not in word for word in words)


def _whole_commands(lines: Sequence[Line]) -> list[Line]:
    """The lines, with those that are one command together joined, a pipe among them."""
    joined: list[Line] = []
    goes_on = False
    for text, commands in joined_lines(lines):
        if goes_on and commands.startswith(_COMMENT):
            continue
        if goes_on:
            first_text, first_commands = joined.pop()
            text, commands = f"{first_text} {text}", f"{first_commands} {commands}"
        joined.append((text, commands))
        goes_on = commands.endswith(_GOES_ON) and not commands.startswith(_COMMENT)
    return joined


def _functions(lines: Sequence[Line]) -> list[_Function]:
    """The plain definitions that stand in no block and hold no other definition."""
    found: list[_Function] = []
    times: Counter[str] = Counter()
    depth = at = 0
    while at < len(lines):
        commands = lines[at][1]
        start, at = at, at + 1
        if commands.startswith(_COMMENT):
            continue
        defines = DEFINES.match(commands)
        if depth == 0 and defines is not None and commands.startswith("{", defines.end()):
            end = start if commands.endswith("}") else _closing_line(lines, at)
            if end is not None:
                name = name_of(defines)
                found.append(_Function(name, times[name], range(start, end + 1)))
                times[name] += 1
                at = end + 1
                continue
        depth += sum(blocks_left_open(commands, *pair) for pair in _PAIRS)
    return found


def _closing_line(lines: Sequence[Line], start: int) -> int | None:
    for at in range(start, len(lines)):
        commands = lines[at][1]
        if commands.startswith("}"):
            return at if commands == "}" else None
        if not commands.startswith(_COMMENT) and DEFINES.search(commands) is not None:
            return None
    return None


def _scopes(
    lines: Sequence[Line], functions: Sequence[_Function], holding: re.Pattern[str] | None
) -> dict[tuple[str, int], list[_Place]]:
    """The lines of the script outside its functions, and those of each function."""
    inside = {at for function in functions for at in function.lines}
    twice = {function.name for function in functions if function.nth > 0}
    # Which definition counts depends on the place, when there is more than one.
    inside -= {function.lines.start for function in functions if function.name in twice}
    script = _places([line for at, line in enumerate(lines) if at not in inside], holding)
    if any(_TRAP in commands_begun(commands) for _, commands in lines):
        script.append(_Place(_END, is_held=False, holding=holding))
    scopes = {_SCRIPT: script}
    for name, nth, whole in functions:
        places = _places([lines[at] for at in whole], holding)
        if holding is not None and holding.fullmatch(name) is not None:
            # What it holds matters to the lines behind each call.
            places.append(_Place(_END, is_held=False, holding=holding))
        scopes[name, nth] = places
    return scopes


def _places(lines: Sequence[Line], holding: re.Pattern[str] | None) -> list[_Place]:
    return [
        _Place(line, _is_held(line, holding), holding)
        for line in lines
        if line[0] and not line[1].startswith(_COMMENT)
    ]


def _is_held(line: Line, holding: re.Pattern[str] | None) -> bool:
    text, commands = line
    words = set(commands_begun(commands))
    return (
        moves(commands, holding)
        or not words.isdisjoint(_BLOCK_WORDS | _SETS | _LEAVES)
        or _ASSIGNS.search(commands) is not None
        or _SETS_INSIDE.search(text) is not None
        or _NEXT_CASE in commands
        or _leaves_a_bracket_open(commands)
    )


def _leaves_a_bracket_open(commands: str) -> bool:
    found = Counter(_BRACKETS.findall(commands))
    return commands in ("{", "}", "(", ")") or found["("] != found[")"] or found["{"] != found["}"]


def _holding_names(lines: Sequence[Line], functions: Sequence[_Function]) -> set[str]:
    """The functions a call of which may change something for the lines behind the call."""
    names = defined_names(lines) - {function.name for function in functions}
    while True:
        pattern = any_of(names)
        more = {
            name
            for name, _, whole in functions
            if name not in names and any(_lasts(lines[at], pattern) for at in whole)
        }
        if not more:
            return names
        names |= more


def _lasts(line: Line, holding: re.Pattern[str] | None) -> bool:
    """Whether a line of a function changes something that is still so behind the call."""
    text, commands = line
    if commands.startswith(_COMMENT):
        return False
    words = set(commands_begun(commands))
    if words == {_LOCAL}:
        return False
    return (
        moves(commands, holding)
        or not words.isdisjoint(_SETS | {"exit", "for", "select"})
        or _ASSIGNS.search(commands) is not None
        or _SETS_INSIDE.search(text) is not None
    )


def _is_called_too_early(
    before: Sequence[Line],
    edited: Sequence[Line],
    was: Sequence[_Function],
    now: Sequence[_Function],
) -> bool:
    """Whether a line outside all functions names one that is defined behind it only now."""
    in_time = {function.name for function in was if not _is_named_before(before, was, function)}
    return any(
        function.name in in_time and _is_named_before(edited, now, function) for function in now
    )


def _is_gone_but_named(
    edited: Sequence[Line], was: Sequence[_Function], now: Sequence[_Function]
) -> bool:
    """Whether a function is taken out while a line that stays still names it."""
    named = any_of({function.name for function in was} - {function.name for function in now})
    return named is not None and any(
        named.search(commands) is not None
        for _, commands in edited
        if not commands.startswith(_COMMENT)
    )


def _is_named_before(
    lines: Sequence[Line], functions: Sequence[_Function], function: _Function
) -> bool:
    named = any_of({function.name})
    inside = {at for other in functions for at in other.lines}
    return named is not None and any(
        named.search(lines[at][1]) is not None
        for at in range(function.lines.start)
        if at not in inside and not lines[at][1].startswith(_COMMENT)
    )


__all__ = ["checks_moved_in_front"]
