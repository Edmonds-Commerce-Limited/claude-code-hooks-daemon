"""The lines an Edit adds to a shell script, where they leave the other lines as they were (#1203).

A check that is added beside lines that stay may still change what those lines do: a block can
be put around one of them, and a ``return`` in front of one keeps it from running. The caller
judges what the added lines say; this module says whether they stand apart from the rest.

Known limit: a line that stays and sets a value may be skipped by a ``return`` in front of it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from typing import Final

from claude_code_hooks_daemon.utils.printing_functions import Line, function_bodies

_IF: Final = "if"
_FI: Final = "fi"
_DO: Final = "do"
_DONE: Final = "done"
_COMMENT: Final = "#"
_AND_OR: Final = ("&&", "||")
#: Words that belong to a block somebody opened on another line, when they begin a line.
_INSIDE_A_BLOCK: Final = frozenset({"then", "elif", "else", _FI})
#: Words behind which another command begins.
_BEFORE_A_COMMAND: Final = _INSIDE_A_BLOCK | {_IF, _DO, "while", "until", "!", "time"}
_TOKEN: Final = re.compile(r"[;&|(){}]|[^\s;&|(){}]+")
_OPERATORS: Final = frozenset(";&|(){}")
_LEAVES: Final = frozenset({"return", "break", "continue"})
_OPENS: Final = re.compile(r"(?<![\w$])\{(?=\s|\Z)")
_CLOSES: Final = re.compile(r"(?<![^\s;])\}(?=[\s;&|)]|\Z)")
_BEGINS_A_FUNCTION: Final = re.compile(
    r"(?:function\s+[A-Za-z_][\w-]*(?:\s*\(\s*\))?|(?P<name>[A-Za-z_][\w-]*)\s*\(\s*\))\s*\{\Z"
)
_DEFINED_NAME: Final = re.compile(r"\bfunction\s+(?P<word>[\w-]+)|(?P<name>[\w-]+)\s*\(\s*\)")
#: What changes the folder, or how a pattern is read, for the lines that run after it.
_MOVES: Final = re.compile(
    r"(?<![\w$./-])(?:cd|pushd|popd|eval|source|set|shopt)(?![\w./=-])|(?:\A|[\s;&|({])\.\s"
)


def lines_added_beside(before: Sequence[Line], edited: Sequence[Line]) -> Counter[Line] | None:
    """The lines ``edited`` has and ``before`` has not; None when they change what others do.

    A line that ends in ``&&`` or ``||`` is one line with the next.
    """
    before, edited = joined_lines(before), joined_lines(edited)
    added = Counter(edited) - Counter(before)
    if not added:
        return added
    window = changed_window(before, edited)
    loose = _outside_whole_blocks(before, edited, added, window)
    if loose is None or any(_is_part_of_a_block(commands) for _, commands in loose):
        return None
    if skips_a_move(edited, added, window):
        return None
    return added


def joined_lines(lines: Sequence[Line]) -> list[Line]:
    joined: list[Line] = []
    goes_on = False
    for text, commands in lines:
        if goes_on and commands.startswith(_COMMENT):
            continue
        if goes_on:
            first_text, first_commands = joined.pop()
            text, commands = f"{first_text} {text}", f"{first_commands} {commands}"
        joined.append((text, commands))
        goes_on = commands.endswith(_AND_OR) and not commands.startswith(_COMMENT)
    return joined


def changed_window(before: Sequence[Line], edited: Sequence[Line]) -> range:
    """The lines of ``edited`` between what both begin with and what both end with."""
    most = min(len(before), len(edited))
    start = 0
    while start < most and before[start] == edited[start]:
        start += 1
    same = 0
    while same < most - start and before[-1 - same] == edited[-1 - same]:
        same += 1
    return range(start, len(edited) - same)


def commands_begun(commands: str) -> Iterator[str]:
    """Each word of a line that stands where a command, or a word of a block, begins."""
    if commands.startswith(_COMMENT):
        return
    begins = True
    for found in _TOKEN.finditer(commands):
        word = found[0]
        if word in _OPERATORS:
            begins = True
            continue
        if begins:
            yield word
        begins = begins and word in _BEFORE_A_COMMAND


def blocks_left_open(commands: str, opens: str = _IF, closes: str = _FI) -> int:
    words = list(commands_begun(commands))
    return words.count(opens) - words.count(closes)


def _is_part_of_a_block(commands: str) -> bool:
    first = next(commands_begun(commands), "")
    return first in _INSIDE_A_BLOCK or blocks_left_open(commands) != 0


def _blocks(lines: Sequence[Line]) -> list[range]:
    """The blocks from a line with ``if`` to the one with its ``fi``, the outer ones first."""
    blocks: list[range] = []
    opened: list[int] = []
    for at, (_, commands) in enumerate(lines):
        change = blocks_left_open(commands)
        if change > 0:
            opened += [at] * change
        for _ in range(-change):
            if not opened:
                return []
            blocks.append(range(opened.pop(), at + 1))
    return sorted(blocks, key=lambda block: (block.start, -block.stop))


def _outside_whole_blocks(
    before: Sequence[Line], edited: Sequence[Line], added: Counter[Line], window: range
) -> Counter[Line] | None:
    """The ``added`` lines in no block that is added as a whole.

    None when such a block is added and the other lines do not stand in the order they had.
    """
    loose = added.copy()
    gone: set[int] = set()
    for block in _blocks(edited):
        if block.start in gone or block.stop <= window.start or block.start >= window.stop:
            continue
        inside = Counter(edited[at] for at in block)
        if inside <= loose:
            loose -= inside
            gone.update(block)
    if gone:
        rest = Counter(loose)
        stayed: list[Line] = []
        for at, line in enumerate(edited):
            if at in gone:
                continue
            if rest[line] > 0 and at in window:
                rest[line] -= 1
            else:
                stayed.append(line)
        old = iter(before)
        if not all(line in old for line in stayed):
            return None
    return loose


def skips_a_move(edited: Sequence[Line], added: Counter[Line], window: range) -> bool:
    """Whether an added line may leave a function or a loop in front of a line that moves on."""
    leaving = [
        at
        for at in window
        if edited[at] in added and not _LEAVES.isdisjoint(commands_begun(edited[at][1]))
    ]
    if not leaving:
        return False
    moving = _moving_names(edited)
    ends = _function_ends(edited)
    starts = _loop_starts(edited)
    return any(
        moves(edited[skipped][1], moving)
        for at in leaving
        for skipped in range(starts[at], ends[at])
    )


def moves(commands: str, moving: re.Pattern[str] | None) -> bool:
    if commands.startswith(_COMMENT):
        return False
    return _MOVES.search(commands) is not None or (
        moving is not None and moving.search(commands) is not None
    )


def _moving_names(lines: Sequence[Line]) -> re.Pattern[str] | None:
    """The functions of the script that may change the folder, or that cannot be read."""
    bodies = function_bodies(lines)
    if not any(moves(commands, None) for _, commands in lines):
        return None
    names = defined_names(lines) - bodies.keys()
    while True:
        pattern = any_of(names)
        more = {
            name
            for name, body in bodies.items()
            if name not in names and any(moves(commands, pattern) for _, commands in body)
        }
        if not more:
            return pattern
        names |= more


def defined_names(lines: Sequence[Line]) -> set[str]:
    """Every name the script defines as a function, in whatever form."""
    return {
        found["word"] or found["name"]
        for _, commands in lines
        if not commands.startswith(_COMMENT)
        for found in _DEFINED_NAME.finditer(commands)
    }


def any_of(names: set[str]) -> re.Pattern[str] | None:
    if not names:
        return None
    return re.compile(rf"(?<![\w-])(?:{'|'.join(map(re.escape, sorted(names)))})(?![\w-])")


def _loop_starts(lines: Sequence[Line]) -> list[int]:
    """For each line where the outermost loop around it begins; the line itself without one.

    What leaves a loop skips the front of its body too, on every turn that does not come.
    """
    starts = list(range(len(lines)))
    opened: list[int] = []
    for at, (_, commands) in enumerate(lines):
        if opened:
            starts[at] = opened[0]
        change = blocks_left_open(commands, _DO, _DONE)
        opened += [at] * change
        del opened[max(0, len(opened) + min(change, 0)) :]
    return starts


def _function_ends(lines: Sequence[Line]) -> list[int]:
    """For each line where the function around it ends; the end of the script without one."""
    ends = [len(lines)] * len(lines)
    opened: list[tuple[int, bool]] = []
    for at, (_, commands) in enumerate(lines):
        if commands.startswith(_COMMENT):
            continue
        marks = sorted(
            [(found.start(), True) for found in _OPENS.finditer(commands)]
            + [(found.start(), False) for found in _CLOSES.finditer(commands)]
        )
        for _, opens in marks:
            if opens:
                opened.append((at, _BEGINS_A_FUNCTION.fullmatch(commands) is not None))
                continue
            if not opened:
                return [len(lines)] * len(lines)
            start, is_function = opened.pop()
            if is_function:
                # An inner function ends first, so what it set stays.
                for inside in range(start, at):
                    ends[inside] = min(ends[inside], at)
    return ends if not opened else [len(lines)] * len(lines)


__all__ = [
    "any_of",
    "blocks_left_open",
    "changed_window",
    "commands_begun",
    "defined_names",
    "joined_lines",
    "lines_added_beside",
    "moves",
    "skips_a_move",
]
