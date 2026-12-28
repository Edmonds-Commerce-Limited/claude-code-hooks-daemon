"""The folders a shell script gives to a star behind a variable, as in ``"$d"/*`` (GitHub #1228).

:func:`spelled_out` reads the script from its first line on, as bash would, with every value a
variable may hold at each place: the branches of a block add up, a value set at the same level
replaces the one before, a loop runs a second time with what its body left, and a function is
read where it is called. It returns copies of the script with such a folder written out, for the
caller to judge: this module judges nothing.

A value that is no plain text gives nothing. So does a script that cannot be read, one with more
than :data:`MAX_VALUES` values for a word, and one that takes more than :data:`MAX_STEPS`.

Known limits: a value handed on through a second variable, ``d+=``, ``${d:-.}``, and what a text
that is run, another file or a name defined twice sets.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.assigned_variables import plain_value, value_end

MAX_VALUES: Final = 8
MAX_DEPTH: Final = 4
MAX_STEPS: Final = 20_000

_NAME: Final = r"[A-Za-z_]\w*"
_READ: Final = re.compile(
    rf"(?:\"\$(?:\{{(?P<a>{_NAME})\}}|(?P<b>{_NAME}))\"|\$(?:\{{(?P<c>{_NAME})\}}|(?P<d>{_NAME})))"
    r"(?=/[^\s;&|()<>\"'`$]*(?P<star>[*?\[]))"
)
_STAR: Final = re.compile(r"[*?\[]")
_WORD: Final = re.compile(r"[^\s;&|()<>]+")
_COMMAND_END: Final = re.compile(r"[;&()|]|(?<!\\)\n")
_ASSIGNS: Final = re.compile(rf"({_NAME})(\+?)=")
_DEFINES: Final = re.compile(
    r"(?:function\s+(?P<word>[\w-]+)(?:\s*\(\s*\))?|(?P<name>[\w-]+)\s*\(\s*\))\s*\{(?=\s)"
)
_FOR: Final = re.compile(rf"(?:for|select)\s+(?P<name>{_NAME})(?P<given>\s+in\b)?")
_CASE: Final = re.compile(r"case\s+[^\n]*?\s+in(?=\s)")
_BLANKS: Final = " \t\n"
_DECLARES: Final = frozenset({"declare", "typeset", "local", "export", "readonly"})
_MAKES_LOCAL: Final = frozenset({"declare", "typeset", "local"})
_TAKES_INPUT: Final = frozenset({"read", "mapfile", "readarray", "unset", "getopts"})

#: What a name may hold; None stands for a value that cannot be read.
_Values = frozenset[str | None]
_State = dict[str, _Values]
_UNKNOWN: Final[_Values] = frozenset({None})


class ReadWord(NamedTuple):
    """A word with a star behind a variable: where the variable stands, its name, its line."""

    start: int
    end: int
    name: str
    line: str


class Spelled(NamedTuple):
    """A copy of a script with folders written out, and the lines that hold one."""

    script: str
    lines: str


class _Set(NamedTuple):
    name: str
    values: _Values
    is_local: bool


class _Read(NamedTuple):
    at: int


class _Call(NamedTuple):
    name: str


class _Branches(NamedTuple):
    arms: list[list[_Node]]
    #: Whether one of the arms always runs.
    is_complete: bool


class _Loop(NamedTuple):
    body: list[_Node]


class _Apart(NamedTuple):
    """What runs in a shell of its own."""

    body: list[_Node]


_Node = _Set | _Read | _Call | _Branches | _Loop | _Apart


class _NotReadable(Exception):
    """The script cannot be read, or takes too long to read."""


@dataclass
class _Frame:
    """A block that is open: what closes it, and where its commands go."""

    kind: str
    nodes: list[_Node]
    arms: list[list[_Node]] = field(default_factory=list)
    is_complete: bool = False
    name: str = ""


def _read_words(script: str, code: str) -> list[ReadWord]:
    """The words of ``script`` with a star, outside quotes, behind a variable and a slash."""
    return [
        ReadWord(
            found.start(),
            found.end(),
            next(filter(None, found.group("a", "b", "c", "d"))),
            _line_around(script, found.start()),
        )
        for found in _READ.finditer(script)
        if code[found.start("star")] == script[found.start("star")]
    ]


def _line_around(script: str, at: int) -> str:
    end = script.find("\n", at)
    return script[script.rfind("\n", 0, at) + 1 : len(script) if end < 0 else end].strip()


class _Reader:
    """Reads a script into its blocks. ``code`` is ``script`` with quoted text blanked."""

    def __init__(self, script: str, code: str, words: Sequence[ReadWord]) -> None:
        self._script, self._code = script, code
        self._starts = [word.start for word in words]
        self._next_read = 0
        self.nodes: list[_Node] = []
        self.functions: dict[str, list[_Node]] = {}
        self._twice: set[str] = set()
        self._frames = [_Frame("", self.nodes)]
        self._read()

    def _read(self) -> None:
        at = 0
        while at < len(self._code):
            at = self._command(at)
        if len(self._frames) != 1:
            raise _NotReadable
        for name in self._twice:
            self.functions.pop(name, None)

    @property
    def _top(self) -> _Frame:
        return self._frames[-1]

    def _command(self, at: int) -> int:
        """Read what begins at ``at``; the place behind it."""
        code = self._code
        if code[at] in _BLANKS or code[at] == "\\":
            return at + 1
        if code[at] == "#" and (at == 0 or code[at - 1] in " \t\n;&|()"):
            end = code.find("\n", at)
            return len(code) if end < 0 else end
        if self._top.kind == "pattern":
            return self._pattern(at)
        if code.startswith((";;", ";&"), at) and self._top.kind == "arm":
            self._top.kind = "pattern"
            return at + 2 + code.startswith("&", at + 2)
        if code[at] == "(":
            self._frames.append(_Frame("(", []))
            return at + 1
        if code[at] == ")":
            self._top_must_be("(")
            body = self._frames.pop().nodes
            self._top.nodes.append(_Apart(body))
            return at + 1
        if code[at] in ";&|<>":
            return at + 1
        defines = _DEFINES.match(code, at)
        if defines is not None:
            self._frames.append(_Frame("{", [], name=defines["word"] or defines["name"]))
            return defines.end()
        word = _WORD.match(code, at)
        if word is None:
            return at + 1
        return self._word(word[0], at, word.end())

    def _top_must_be(self, *kinds: str) -> None:
        if self._top.kind not in kinds:
            raise _NotReadable

    def _pattern(self, at: int) -> int:
        """Read up to the arm of a ``case``, or its end."""
        code = self._code
        if re.compile(r"esac(?![\w-])").match(code, at) is not None:
            return self._word("esac", at, at + 4)
        end = code.find(")", at)
        if end < 0:
            raise _NotReadable
        if self._script[at:end].strip().lstrip("(").strip() == "*":
            self._top.is_complete = True
        self._top.kind = "arm"
        self._new_arm()
        return end + 1

    def _new_arm(self) -> None:
        self._top.nodes = []
        self._top.arms.append(self._top.nodes)

    def _word(self, word: str, at: int, end: int) -> int:
        """Read the command, or the word of a block, that begins with ``word``."""
        top = self._top
        if word == "if":
            # Its test runs always, so it belongs to what stands around the block.
            self._frames.append(_Frame("if", top.nodes))
        elif word in ("then", "else"):
            self._top_must_be("if")
            top.is_complete = word == "else"
            self._new_arm()
        elif word == "elif":
            self._top_must_be("if")
            top.nodes = self._frames[-2].nodes
        elif word in ("fi", "esac"):
            self._top_must_be(*(("if",) if word == "fi" else ("pattern", "arm")))
            closed = self._frames.pop()
            self._top.nodes.append(_Branches(closed.arms, closed.is_complete))
        elif word in ("while", "until"):
            self._frames.append(_Frame("do", []))
        elif word in ("for", "select"):
            return self._for(at)
        elif word == "done":
            self._top_must_be("do")
            body = self._frames.pop().nodes
            self._top.nodes.append(_Loop(body))
        elif word == "case":
            found = _CASE.match(self._code, at)
            if found is None:
                raise _NotReadable
            self._frames.append(_Frame("pattern", []))
            return found.end()
        elif word == "{":
            self._frames.append(_Frame("{", top.nodes))
        elif word == "}":
            self._close_group()
        elif word not in ("do", "!", "time"):
            return self._simple(at)
        return end

    def _close_group(self) -> None:
        self._top_must_be("{")
        closed = self._frames.pop()
        if closed.name in self.functions:
            self._twice.add(closed.name)
        elif closed.name:
            self.functions[closed.name] = closed.nodes

    def _end_of(self, at: int) -> int:
        found = _COMMAND_END.search(self._code, at)
        return len(self._code) if found is None else found.start()

    def _add_reads(self, end: int) -> None:
        while self._next_read < len(self._starts) and self._starts[self._next_read] < end:
            self._top.nodes.append(_Read(self._next_read))
            self._next_read += 1

    def _for(self, at: int) -> int:
        found = _FOR.match(self._code, at)
        end = self._end_of(at)
        self._add_reads(end)
        values = _UNKNOWN
        if found is None:
            self._frames.append(_Frame("do", []))
            return end
        if found["given"]:
            values = frozenset(plain for _, plain in self._plain_words(found.end(), end))
        self._frames.append(_Frame("do", [_Set(found["name"], values or _UNKNOWN, False)]))
        return end

    def _plain_words(self, at: int, end: int) -> Iterable[tuple[int, str | None]]:
        """Each word from ``at`` to ``end``: where it begins, and its text when it is plain."""
        while True:
            while at < end and self._code[at] in " \t\\\n":
                at += 1
            if at >= end:
                return
            yield at, _plain_text(self._script, at)
            at = max(value_end(self._script, at), at + 1)

    def _simple(self, at: int) -> int:
        """Read a command with its words: what it sets, and the function it may call."""
        end = self._end_of(at)
        self._add_reads(end)
        words = list(self._plain_words(at, end))
        given: list[_Node] = []
        while words:
            sets = self._assignment(words[0][0], is_local=False)
            if sets is None:
                break
            given.append(sets)
            words = words[1:]
        if not words:
            self._top.nodes.extend(given)
            return end
        # With a command behind them, the values are given to that command only.
        name = words[0][1] or ""
        arguments = words[1:]
        if name in _DECLARES:
            for start, plain in arguments:
                sets = self._assignment(start, is_local=name in _MAKES_LOCAL)
                if sets is not None:
                    self._top.nodes.append(sets)
                elif name in _MAKES_LOCAL and plain and re.fullmatch(_NAME, plain):
                    self._top.nodes.append(_Set(plain, _UNKNOWN, True))
        elif name in _TAKES_INPUT or (name == "printf" and "-v" in {p for _, p in arguments}):
            self._top.nodes.extend(
                _Set(plain, _UNKNOWN, False)
                for _, plain in arguments
                if plain and re.fullmatch(_NAME, plain)
            )
        elif name:
            self._top.nodes.append(_Call(name))
        return end

    def _assignment(self, at: int, *, is_local: bool) -> _Set | None:
        found = _ASSIGNS.match(self._code, at)
        if found is None:
            return None
        behind = found.end()
        is_plain = not found[2] and not self._code.startswith("(", behind)
        value = _plain_text(self._script, behind) if is_plain else None
        return _Set(found[1], frozenset({value}), is_local)


def _plain_text(script: str, at: int) -> str | None:
    """The text of the word at ``at``; None when it is empty or holds something computed."""
    word = script[at : value_end(script, at)]
    if "$" in word or "`" in word:
        return None
    return plain_value(script, at) or None


def _joined(states: Iterable[_State]) -> _State:
    joined: _State = {}
    for state in states:
        for name, values in state.items():
            joined[name] = joined.get(name, frozenset()) | values
    return joined


class _Run:
    """Goes through what was read with the values each name may hold."""

    def __init__(self, reader: _Reader, words: Sequence[ReadWord]) -> None:
        self._names = [word.name for word in words]
        self._functions = reader.functions
        self._steps = 0
        self._called: set[str] = set()
        self._outside: _State = {}
        self.values: list[set[str | None]] = [set() for _ in words]
        self._go(reader.nodes, {}, ())
        # A function that nothing here calls is there for another file, which reads this one in.
        for name in list(self._functions):
            if name not in self._called:
                self._go(self._functions[name], dict(self._outside), (name,))

    def _go(self, nodes: Sequence[_Node], state: _State, calls: tuple[str, ...]) -> _State:
        """The values behind ``nodes``, which begin with ``state``; ``state`` itself may change."""
        for node in nodes:
            self._steps += 1
            if self._steps > MAX_STEPS:
                raise _NotReadable
            match node:
                case _Set(name, values, _):
                    state[name] = values
                    if not calls:
                        self._outside[name] = self._outside.get(name, frozenset()) | values
                case _Read(at):
                    self.values[at] |= state.get(self._names[at], frozenset())
                case _Call(name):
                    state = self._call(name, state, calls)
                case _Branches(arms, is_complete):
                    ends = [self._go(arm, dict(state), calls) for arm in arms]
                    state = _joined(ends if is_complete else [state, *ends])
                case _Loop(body):
                    once = _joined([state, self._go(body, dict(state), calls)])
                    state = _joined([once, self._go(body, dict(once), calls)])
                case _Apart(body):
                    self._go(body, dict(state), calls)
        return state

    def _call(self, name: str, state: _State, calls: tuple[str, ...]) -> _State:
        body = self._functions.get(name)
        if body is None:
            return state
        self._called.add(name)
        if name in calls or len(calls) >= MAX_DEPTH:
            return state
        after = self._go(body, dict(state), (*calls, name))
        for own in _local_names(body):
            after.pop(own, None)
            if own in state:
                after[own] = state[own]
        return after


def _local_names(nodes: Iterable[_Node]) -> set[str]:
    names: set[str] = set()
    for node in nodes:
        match node:
            case _Set(name, _, True):
                names.add(name)
            case _Branches(arms, _):
                names |= {name for arm in arms for name in _local_names(arm)}
            case _Loop(body):
                names |= _local_names(body)
            case _:
                continue
    return names


def folders_read(script: str, code: str) -> list[tuple[ReadWord, tuple[str, ...]]]:
    """Each word with a star behind a variable, with the plain folders the variable may hold.

    ``code`` is ``script`` with quoted text and here-documents blanked, of the same length.
    """
    words = _read_words(script, code)
    if not words:
        return []
    try:
        found = _Run(_Reader(script, code, words), words).values
    except _NotReadable:
        return []
    return [
        (word, tuple(sorted(value for value in values if value is not None)))
        for word, values in zip(words, found, strict=True)
        if len(values) <= MAX_VALUES
    ]


def spelled_out(script: str, code: str, stood: Counter[tuple[str, str, str]]) -> list[Spelled]:
    """Copies of ``script`` in which each such word stands with its next folder.

    ``stood`` holds what :func:`folders_named` gave for the script before an edit: a word that
    had this folder already is left as it is written.
    """
    left = stood.copy()
    fresh: list[tuple[ReadWord, list[str]]] = []
    for word, folders in folders_read(script, code):
        new: list[str] = []
        for folder in folders:
            known = (word.line, word.name, folder)
            if left[known] > 0:
                left[known] -= 1
            else:
                new.append(folder)
        fresh.append((word, new))
    copies: list[Spelled] = []
    for turn in range(max((len(new) for _, new in fresh), default=0)):
        parts: list[str] = []
        lines: list[str] = []
        at = 0
        for word, new in fresh:
            if turn < len(new):
                parts += [script[at : word.start], new[turn]]
                lines.append(_spelled_line(script, word, new[turn]))
                at = word.end
        copies.append(Spelled("".join(parts) + script[at:], "\n".join(lines)))
    return copies


def _spelled_line(script: str, word: ReadWord, folder: str) -> str:
    start = script.rfind("\n", 0, word.start) + 1
    end = script.find("\n", word.end)
    behind = script[word.end : len(script) if end < 0 else end]
    return (script[start : word.start] + folder + behind).strip()


def folders_named(script: str, code: str) -> Counter[tuple[str, str, str]]:
    """How often each line reads a star behind a variable that holds a folder."""
    return Counter(
        (word.line, word.name, folder)
        for word, folders in folders_read(script, code)
        for folder in folders
    )


__all__ = ["MAX_VALUES", "ReadWord", "Spelled", "folders_named", "folders_read", "spelled_out"]
