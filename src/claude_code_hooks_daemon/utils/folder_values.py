"""The folders a shell script gives to a star behind a variable, as in ``"$d"/*`` (GitHub #1228).

:func:`spelled_out` reads the script from its first line on, as bash would, with every value a
variable may hold at each place: the branches of a block add up, a value set at the same level
replaces the one before, a loop runs a second time with what its body left, and a function is
read where it is called. What stands in front of an ``exit`` gives nothing to the lines behind its
block, and in front of a ``return`` only to those behind the call. :func:`spelled_out` returns
copies of the script with such a folder written out, for the caller to judge: this module judges
nothing.

A value that is no plain text gives nothing. So does a script that cannot be read, one with more
than :data:`MAX_VALUES` values for a word, and one that takes more than :data:`MAX_STEPS`.

Known limits, all of which give nothing: a value handed on through a second variable or as an
argument of a function (``$1``), one set by ``read`` or ``printf -v``, ``d+=``, an expansion that
changes the value (``${d:-.}``, ``${d%/}``), a read inside a here-document, and what a text that is
run, another file or a name defined twice sets. A value set by a substitution whose command goes on
into a pipe replaces the one before, though the pipe sets it in another shell, and one set in a
group that goes into a pipe counts behind the group as well.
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
#: So many values copied for a branch cost as much as one step.
_VALUES_A_STEP: Final = 64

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
_IN: Final = re.compile(r"(?<=[ \t])in(?=\s)")
_ESAC: Final = re.compile(r"esac(?![\w-])")
_COMMENT: Final = re.compile(r"(?<![^\s;&|()])#[^\n]*")
#: With more than one argument the shell may not leave.
_LEAVES: Final = re.compile(
    r"(?P<how>exit|return)(?:[ \t]+(?:\d+|\$\?|\"\$(?:\w+|\{\w+\})\"))?[ \t]*"
)
_RETURN: Final = "return"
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


class _Leaves(NamedTuple):
    """The end of the script, or of the function that is called."""

    how: str


class _Branches(NamedTuple):
    arms: list[list[_Node]]
    #: Whether one of the arms always runs.
    is_complete: bool


class _Loop(NamedTuple):
    body: list[_Node]


class _Apart(NamedTuple):
    """What runs in a shell of its own."""

    body: list[_Node]


_Node = _Set | _Read | _Call | _Leaves | _Branches | _Loop | _Apart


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
    #: The tests of an ``if``; the first one always runs.
    tests: list[_Node] = field(default_factory=list)
    #: Whether, for an operator in front, it does not always run in this shell.
    is_loose: bool = False


def _read_words(script: str, code: str) -> list[ReadWord]:
    """The words of ``script`` with a star, outside quotes, behind a variable and a slash."""
    words: list[ReadWord] = []
    line, line_end = "", -1
    for found in _READ.finditer(script):
        if code[found.start("star")] != script[found.start("star")]:
            continue
        if found.start() > line_end:
            start, line_end = _line_around(script, found.start())
            line = script[start:line_end].strip()
        name = next(filter(None, found.group("a", "b", "c", "d")))
        words.append(ReadWord(found.start(), found.end(), name, line))
    return words


def _line_around(script: str, at: int) -> tuple[int, int]:
    end = script.find("\n", at)
    return script.rfind("\n", 0, at) + 1, len(script) if end < 0 else end


def _with_blanks(text: str, spans: Iterable[re.Match[str]]) -> str:
    parts: list[str] = []
    at = 0
    for span in spans:
        parts += [text[at : span.start()], " " * len(span[0])]
        at = span.end()
    return "".join(parts) + text[at:]


class _Reader:
    """Reads a script into its blocks. ``code`` is ``script`` with quoted text blanked."""

    def __init__(self, script: str, code: str, words: Sequence[ReadWord]) -> None:
        # A comment is no command and no word: it is blanked in both, so offsets stay.
        self._script = _with_blanks(script, _COMMENT.finditer(code))
        self._code = _with_blanks(code, _COMMENT.finditer(code))
        self._starts = [word.start for word in words]
        self._next_read = 0
        self.nodes: list[_Node] = []
        self.functions: dict[str, list[_Node]] = {}
        self.defined: set[str] = set()
        self._twice: set[str] = set()
        self._frames = [_Frame("", self.nodes)]
        #: Whether ``&&``, ``||`` or a pipe stands in front of the next command.
        self._is_behind = False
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
        if self._top.kind == "pattern":
            return self._pattern(at)
        if code.startswith((";;", ";&"), at) and self._top.kind == "arm":
            self._top.kind = "pattern"
            return at + 2 + code.startswith("&", at + 2)
        if code[at] == "(":
            self._is_behind = False
            self._frames.append(_Frame("(", []))
            return at + 1
        if code[at] == ")":
            self._top_must_be("(")
            body = self._frames.pop().nodes
            self._top.nodes.append(_Apart(body))
            return at + 1
        if code.startswith(("&&", "||", "|&"), at):
            self._is_behind = True
            return at + 2
        if code[at] in ";&|":
            self._is_behind = code[at] == "|"
            return at + 1
        if code[at] in "<>":
            return at + 1
        defines = _DEFINES.match(code, at)
        if defines is not None:
            self._frames.append(_Frame("{", [], name=defines["word"] or defines["name"]))
            return defines.end()
        word = _WORD.match(code, at)
        if word is None:
            return at + 1
        return self._word(word[0], at, word.end())

    def _open(self, frame: _Frame) -> None:
        frame.is_loose = self._is_behind
        self._is_behind = False
        self._frames.append(frame)

    def _put(self, nodes: list[_Node], end: int, *, is_loose: bool) -> None:
        """Add the ``nodes`` of a command, or of a block, that ends in front of ``end``."""
        if nodes and (is_loose or self._goes_on_apart(end)):
            nodes = [_Branches([nodes], is_complete=False)]
        self._top.nodes.extend(nodes)

    def _goes_on_apart(self, end: int) -> bool:
        """Whether a pipe or a lone ``&`` follows, behind redirects: another shell runs it then."""
        code = self._code
        found = _COMMAND_END.search(code, end)
        while found is not None:
            at = found.start()
            is_redirect = code[at] in "&|" and at > 0 and code[at - 1] in "<>"
            if not is_redirect and not code.startswith("&>", at):
                return code[at] in "&|" and not code.startswith(code[at], at + 1)
            found = _COMMAND_END.search(code, at + 1)
        return False

    def _top_must_be(self, *kinds: str) -> None:
        if self._top.kind not in kinds:
            raise _NotReadable

    def _pattern(self, at: int) -> int:
        """Read up to the arm of a ``case``, or its end."""
        code = self._code
        if _ESAC.match(code, at) is not None:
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
            frame = _Frame("if", [])
            frame.nodes = frame.tests
            self._open(frame)
        elif word in ("then", "else"):
            self._top_must_be("if")
            top.is_complete = word == "else"
            self._new_arm()
        elif word == "elif":
            self._top_must_be("if")
            top.nodes = top.tests
        elif word in ("fi", "esac"):
            self._top_must_be(*(("if",) if word == "fi" else ("pattern", "arm")))
            closed = self._frames.pop()
            branches = _Branches(closed.arms, closed.is_complete)
            self._put([*closed.tests, branches], end, is_loose=closed.is_loose)
        elif word in ("while", "until"):
            self._open(_Frame("do", []))
        elif word in ("for", "select"):
            return self._for(at)
        elif word == "done":
            self._top_must_be("do")
            closed = self._frames.pop()
            self._put([_Loop(closed.nodes)], end, is_loose=closed.is_loose)
        elif word == "case":
            return self._case(end)
        elif word == "{":
            self._open(_Frame("{", []))
        elif word == "}":
            self._close_group(end)
        elif word not in ("do", "!", "time"):
            return self._simple(at)
        return end

    def _case(self, at: int) -> int:
        """Read from behind the word ``case`` to the ``in`` on the same line."""
        end = self._code.find("\n", at)
        until = len(self._code) if end < 0 else end + 1
        found = _IN.search(self._code, at, until)
        if found is not None and not self._script[at : found.start()].strip():
            found = _IN.search(self._code, found.end(), until)
        if found is None:
            raise _NotReadable
        self._open(_Frame("pattern", []))
        return found.end()

    def _close_group(self, end: int) -> None:
        self._top_must_be("{")
        closed = self._frames.pop()
        if not closed.name:
            self._put(closed.nodes, end, is_loose=closed.is_loose)
        elif closed.name in self.defined:
            self._twice.add(closed.name)
        else:
            self.defined.add(closed.name)
            self.functions[closed.name] = closed.nodes

    def _end_of(self, at: int) -> int:
        found = _COMMAND_END.search(self._code, at)
        return len(self._code) if found is None else found.start()

    def _reads(self, end: int) -> list[_Node]:
        """The reads up to ``end`` that no command had yet."""
        first = self._next_read
        while self._next_read < len(self._starts) and self._starts[self._next_read] < end:
            self._next_read += 1
        return [_Read(at) for at in range(first, self._next_read)]

    def _for(self, at: int) -> int:
        found = _FOR.match(self._code, at)
        end = self._end_of(at)
        self._top.nodes.extend(self._reads(end))
        values = _UNKNOWN
        if found is None:
            self._open(_Frame("do", []))
            return end
        if found["given"]:
            values = frozenset(plain for _, plain in self._plain_words(found.end(), end))
        self._open(_Frame("do", [_Set(found["name"], values or _UNKNOWN, False)]))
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
        """Read a command with its words; the place behind it."""
        end = self._end_of(at)
        is_loose, self._is_behind = self._is_behind, False
        self._put([*self._reads(end), *self._does(at, end)], end, is_loose=is_loose)
        return end

    def _does(self, at: int, end: int) -> list[_Node]:
        """What a command from ``at`` to ``end`` sets, the function it may call, or its leaving."""
        words = list(self._plain_words(at, end))
        given: list[_Node] = []
        while words:
            sets = self._assignment(words[0][0], is_local=False)
            if sets is None:
                break
            given.append(sets)
            words = words[1:]
        if not words:
            return given
        # With a command behind them, the values are given to that command only.
        name = words[0][1] or ""
        leaves = _LEAVES.fullmatch(self._script, words[0][0], end)
        if leaves is not None:
            return [_Leaves(leaves["how"])]
        arguments = words[1:]
        nodes: list[_Node] = []
        if name in _DECLARES:
            for start, plain in arguments:
                sets = self._assignment(start, is_local=name in _MAKES_LOCAL)
                if sets is not None:
                    nodes.append(sets)
                elif name in _MAKES_LOCAL and plain and re.fullmatch(_NAME, plain):
                    nodes.append(_Set(plain, _UNKNOWN, True))
        elif name in _TAKES_INPUT or (name == "printf" and "-v" in {p for _, p in arguments}):
            nodes.extend(
                _Set(plain, _UNKNOWN, False)
                for _, plain in arguments
                if plain and re.fullmatch(_NAME, plain)
            )
        elif name:
            nodes.append(_Call(name))
        return nodes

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


def _joined(states: Iterable[_State | None]) -> _State:
    """All values of the ``states``; None stands for a branch that leaves."""
    joined: _State = {}
    for state in states:
        for name, values in (state or {}).items():
            joined[name] = joined.get(name, frozenset()) | values
    return joined


class _Run:
    """Goes through what was read with the values each name may hold."""

    def __init__(self, reader: _Reader, words: Sequence[ReadWord]) -> None:
        self._names = [word.name for word in words]
        self._wanted = set(self._names)
        self._functions, self._defined = reader.functions, reader.defined
        #: The values at each ``return``, for each function that is being read.
        self._returned: list[list[_State]] = [[]]
        self._steps = 0
        self._called: set[str] = set()
        self._outside: _State = {}
        self.values: list[set[str | None]] = [set() for _ in words]
        self._go(reader.nodes, {}, ())
        # A function that nothing here calls is there for another file, which reads this one in.
        for name in list(self._functions):
            if name not in self._called:
                self._go(self._functions[name], dict(self._outside), (name,))

    def _go(
        self, nodes: Sequence[_Node], state: _State | None, calls: tuple[str, ...]
    ) -> _State | None:
        """The values behind ``nodes``, which begin with ``state``; ``state`` itself may change.

        None when one of ``nodes`` leaves whatever happens: what stands behind it never runs.
        """
        for node in nodes:
            if state is None:
                break
            self._steps += 1 + len(state) // _VALUES_A_STEP
            if self._steps > MAX_STEPS:
                raise _NotReadable
            match node:
                case _Set(name, values, _):
                    if name not in self._wanted:
                        continue
                    state[name] = values
                    if not calls:
                        self._outside[name] = self._outside.get(name, frozenset()) | values
                case _Read(at):
                    self.values[at] |= state.get(self._names[at], frozenset())
                case _Call(name):
                    state = self._call(name, state, calls)
                case _Leaves(how) if how in self._defined:
                    state = self._call(how, state, calls)
                case _Leaves(how):
                    if how == _RETURN:
                        self._returned[-1].append(state)
                    state = None
                case _Branches(arms, is_complete):
                    ends = [self._go(arm, dict(state), calls) for arm in arms]
                    if not is_complete:
                        ends.append(state)
                    state = None if ends.count(None) == len(ends) else _joined(ends)
                case _Loop(body):
                    once = _joined([state, self._go(body, dict(state), calls)])
                    state = _joined([once, self._go(body, dict(once), calls)])
                case _Apart(body):
                    self._returned.append([])
                    self._go(body, dict(state), calls)
                    self._returned.pop()
        return state

    def _call(self, name: str, state: _State, calls: tuple[str, ...]) -> _State | None:
        body = self._functions.get(name)
        if body is None:
            return state
        self._called.add(name)
        if name in calls or len(calls) >= MAX_DEPTH:
            return state
        self._returned.append([])
        at_the_end = self._go(body, dict(state), (*calls, name))
        returned = self._returned.pop()
        if at_the_end is None and not returned:
            return None
        after = _joined([at_the_end, *returned])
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
    return [
        _spelled(script, [(word, new[turn]) for word, new in fresh if turn < len(new)])
        for turn in range(max((len(new) for _, new in fresh), default=0))
    ]


def _spelled(script: str, folders: Sequence[tuple[ReadWord, str]]) -> Spelled:
    """The script with each word's folder in its place, and once each line that holds one."""
    parts: list[str] = []
    places: list[int] = []
    at = length = 0
    for word, folder in folders:
        parts += [script[at : word.start], folder]
        length += word.start - at
        places.append(length)
        length += len(folder)
        at = word.end
    written = "".join(parts) + script[at:]
    lines: list[str] = []
    line_end = -1
    for place in places:
        if place > line_end:
            start, line_end = _line_around(written, place)
            lines.append(written[start:line_end].strip())
    return Spelled(written, "\n".join(lines))


def folders_named(script: str, code: str) -> Counter[tuple[str, str, str]]:
    """How often each line reads a star behind a variable that holds a folder."""
    return Counter(
        (word.line, word.name, folder)
        for word, folders in folders_read(script, code)
        for folder in folders
    )


__all__ = ["MAX_VALUES", "ReadWord", "Spelled", "folders_named", "folders_read", "spelled_out"]
