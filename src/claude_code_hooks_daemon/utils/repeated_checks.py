"""A check an Edit repeats further up in the function it stands in (GitHub #1222).

``if ! [[ "$n" =~ ... ]]; then fail "no name"; return 1; fi`` calls a function that a file read into
the script may define, so nothing here says what the call does. The same block further down in the
same function does the same thing, though, as long as nothing between the two changes the folder,
or sets a value that somebody else sees or that the block uses. From that block to its end the
function has to stand as it did, which tells a copy put further up from one put further down.
:func:`repeated_calls` names the calls of such added blocks; the caller judges every other added
line as before.

Known limits: what the called function does is not looked at; a file that is written between the
two places is not written when the block leaves first; a file that is read into the script may use a
name of the function that is not local.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import Final

from claude_code_hooks_daemon.utils.added_checks import (
    any_of,
    blocks_left_open,
    commands_begun,
    defined_names,
    joined_lines,
    moves,
)
from claude_code_hooks_daemon.utils.printing_functions import Line, function_bodies
from claude_code_hooks_daemon.utils.value_order import (
    changes_other_names,
    is_known_to_the_shell,
)

_COMMENT: Final = "#"
_IF: Final = "if"
_OTHER_BRANCH: Final = frozenset({"else", "elif"})
_PAIRS: Final = ((_IF, "fi"), ("do", "done"), ("case", "esac"))
_LEAVES: Final = re.compile(r"(?:return|exit)(?:[ \t]+\d+)?")
#: A call with plain or quoted words: no pattern, nothing computed, no value without quotes.
_CALL: Final = re.compile(r"(?P<name>[A-Za-z_][\w-]*)(?:[ \t]+[^\s$`*?\[\](){}<>|&;!~=\\]+)*")
#: Where the content of a quoted word was, in the commands of a line.
_COMPUTES: Final = re.compile(r"\$\(|`")
_NO_CALL: Final = frozenset(
    {
        *("if", "then", "elif", "else", "fi", "for", "select", "while", "until", "do", "done"),
        *("case", "esac", "function", "time", "coproc", "command", "builtin", "exec", "eval"),
        *("source", "set", "shopt", "cd", "pushd", "popd", "trap", "unset", "read", "mapfile"),
        *("readarray", "getopts", "let", "shift", "alias", "unalias", "declare", "typeset"),
        *("local", "export", "readonly", "enable", "hash", "umask", "wait", "return", "break"),
        *("continue",),
    }
)
#: What may run between the two places. A name the script defines itself is none of them.
_KNOWN: Final = frozenset(
    {
        *("if", "then", "elif", "else", "fi", "for", "while", "until", "do", "done", "!", "in"),
        *("case", "esac", "[[", "[", "test", "echo", "printf", "true", "false", ":", "local"),
        *("continue", "break", "return", "exit", "read"),
        *("cat", "cut", "tr", "sort", "uniq", "head", "tail", "wc", "grep", "ls", "stat"),
        *("basename", "dirname", "date", "seq", "diff", "cmp", "file", "sha256sum"),
    }
)
_ASSIGNS: Final = re.compile(r"(?P<name>[A-Za-z_]\w*)\+?=")
_SETS_OTHERWISE: Final = re.compile(r"\$?\(\(|\$\[|\bprintf\s+-v|\$\{[^}]*=|\w\[[^\]]*\]\+?=")
_LOOP: Final = re.compile(r"(?<![\w$-])for\s+(?P<name>[A-Za-z_]\w*)")
_READ: Final = re.compile(r"(?<![\w$./-])read(?P<words>(?:\s+[^\s;&|<>]+)*)")
_OPTIONS_OF_READ: Final = frozenset({"-r"})
_LOCAL: Final = re.compile(r"(?<![\w$./-])local(?P<words>(?:\s+[^\s;&|<>]+)+)")
_WORD: Final = re.compile(r"\w+")
_RUNS_A_TEXT: Final = re.compile(r"(?<![\w$./-])(?:eval|trap)(?![\w./=-])")
_INDIRECT: Final = "${!"
_MATCHES: Final = "=~"
_PARTS_OF_A_MATCH: Final = "BASH_REMATCH"
#: Behind these a match in front may not have been made.
_ENDS_A_BRANCH: Final = frozenset({"else", "elif", "fi", "done", "esac", "function"})
_NAME: Final = re.compile(r"[A-Za-z_]\w*")


def repeated_calls(before: Sequence[Line], edited: Sequence[Line]) -> Counter[Line]:
    """The calls in added blocks that stood further down in the same function already."""
    calls: Counter[Line] = Counter()
    before, edited = joined_lines(before), joined_lines(edited)
    if any(_may_run_or_name_anything(line) for line in edited):
        return calls
    stood, bodies = function_bodies(before), function_bodies(edited)
    moving = any_of(defined_names(edited))
    for name, body in bodies.items():
        old = Counter(_texts(stood.get(name, ())))
        blocks = _blocks(body)
        added = Counter(_texts(body)) - old
        for at, block in enumerate(blocks):
            text = tuple(body[line] for line in block)
            if old[text] == 0 or added[text] == 0:
                continue
            found = _calls_that_leave(text)
            again = next((other for other in blocks[at + 1 :] if _same(body, block, other)), None)
            if not found or again is None or not _ends_with(stood[name], body[again.start :]):
                continue
            between = body[block.stop : again.start]
            names = _names_set(between, moving)
            if names is None or not _nobody_else_sees(names, edited, body, text):
                continue
            if _makes_a_match(between) and _reads_a_match_outside(edited, body):
                continue
            calls += found
            added[text] -= 1
    return calls


def _may_run_or_name_anything(line: Line) -> bool:
    """Whether a line runs a text, or may read or set a name that it does not write out."""
    text, commands = line
    if commands.startswith(_COMMENT):
        return False
    return (
        _INDIRECT in text or _RUNS_A_TEXT.search(commands) is not None or changes_other_names(line)
    )


def _same(body: Sequence[Line], one: range, other: range) -> bool:
    return [body[at] for at in one] == [body[at] for at in other]


def _ends_with(body: Sequence[Line], end: Sequence[Line]) -> bool:
    return list(body[-len(end) :]) == list(end)


def _texts(body: Sequence[Line]) -> Iterator[tuple[Line, ...]]:
    for block in _blocks(body):
        yield tuple(body[at] for at in block)


def _blocks(body: Sequence[Line]) -> list[range]:
    """The blocks with ``if`` on lines of their own that stand in no other block of ``body``."""
    blocks: list[range] = []
    depth = start = 0
    for at, (_, commands) in enumerate(body):
        if commands.startswith(_COMMENT):
            continue
        opens = sum(blocks_left_open(commands, *pair) for pair in _PAIRS)
        opens += commands.count("{") - commands.count("}")
        opens += _round_ones(commands)
        if depth == 0:
            start = at
        depth += opens
        if depth < 0:
            return []
        begins = next(commands_begun(body[start][1]), "")
        if depth == 0 and at > start and begins == _IF and commands == "fi":
            blocks.append(range(start, at + 1))
    return blocks if depth == 0 else []


def _round_ones(commands: str) -> int:
    """The brackets left open; one that ends the pattern of a case is none."""
    return max(commands.count("(") - commands.count(")"), 0)


def _calls_that_leave(block: Sequence[Line]) -> Counter[Line]:
    """The calls of a block each branch of which ends by leaving; none when one does not."""
    calls: Counter[Line] = Counter()
    last = ""
    for text, commands in block[1:]:
        words = set(commands_begun(commands))
        if commands == "fi" or not words.isdisjoint(_OTHER_BRANCH):
            if _LEAVES.fullmatch(last) is None:
                return Counter()
            last = ""
            continue
        if not commands or commands.startswith(_COMMENT) or words == {"then"}:
            continue
        last = commands
        call = _CALL.fullmatch(commands)
        if call is None or _LEAVES.fullmatch(commands) is not None:
            continue
        if call["name"] not in _NO_CALL and _COMPUTES.search(text) is None:
            calls[text, commands] += 1
    return calls


def _names_set(between: Sequence[Line], own: re.Pattern[str] | None) -> set[str] | None:
    """The names the lines set; None when they may do more than that.

    ``own`` finds the functions of the script: a call of one is not read here.
    """
    names: set[str] = set()
    for text, commands in between:
        if commands.startswith(_COMMENT):
            continue
        if not commands or _COMPUTES.search(text) is not None or moves(commands, own):
            return None
        if _SETS_OTHERWISE.search(text) is not None:
            return None
        for word in commands_begun(commands):
            assigns = _ASSIGNS.match(word)
            if assigns is not None:
                names.add(assigns["name"])
            elif word not in _KNOWN:
                return None
        names.update(found["name"] for found in _LOOP.finditer(commands))
        for found in _READ.finditer(commands):
            words = [word for word in found["words"].split() if word not in _OPTIONS_OF_READ]
            if not words or any(_NAME.fullmatch(word) is None for word in words):
                return None
            names.update(words)
    return names


def _nobody_else_sees(
    names: set[str], script: Sequence[Line], body: Sequence[Line], block: Sequence[Line]
) -> bool:
    """Whether each name is a local one, or stands in the function only, and not in the block."""
    if any(is_known_to_the_shell(name) for name in names):
        return False
    if not names.isdisjoint(_words(block)):
        return False
    within = _count(body)
    everywhere = _count(script)
    return all(name in _made_local(body) or within[name] == everywhere[name] for name in names)


def _made_local(body: Sequence[Line]) -> set[str]:
    """The names a line of the function itself, in no block, makes local in front of all else."""
    found: set[str] = set()
    used: set[str] = set()
    depth = 0
    for text, commands in body:
        if commands.startswith(_COMMENT):
            continue
        local = _LOCAL.match(commands)
        if local is not None and depth == 0:
            words = (_NAME.match(word) for word in local["words"].split())
            found |= {word[0] for word in words if word is not None} - used
        used |= set(_WORD.findall(text))
        depth += sum(blocks_left_open(commands, *pair) for pair in _PAIRS)
    return found


def _makes_a_match(lines: Sequence[Line]) -> bool:
    return any(_MATCHES in text for text, _ in lines)


def _reads_a_match_outside(script: Sequence[Line], body: Sequence[Line]) -> bool:
    """Whether a line outside ``body`` reads the parts of a match that it does not surely make."""
    size = len(body)
    starts = (at for at in range(len(script) - size + 1) if list(script[at : at + size]) == [*body])
    start = next(starts, None)
    if start is None:
        return True
    is_made = False
    for at, (text, commands) in enumerate(script):
        if commands.startswith(_COMMENT):
            continue
        begun = set(commands_begun(commands))
        is_inside = start <= at < start + size
        if is_inside or commands.endswith("{") or commands.startswith("}"):
            is_made = False
        if not begun.isdisjoint(_ENDS_A_BRANCH):
            is_made = False
        if is_inside:
            continue
        if _MATCHES in text:
            is_made = _surely_makes_a_match(text)
        if _PARTS_OF_A_MATCH in text and not is_made:
            return True
    return False


def _surely_makes_a_match(text: str) -> bool:
    """Whether the match of a line is made whenever the lines behind it, or its rest, run.

    ``if [[ -n $a && $a =~ b ]]`` counts, for the lines of that branch: with a first half that
    is false they do not run. A match that fails leaves no old parts.
    """
    front = text.partition(_MATCHES)[0]
    if "||" in front or ";" in front or _PARTS_OF_A_MATCH in front:
        return False
    return "&&" not in front or (front.startswith((_IF, "elif")) and "!" not in front)


def _count(lines: Sequence[Line]) -> Mapping[str, int]:
    return Counter(word for text, _ in lines for word in _WORD.findall(text))


def _words(lines: Sequence[Line]) -> set[str]:
    return {word for text, _ in lines for word in _WORD.findall(text)}


__all__ = ["repeated_calls"]
