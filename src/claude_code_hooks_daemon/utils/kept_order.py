"""What runs in front of the lines an Edit leaves in a shell script (GitHub #1227).

An edit that adds no line may still change what a line reads: a change of the folder that stood in
front of it stands behind it now, or in a block that does not always run. This module compares, for
each line that may read, the lines in front of it that matter to it: those that change the folder,
set a value, open or close a block, or leave. All other lines may pass each other, and so may
plain values that stand together and do not name each other. A plain value that every line which
names it still has in front of it is not looked at, nor is a block that only checks and prints.

A function is compared by itself, so it may move as a whole when it is defined only once.

Known limits: a call of a name that this script does not define is a line like any other; a call
of a function that makes a match of its own is not taken for one; a value that is not plain counts
as changed when it passes a line which may read, whatever that line uses; two names that a file
read into the script links with each other are taken for two.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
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
from claude_code_hooks_daemon.utils.value_order import (
    changes_other_names,
    free_lines,
    reaches_any_name,
)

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
#: The words of every other block than one with ``if``.
_NO_IF_WORDS: Final = _BLOCK_WORDS - {"if", "then", "elif", "else", "fi"}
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
_ASSIGNS: Final = re.compile(r"(?<![\w$./-])[A-Za-z_]\w*(?:\[[^\]\[]*\])?\+?=")
_SETS_INSIDE: Final = re.compile(r"\$?\(\(|\$\[|\bprintf\s+-v")
_BRACED: Final = re.compile(r"\$\{[^}]*")
#: What runs a here-document or a quoted text as commands.
_RUNS_A_TEXT: Final = re.compile(
    r"(?<![\w.$-])(?:(?:ba|da|z|k)?sh|eval|source|ssh|su)(?![\w./-])|(?:\A|[\s;&|({])\.\s"
)
#: One value and nothing else on the line, with nothing computed or set inside it.
_PLAIN_VALUE: Final = re.compile(
    r"""(?P<name>[A-Za-z_]\w*)=(?P<value>(?:[\w./:,@%+-]|\$\w|\$\{\w+\}|'[^']*'"""
    r"""|"(?:[^"`\\$]|\$\w|\$\{\w+\})*")*)"""
)
_CONTINUES: Final = "\\"
_WORD: Final = re.compile(r"\w+")
_LAST_WORD: Final = "$_"
_MATCHES: Final = "=~"
_PARTS_OF_A_MATCH: Final = "BASH_REMATCH"
#: The last word or the exit status of the command in front.
_LAST_RESULT: Final = re.compile(r"\$(?:_(?!\w)|\?|\{[_?](?:\}|(?!\w)))")
_LAST_WORDS: Final = re.compile(r"\$(?:_(?!\w)|\{_(?!\w))")
_TAKES_A_STATUS: Final = frozenset({"[[", "[", "test", "case", "return", "local"})
_EXIT: Final = "exit"
_DIGIT: Final = "0"
#: A calculation that sets nothing and runs nothing.
_CALCULATES: Final = re.compile(r"\$\(\((?:[^()=+\-`\[]|\+(?!\+)|-(?!-))*\)\)")
_IN_FRONT_OF_A_PRINT: Final = frozenset({"then", "else", "do", "!", "{"})
_IN_FRONT_OF_A_TEST: Final = _IN_FRONT_OF_A_PRINT | {"if", "elif", "while", "until"}
#: A pattern, a bracket or a pipe: what is printed may name a file, or go to a program.
_MORE_THAN_A_PRINT: Final = re.compile(r"[*?\[(`|]")
_COMPUTES_INSIDE: Final = re.compile(r"\$\(|`")
_ESCAPED: Final = re.compile(r"\\.", re.DOTALL)
#: Where the first command of a line ends, and what the shell expands in front of that.
_FIRST_COMMAND: Final = re.compile(
    r"""(?P<ends>;|&&|\|\|)|'[^']*'|\\.|(?P<expands>"(?:[^"\\]|\\.)*"|[^'"\\;&|]+)|.""",
    re.DOTALL,
)
_BRACKETS: Final = re.compile(r"[(){}]")
_GOES_ON: Final = "|"
_NEXT_CASE: Final = ";;"
#: Stands for the commands of a line of a text that may be run: it changes what is behind it.
_TEXT_LINE: Final = "eval"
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
    is_closed = reaches_any_name(before) or reaches_any_name(edited)
    before, edited = _with_run_texts(before), _with_run_texts(edited)
    if before == edited:
        return Counter()
    if not _keeps_its_match(before, edited):
        return None
    was, now = _functions(before), _functions(edited)
    if _is_called_too_early(before, edited, was, now):
        return None
    if _is_gone_but_named(edited, was, now):
        return None
    holding = any_of(_holding_names(before, was) | _holding_names(edited, now))
    if not _keeps_its_result(before, edited, holding):
        return None
    old_lines, new_lines = _by_function(before, was), _by_function(edited, now)
    free: frozenset[str] = frozenset()
    if not is_closed:
        free = free_lines(old_lines, new_lines, lambda line: _matters(line, holding))
    old = _scopes(before, old_lines, holding, free)
    new = _scopes(edited, new_lines, holding, free)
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


def _keeps_its_match(before: Sequence[Line], edited: Sequence[Line]) -> bool:
    """Whether each line that stays and reads the parts of a match reads those of the same one."""
    return _keeps(before, edited, _by_match(before), _by_match(edited))


def _keeps_its_result(
    before: Sequence[Line], edited: Sequence[Line], holding: re.Pattern[str] | None
) -> bool:
    """Whether each line that stays and uses the result of the line in front keeps that line.

    One that only takes the status may stand behind another command, when the old one is gone.
    """
    old, new = _by_result(before, holding), _by_result(edited, holding)
    gone = Counter(before) - Counter(edited)
    replaced: Counter[Line] = Counter()
    for (line, front), times in (old - new).items():
        if gone[front] > 0 and _only_takes_the_status(line):
            replaced[line] += times
    return _keeps(before, edited, old, new, replaced)


def _keeps(
    before: Sequence[Line],
    edited: Sequence[Line],
    old: Counter[tuple[Line, Line]],
    new: Counter[tuple[Line, Line]],
    free: Counter[Line] | None = None,
) -> bool:
    """Whether each line that is in no added place has the same line to rely on as before.

    ``free`` says how often a line may rely on another one all the same.
    """
    added = Counter(edited) - Counter(before) + (free or Counter())
    for (line, _), times in (new - old).items():
        if added[line] < times:
            return False
        added[line] -= times
    return True


def _by_match(lines: Sequence[Line]) -> Counter[tuple[Line, Line]]:
    """The lines that read the parts of a match, each with the line in front that made it."""
    found: Counter[tuple[Line, Line]] = Counter()
    last = _END
    for line in lines:
        text, commands = line
        if commands.startswith(_COMMENT):
            continue
        matches = _MATCHES in text
        if _PARTS_OF_A_MATCH in text and not matches:
            found[line, last] += 1
        if matches:
            last = line
    return found


def _by_result(
    lines: Sequence[Line], holding: re.Pattern[str] | None
) -> Counter[tuple[Line, Line]]:
    """The lines that use the result of the command in front, each with the line it stands in."""
    found: Counter[tuple[Line, Line]] = Counter()
    # A text that is only handed on is expanded at once, by the line that hands it on.
    run = [line for line in lines if line[1] and not line[1].startswith(_COMMENT)]
    is_passed_on = False
    for at in range(len(run) - 1, -1, -1):
        line = run[at]
        # What a line prints is the last word for the line behind it.
        is_passed_on = _uses_the_last_result(line[0]) and (
            is_passed_on or not _does_the_same_for_each_result(line, holding)
        )
        if is_passed_on:
            found[line, run[at - 1] if at > 0 else _END] += 1
    return found


def _does_the_same_for_each_result(line: Line, holding: re.Pattern[str] | None) -> bool:
    """Whether a line does nothing with the result of the command in front, or only prints it.

    A digit in the place of the result shows what else there is: its question mark is no pattern.
    """
    text, commands = (_CALCULATES.sub(_DIGIT, _LAST_RESULT.sub(_DIGIT, part)) for part in line)
    if not _matters((text, commands), holding):
        return True
    first = _COMMAND_ENDS.split(commands, maxsplit=1)[0]
    words = first.split()
    while words and words[0] in _IN_FRONT_OF_A_PRINT:
        words = words[1:]
    return (
        bool(words)
        and words[0] in _PRINTS | {_EXIT}
        and _MORE_THAN_A_PRINT.search(first) is None
        and _COMPUTES_INSIDE.search(text) is None
        and not _sets_inside(text)
    )


def _only_takes_the_status(line: Line) -> bool:
    """Whether the first command of a line only tests the status, keeps it or hands it back."""
    text, commands = line
    if _LAST_WORDS.search(text) is not None or _COMPUTES_INSIDE.search(text) is not None:
        return False
    words = commands_begun(commands)
    first = next((word for word in words if word not in _IN_FRONT_OF_A_TEST), "")
    return first in _TAKES_A_STATUS or _ASSIGNS.match(first) is not None


def _uses_the_last_result(text: str) -> bool:
    """Whether the first command of a line does; a later one uses that of its own line."""
    if _LAST_RESULT.search(text) is None:
        return False
    for piece in _FIRST_COMMAND.finditer(text):
        if piece.lastgroup == "ends":
            return False
        if piece.lastgroup == "expands" and _LAST_RESULT.search(_ESCAPED.sub("", piece[0])):
            return True
    return False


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
    front = _Front(held, lasting)
    for line, is_held, holding in new:
        if line == _END:
            if not front.note_the_end():
                return None
        elif _reads(_Place(line, is_held, holding)):
            place = front.place_for(stood.get(line, []))
            if place is not None:
                front.note(place)
            elif put_in[line] > 0:
                put_in[line] -= 1
            else:
                return None
        if is_held and not front.put(line):
            return None
    return front.extra


class _Front:
    """The held lines in front of the place that is looked at, next to those of before."""

    def __init__(self, held: Sequence[Line], lasting: int) -> None:
        self._held = held
        self._lasting = lasting
        #: How many of the first lines of ``held`` stand here, in their order.
        self._matched = 0
        #: The branch each of them ended in: a line in another one does not run after it.
        self._reached = [0]
        self._branches = [0]
        self._next_branch = 1
        self._depth = 0
        #: The lines that stand here beside the matched ones.
        self._loose: Counter[Line] = Counter()
        #: Those of them in front of the last line that matters behind a call, once it is here.
        self._loose_in_front: Counter[Line] | None = None if lasting else Counter()
        #: The earliest place noted since the last line was put here.
        self._noted: int | None = None
        self.extra: Counter[Line] = Counter()

    def note_the_end(self) -> bool:
        """Remember what is new here for the lines behind a call; False when they lost one."""
        in_front = self._loose_in_front
        if in_front is None:
            return False
        behind = self._loose - in_front - Counter(self._held[self._matched :])
        self.extra |= in_front
        self.extra |= behind
        return True

    def place_for(self, places: list[int]) -> int | None:
        """The last of ``places`` that has what it had in front of it; it is taken out."""
        for at in range(bisect_right(places, self._matched) - 1, -1, -1):
            if self._reached[places[at]] == self._branches[-1]:
                return places.pop(at)
        return None

    def note(self, place: int) -> None:
        """Remember what stands here and did not stand in front of ``place``."""
        if self._noted is not None and self._noted <= place:
            return
        self._noted = place
        if self._loose or place < self._matched:
            self.extra |= self._loose + Counter(self._held[place : self._matched])

    def put(self, line: Line) -> bool:
        """Put a held line here; False when it closes a block that nothing opened."""
        self._noted = None
        self._follow(line[1])
        if (
            self._depth == 0
            and self._matched < len(self._held)
            and self._held[self._matched] == line
        ):
            self._matched += 1
            self._reached.append(self._branches[-1])
            if self._matched == self._lasting:
                self._loose_in_front = self._loose.copy()
            return True
        self._loose[line] += 1
        self._depth += blocks_left_open(line[1])
        return self._depth >= 0

    def _follow(self, commands: str) -> None:
        """Keep the branch that is open after a line."""
        changes = blocks_left_open(commands)
        for _ in range(changes):
            self._open()
        for _ in range(-changes):
            self._branches.pop()
            if not self._branches:
                self._open()
        if changes == 0 and _begins_another_branch(commands):
            self._branches.pop()
            self._open()

    def _open(self) -> None:
        self._branches.append(self._next_branch)
        self._next_branch += 1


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


def _with_run_texts(lines: list[Line]) -> list[Line]:
    """The lines; when the script runs a text, each line of a text is marked as a command.

    Which text is run is not asked: all of them keep their order then.
    """
    if not any(
        _RUNS_A_TEXT.search(commands) is not None
        for _, commands in lines
        if not commands.startswith(_COMMENT)
    ):
        return lines
    return [(text, commands or _TEXT_LINE) for text, commands in lines]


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


def _by_function(
    lines: Sequence[Line], functions: Sequence[_Function]
) -> dict[tuple[str, int], list[Line]]:
    """The lines of the script outside its functions, and those of each function."""
    inside = {at for function in functions for at in function.lines}
    twice = {function.name for function in functions if function.nth > 0}
    # Which definition counts depends on the place, when there is more than one.
    inside -= {function.lines.start for function in functions if function.name in twice}
    parts: dict[tuple[str, int], list[Line]] = {}
    parts[_SCRIPT] = [line for at, line in enumerate(lines) if at not in inside]
    for name, nth, whole in functions:
        parts[name, nth] = [lines[at] for at in whole]
    return parts


def _scopes(
    lines: Sequence[Line],
    parts: Mapping[tuple[str, int], Sequence[Line]],
    holding: re.Pattern[str] | None,
    free: frozenset[str],
) -> dict[tuple[str, int], list[_Place]]:
    has_trap = any(_TRAP in commands_begun(commands) for _, commands in lines)
    scopes = {scope: _places(part, holding, free) for scope, part in parts.items()}
    for scope, places in scopes.items():
        # What a function holds matters to the lines behind each call.
        if has_trap if scope == _SCRIPT else holding is not None and holding.fullmatch(scope[0]):
            places.append(_Place(_END, is_held=False, holding=holding))
    if has_trap or any(changes_other_names(line) for line in lines):
        # A trap may run between any two lines, and such a line may set any name.
        return scopes
    return {scope: _values_in_order(places) for scope, places in scopes.items()}


def _sets_inside(text: str) -> bool:
    return _SETS_INSIDE.search(text) is not None or any(
        "=" in inside for inside in _BRACED.findall(text)
    )


def _values_in_order(places: Sequence[_Place]) -> list[_Place]:
    """The places, each group of values that may change places in one fixed order."""
    ordered = list(places)
    group: list[int] = []
    names: set[str] = set()
    used: set[str] = set()
    for at, place in enumerate(places):
        value = _plain_value(places, at)
        if value is None:
            if place.is_held or _reads(place):
                _put_in_order(ordered, group)
                group, names, used = [], set(), set()
            continue
        name = value["name"]
        uses = set(_WORD.findall(value["value"])) if "$" in value["value"] else set()
        if name in names | used or not names.isdisjoint(uses):
            _put_in_order(ordered, group)
            group, names, used = [], set(), set()
        group.append(at)
        names.add(name)
        used |= uses
    _put_in_order(ordered, group)
    return ordered


def _plain_value(places: Sequence[_Place], at: int) -> re.Match[str] | None:
    if not places[at].is_held or (at > 0 and places[at - 1].line[0].endswith(_CONTINUES)):
        return None
    value = _PLAIN_VALUE.fullmatch(places[at].line[0])
    return None if value is None or _LAST_WORD in value["value"] else value


def _put_in_order(places: list[_Place], group: Sequence[int]) -> None:
    values = sorted((places[at] for at in group), key=lambda place: place.line)
    for at, place in zip(group, values, strict=True):
        places[at] = place


def _places(
    lines: Sequence[Line], holding: re.Pattern[str] | None, free: frozenset[str]
) -> list[_Place]:
    places = [
        _Place(line, _is_held(line, holding), holding)
        for line in lines
        if line[0] and not line[1].startswith(_COMMENT)
    ]
    printing = _printing_blocks(places)
    return [
        place._replace(is_held=False) if at in printing or place.line[0] in free else place
        for at, place in enumerate(places)
    ]


def _printing_blocks(places: Sequence[_Place]) -> set[int]:
    """The lines of each ``if`` block that only checks and prints, from its start to its end."""
    free: set[int] = set()
    opened: list[tuple[int, bool]] = []
    for at, place in enumerate(places):
        changes = blocks_left_open(place.line[1])
        prints = _only_checks_or_prints(place)
        if changes > 1 or changes < -1:
            return free
        if changes == 1:
            opened.append((at, prints))
        elif not opened:
            if changes == 0 and prints:
                free.add(at)
        else:
            start, all_print = opened.pop()
            if changes == 0:
                opened.append((start, all_print and prints))
            elif all_print and prints:
                free.update(range(start, at + 1))
            elif opened:
                opened[-1] = (opened[-1][0], False)
    return free


def _only_checks_or_prints(place: _Place) -> bool:
    text, commands = place.line
    words = set(commands_begun(commands))
    return (
        not _reads(place)
        and commands != ""
        and not moves(commands, place.holding)
        and words.isdisjoint(_NO_IF_WORDS | _SETS | _LEAVES)
        and _ASSIGNS.search(commands) is None
        and not _sets_inside(text)
        and _NEXT_CASE not in commands
        and not _leaves_a_bracket_open(commands)
    )


def _matters(line: Line, holding: re.Pattern[str] | None) -> bool:
    """Whether a line does more than print or check; a line of a text may be given to a program."""
    return not line[1] or _is_held(line, holding) or not _is_quiet(*line)


def _is_held(line: Line, holding: re.Pattern[str] | None) -> bool:
    text, commands = line
    words = set(commands_begun(commands))
    return (
        moves(commands, holding)
        or not words.isdisjoint(_BLOCK_WORDS | _SETS | _LEAVES)
        or _ASSIGNS.search(commands) is not None
        or _sets_inside(text)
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
        or _sets_inside(text)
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
