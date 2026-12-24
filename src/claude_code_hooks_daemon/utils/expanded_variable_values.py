"""The glob words a shell text's variables hand to pathname expansion (GitHub #842).

Quotes keep a glob from the assignment only: after ``x='*'`` an unquoted ``$x`` is expanded
like a typed ``*``. :func:`expanded_glob_words` returns the glob words of every value that
reaches such a use, through other variables and loop words too, so a caller judging globs can
judge them as if they stood at the use.

Not followed: a value that arrives by ``read``, ``printf -v``, ``mapfile`` or a function's
arguments. The words returned are only ever judged in addition to the text's own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.string_pattern_spans import string_pattern_spans

_GLOB_CHARACTERS: Final = frozenset("*?[")
_NAME: Final = r"[A-Za-z_][A-Za-z0-9_]*"
_ASSIGNMENT: Final = re.compile(rf"({_NAME})(?:\[[^\]\s]*\])?\+?=")
_LOOP: Final = re.compile(rf"(?:for|select)[ \t]+({_NAME})[ \t\n]+in(?=[ \t])")
#: Holds what the left side of the last ``=~`` matched.
_MATCHED: Final = "BASH_REMATCH"
_MATCH_OPERATOR: Final = "=~"
_TERM_ENDS: Final = ("[[", "&&", "||")
#: How far before ``=~`` its left side is looked for.
_LONGEST_LEFT_SIDE: Final = 2_000
#: ``declare -n``: a variable that stands for another one, known only when the script runs.
_NAME_REFERENCE: Final = re.compile(r"\b(?:declare|typeset|local)[ \t]+-[A-Za-z]*n")
_USE: Final = re.compile(rf"\$(?:({_NAME})|\{{([!#]?)({_NAME}))")
#: ``$?``, ``$*``, ``$1``: their text is known only when the script runs.
_SPECIAL_PARAMETER: Final = re.compile(r"\$(?:[?*@#$!0-9-]|(?P<braced>\{(?:[0-9]+|[@*])))")
_SUBSCRIPT: Final = r"(?:\[[^\]\s$`'\"]*\])?"
#: What follows the name in ``${name}``: a subscript, then a default or any other operator.
_BRACE_REST: Final = re.compile(_SUBSCRIPT + r"(?::?[-=+](?P<default>[^}'\"\\$`]*)|[^}'\"\\$`]*)\}")
_BRACE_HEAD: Final = re.compile(_SUBSCRIPT + r"(?::?[-=+])?")
_ANSI_C: Final = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
#: Characters with no meaning to the scan, in shell code and inside double quotes.
_PLAIN_CODE: Final = re.compile(r"[^\s;&|<>()#'\"\\$`]+")
_PLAIN_QUOTED: Final = re.compile(r"[^\"\\$`]+")
_WORD_ENDS: Final = frozenset(" \t\n;&|<>()")
_LIST_ENDS: Final = frozenset(";\n")

#: Stands for a substitution's output inside a value: a variable nobody can resolve.
_UNKNOWN: Final = "$_"
_WITHOUT_QUOTES: Final = str.maketrans("", "", "'\"\\")
#: A value is not read again as shell code: what would mean something there is any one character.
_AS_ONE_CHARACTER: Final = str.maketrans(dict.fromkeys("'\"\\`;&|<>(){}#!", "?"))


@dataclass
class _Target:
    """The variable the text being read is assigned to."""

    name: str
    #: A scalar's value is not expanded where it is assigned; the words of a list are.
    is_list: bool = False
    #: The parenthesis depth an array closes at; ``None`` for a scalar or a loop's words.
    closes_at: int | None = None


@dataclass
class _Frame:
    """One nesting level: shell code, or a double-quoted string (``quoted``)."""

    quoted: bool = False
    backtick: bool = False
    depth: int = 0
    word_start: bool = True
    target: _Target | None = None


@dataclass
class _Scan:
    """What one pass over the text found."""

    values: dict[str, list[str]] = field(default_factory=dict)
    copied_from: dict[str, set[str]] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    #: A ``${!name}`` was expanded, which may be any variable.
    any_used: bool = False


def _blanked(text: str) -> str:
    """``text`` with every heredoc body replaced by spaces: bash expands no pathname there."""
    pieces: list[str] = []
    copied = 0
    for heredoc in scan_heredocs(text).heredocs:
        if heredoc.body_start < copied:
            continue
        pieces.append(text[copied : heredoc.body_start])
        pieces.append(" " * (heredoc.closer_end - heredoc.body_start))
        copied = heredoc.closer_end
    pieces.append(text[copied:])
    return "".join(pieces)


class _Reader:
    """Reads a shell text once from the left."""

    def __init__(self, text: str) -> None:
        self.text = _blanked(text)
        self.scan = _Scan()
        self._frames = [_Frame()]
        self._unexpanded = string_pattern_spans(text)
        self._next_span = 0

    def run(self) -> _Scan:
        """Read the whole text."""
        index = 0
        while index < len(self.text):
            check_evaluation_deadline()
            frame = self._frames[-1]
            index = self._quoted(index) if frame.quoted else self._code(index, frame)
        return self.scan

    # ── One step ────────────────────────────────────────────────────────────

    def _quoted(self, index: int) -> int:
        """Read one piece of a double-quoted string."""
        text = self.text
        plain = _PLAIN_QUOTED.match(text, index)
        if plain is not None:
            self._add(plain.group())
            return plain.end()
        if text[index] == '"':
            self._frames.pop()
            return index + 1
        return self._expansion(index, quoted=True)

    def _code(self, index: int, frame: _Frame) -> int:
        """Read one piece of shell code."""
        text = self.text
        if frame.word_start:
            begun = self._begin_target(index, frame)
            if begun is not None:
                return begun
            if text[index] == "#":
                end = text.find("\n", index)
                return len(text) if end < 0 else end
        plain = _PLAIN_CODE.match(text, index)
        if plain is not None:
            self._add(plain.group())
            frame.word_start = False
            return plain.end()
        char = text[index]
        if char in _WORD_ENDS or char.isspace():
            return self._word_end(index, frame)
        frame.word_start = False
        if char == '"':
            self._frames.append(_Frame(quoted=True))
            return index + 1
        if char == "'":
            end = text.find("'", index + 1)
            end = len(text) if end < 0 else end
            self._add(text[index + 1 : end])
            return end + 1
        if char == "#":
            self._add(char)
            return index + 1
        return self._expansion(index, quoted=False)

    def _begin_target(self, index: int, frame: _Frame) -> int | None:
        """Start an assignment or a loop's word list at ``index``; the offset of its value."""
        text = self.text
        if frame.target is not None:
            return None
        loop = _LOOP.match(text, index)
        if loop is not None:
            frame.target = _Target(loop.group(1), is_list=True)
            return loop.end()
        assignment = _ASSIGNMENT.match(text, index)
        if assignment is None:
            return None
        end = assignment.end()
        frame.target = _Target(assignment.group(1))
        self.scan.values.setdefault(frame.target.name, []).append(" ")
        if text.startswith("(", end):
            frame.target.is_list = True
            frame.target.closes_at = frame.depth
            frame.depth += 1
            return end + 1
        frame.word_start = False
        return end

    def _word_end(self, index: int, frame: _Frame) -> int:
        """Read one character that ends a word."""
        char = self.text[index]
        frame.word_start = True
        if char == "(":
            frame.depth += 1
        elif char == ")":
            frame.depth -= 1
            if frame.depth < 0 and len(self._frames) > 1:
                self._frames.pop()
                return index + 1
            frame.depth = max(frame.depth, 0)
        target = frame.target
        if target is None:
            return index + 1
        self._add(" ")
        if target.closes_at is not None:
            ended = char == ")" and frame.depth <= target.closes_at
        else:
            ended = not target.is_list or char in _LIST_ENDS
        if ended:
            frame.target = None
        return index + 1

    def _expansion(self, index: int, *, quoted: bool) -> int:
        """Read an escape, a substitution or a variable at ``index``."""
        text = self.text
        char = text[index]
        if char == "\\":
            if not text.startswith("\\\n", index):
                self._add(text[index + 1 : index + 2])
            return index + 2
        if char == "`":
            return self._backtick(index)
        if text.startswith("$(", index):
            self._add(_UNKNOWN)
            self._frames.append(_Frame())
            return index + 2
        if not quoted:
            ansi_c = _ANSI_C.match(text, index)
            if ansi_c is not None:
                self._add(ansi_c.group(1))
                return ansi_c.end()
        special = _SPECIAL_PARAMETER.match(text, index)
        if special is not None:
            self._add(_UNKNOWN)
            end = special.end()
            return self._rest_of_braces(end) if special.group("braced") else end
        use = _USE.match(text, index)
        if use is None:
            self._add(char)
            return index + 1
        self._use(use, quoted=quoted)
        self._add(use.group() if use.group(1) else _UNKNOWN)
        return self._rest_of_braces(use.end()) if use.group(3) else use.end()

    def _rest_of_braces(self, index: int) -> int:
        """The offset past ``${name...}``, from past the name, when its rest is plain text.

        A default (``:-*``) can be the value; any other operator's text is a pattern or an
        offset. A rest holding quotes or expansions is read like the text around it.
        """
        rest = _BRACE_REST.match(self.text, index)
        if rest is not None:
            self._add(rest.group("default") or "")
            return rest.end()
        head = _BRACE_HEAD.match(self.text, index)
        return index if head is None else head.end()

    def _backtick(self, index: int) -> int:
        """Open a backtick substitution, or close the one being read."""
        for position in range(len(self._frames) - 1, max(len(self._frames) - 3, 0), -1):
            if self._frames[position].backtick:
                del self._frames[position:]
                return index + 1
        self._add(_UNKNOWN)
        self._frames.append(_Frame(backtick=True))
        return index + 1

    # ── What was found ──────────────────────────────────────────────────────

    def _target(self) -> _Target | None:
        """The variable the text at the current place is assigned to."""
        frame = self._frames[-1]
        return self._frames[-2].target if frame.quoted else frame.target

    def _add(self, piece: str) -> None:
        """Add ``piece``, its quoting removed, to the value being read."""
        target = self._target()
        if target is not None:
            self.scan.values.setdefault(target.name, []).append(piece)

    def _use(self, use: re.Match[str], *, quoted: bool) -> None:
        """Record a variable used at ``use``: expanded there, or copied into another."""
        prefix, name = use.group(2), use.group(1) or use.group(3)
        if prefix == "#":
            return
        target = self._target()
        if target is not None:
            self.scan.copied_from.setdefault(target.name, set()).add(name)
        if quoted or (target is not None and not target.is_list) or self._is_pattern(use.start()):
            return
        self.scan.used.add(name)
        if prefix == "!":
            self.scan.any_used = True

    def _is_pattern(self, index: int) -> bool:
        """Whether ``index`` is where bash matches a string and expands no pathname."""
        spans = self._unexpanded
        while self._next_span < len(spans) and spans[self._next_span][1] <= index:
            self._next_span += 1
        return self._next_span < len(spans) and spans[self._next_span][0] <= index


def _add_matched_text(text: str, scan: _Scan) -> None:
    """Give ``BASH_REMATCH`` the left side of every ``=~`` in ``text`` as its value."""
    at = text.find(_MATCH_OPERATOR)
    while at >= 0:
        check_evaluation_deadline()
        window = text[max(0, at - _LONGEST_LEFT_SIDE) : at]
        begin = max(window.rfind(end) + len(end) if end in window else 0 for end in _TERM_ENDS)
        left = window[begin:]
        scan.values.setdefault(_MATCHED, []).append(left.translate(_WITHOUT_QUOTES) + " ")
        names = {use.group(1) or use.group(3) for use in _USE.finditer(left)}
        scan.copied_from.setdefault(_MATCHED, set()).update(names)
        at = text.find(_MATCH_OPERATOR, at + len(_MATCH_OPERATOR))


def expanded_glob_words(text: str) -> list[str]:
    """The words holding a glob character that ``text``'s variables hand to pathname expansion."""
    if "$" not in text or _GLOB_CHARACTERS.isdisjoint(text):
        return []
    scan = _Reader(text).run()
    if _MATCHED in text:
        _add_matched_text(text, scan)
    any_used = scan.any_used or _NAME_REFERENCE.search(text) is not None
    reached = set(scan.values) if any_used else set(scan.used)
    waiting = list(reached)
    while waiting:
        for source in scan.copied_from.get(waiting.pop(), ()):
            if source not in reached:
                reached.add(source)
                waiting.append(source)
    words: dict[str, None] = {}
    for name, pieces in scan.values.items():
        if name not in reached:
            continue
        for word in "".join(pieces).split():
            if not _GLOB_CHARACTERS.isdisjoint(word):
                words[word.translate(_AS_ONE_CHARACTER)] = None
    return list(words)
