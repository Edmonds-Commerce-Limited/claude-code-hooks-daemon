"""Read a Code Mode REPL script the way the guards judge it (GitHub #913).

Code Mode's own file API reads a file with no PreToolUse:Read event, so the
guards judge the script's TEXT on PreToolUse:REPL. Two parts of that text are
not the script's own reads:

- a call through ``$`...``` (Bash) or ``tools.<Name>(...)`` fires its own
  PreToolUse when the script runs, and is judged there with that route's
  exemptions (``secret-meta`` among them). Its literal text is left out of the
  view the guards scan, or a call the Bash route allows would be denied here.
- string escapes (``\\x2e``, ``\\u002e``, ``\\u{2e}``) spell a literal the
  script never builds at run time, so they are decoded before the scan.

:func:`read_call_literals` finds the literal argument of a read call
(``file(...)``, ``readFileSync(...)``) wherever it sits, inside an inner call
included, so leaving inner calls out never hides a script read.

The reader is a small lexer: strings, template literals (with ``${...}``
expressions), comments and regular-expression literals. A script it cannot read
to the end (an unterminated string, unbalanced brackets) is scanned whole:
nothing is left out of a view the reader is not sure of.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

_IDENTIFIER_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_$]")
_TOOLS_CALL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_$.])tools\s*\.\s*[A-Za-z_$][A-Za-z0-9_$]*\s*\("
)
#: Script calls that read a file named by their first argument.
_READ_CALL_NAMES: Final[frozenset[str]] = frozenset(
    {
        "file",
        "readFileSync",
        "readFile",
        "createReadStream",
        "readTextFile",
        "readTextFileSync",
        "openSync",
    }
)
#: Whitespace and comments between tokens, each alternative unambiguous (the
#: unrolled block-comment form), so the fallback below cannot backtrack.
_GAP: Final[str] = r"(?:\s|/\*[^*]*\*+(?:[^/*][^*]*\*+)*/|//[^\n]*\n)*"
#: The fallback for a script the lexer cannot read: a read call with a quoted argument.
_READ_CALL_FALLBACK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_$])(?:"
    + "|".join(sorted(_READ_CALL_NAMES))
    + r")"
    + _GAP
    + r"\("
    + _GAP
    + r"(['\"`])((?:\\.|(?!\1)[^\\])*)\1",
    re.DOTALL,
)
_ESCAPE_RE: Final[re.Pattern[str]] = re.compile(
    r"\\(x[0-9A-Fa-f]{2}|u\{[0-9A-Fa-f]{1,6}\}|u[0-9A-Fa-f]{4}|[0-7]{1,3}|\r\n|.)", re.DOTALL
)
_SIMPLE_ESCAPES: Final[dict[str, str]] = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\n": "",
    "\r\n": "",
}
_MAX_CODE_POINT: Final[int] = 0x10FFFF
#: The last significant character before a ``/`` that opens a regex literal.
_REGEX_PRECEDERS: Final[frozenset[str]] = frozenset("(,=:[!&|?{};+-*%<>~^")
#: Keywords after which a ``/`` opens a regex literal, never a division.
_REGEX_PRECEDING_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "void",
        "yield",
        "await",
        "delete",
        "throw",
        "new",
        "instanceof",
        "do",
        "else",
    }
)
_QUOTES: Final[str] = "'\""
_BACKTICK: Final[str] = "`"
_HEX: Final[int] = 16
_OCTAL: Final[int] = 8


class _UnreadableScriptError(ValueError):
    """The lexer could not read the script to its end."""


@dataclass(frozen=True)
class _Literal:
    """One string literal, or one text chunk of a template literal."""

    start: int
    end: int
    opener: int
    template: int | None
    dollar_tagged: bool


@dataclass
class _Lexed:
    """What the lexer found: literal chunks, and which characters are code."""

    literals: list[_Literal] = field(default_factory=list)
    is_code: list[bool] = field(default_factory=list)
    is_comment: list[bool] = field(default_factory=list)


def _decode(raw: str) -> str:
    """``raw`` with its JavaScript string escapes decoded."""

    def replace(match: re.Match[str]) -> str:
        escape = match.group(1)
        if escape.startswith("u{"):
            point = int(escape[2:-1], _HEX)
            return chr(point) if point <= _MAX_CODE_POINT else match.group(0)
        if escape[0] in "xu" and len(escape) > 1:
            return chr(int(escape[1:], _HEX))
        if escape[0] in "01234567":
            return chr(int(escape, _OCTAL))
        return _SIMPLE_ESCAPES.get(escape, escape)

    return _ESCAPE_RE.sub(replace, raw)


class _Lexer:
    """A single pass over the script; raises :class:`_UnreadableScriptError`."""

    def __init__(self, code: str) -> None:
        self._code = code
        self._lexed = _Lexed(is_code=[True] * len(code), is_comment=[False] * len(code))
        self._templates = 0
        #: Per open ``${``: (template id, its tag, brace depth inside it).
        self._expressions: list[list[int | bool]] = []
        self._last_significant = ""
        #: The identifier the last significant character ended, when it was one.
        self._last_word = ""
        self._word_start = -1
        self._word_is_property = False

    def _regex_may_open(self) -> bool:
        if not self._last_significant or self._last_significant in _REGEX_PRECEDERS:
            return True
        return self._last_significant == "a" and self._last_word in _REGEX_PRECEDING_KEYWORDS

    def run(self) -> _Lexed:
        code, position = self._code, 0
        while position < len(code):
            char = code[position]
            if char in _QUOTES:
                position = self._string(position)
            elif char == _BACKTICK:
                self._templates += 1
                tagged = self._dollar_tag_before(position)
                position = self._template_chunk(position, position + 1, self._templates, tagged)
            elif code.startswith("//", position):
                position = self._skip_to(position, code.find("\n", position), required=False)
            elif code.startswith("/*", position):
                end = code.find("*/", position + 2)
                position = self._skip_to(position, end + 2 if end != -1 else -1, required=True)
            elif char == "/" and self._regex_may_open():
                position = self._regex(position)
            else:
                position = self._code_char(position, char)
        if self._expressions:
            raise _UnreadableScriptError("a template expression is not closed")
        return self._lexed

    def _code_char(self, position: int, char: str) -> int:
        if self._expressions and char in "{}":
            top = self._expressions[-1]
            if char == "{":
                top[2] = int(top[2]) + 1
            elif int(top[2]) == 0:
                self._expressions.pop()
                self._lexed.is_code[position] = False
                return self._template_chunk(position, position + 1, int(top[0]), bool(top[1]))
            else:
                top[2] = int(top[2]) - 1
        if not char.isspace():
            if _IDENTIFIER_CHAR_RE.match(char):
                if self._last_significant != "a" or self._word_start < 0:
                    self._word_start = position
                    self._word_is_property = self._last_significant == "."
                self._last_word = (
                    "" if self._word_is_property else self._code[self._word_start : position + 1]
                )
                self._last_significant = "a"
            else:
                self._last_significant = char
                self._word_start = -1
                self._last_word = ""
        else:
            self._word_start = -1
        return position + 1

    def _ended_operand(self) -> None:
        """A literal just ended: what follows is an operator, never a keyword's operand."""
        self._last_significant = "a"
        self._last_word = ""
        self._word_start = -1

    def _dollar_tag_before(self, position: int) -> bool:
        code = self._code
        if position == 0 or code[position - 1] != "$":
            return False
        return position < 2 or not _IDENTIFIER_CHAR_RE.match(code[position - 2])

    def _mark_data(self, start: int, end: int) -> None:
        for index in range(start, end):
            self._lexed.is_code[index] = False

    def _skip_to(self, start: int, end: int, *, required: bool) -> int:
        if end == -1:
            if required:
                raise _UnreadableScriptError("a comment is not closed")
            end = len(self._code)
        self._mark_data(start, end)
        for index in range(start, end):
            self._lexed.is_comment[index] = True
        return end

    def _string(self, opener: int) -> int:
        code, quote, position = self._code, self._code[opener], opener + 1
        while position < len(code) and code[position] != quote:
            if code[position] == "\n":
                raise _UnreadableScriptError("a string is not closed on its line")
            position += 2 if code[position] == "\\" else 1
        if position >= len(code):
            raise _UnreadableScriptError("a string is not closed")
        self._lexed.literals.append(_Literal(opener + 1, position, opener, None, False))
        self._mark_data(opener, position + 1)
        self._ended_operand()
        return position + 1

    def _template_chunk(self, opener: int, start: int, template: int, tagged: bool) -> int:
        code, position = self._code, start
        while position < len(code):
            if code[position] == "\\":
                position += 2
            elif code[position] == _BACKTICK:
                self._lexed.literals.append(_Literal(start, position, opener, template, tagged))
                self._mark_data(opener, position + 1)
                self._ended_operand()
                return position + 1
            elif code.startswith("${", position):
                self._lexed.literals.append(_Literal(start, position, opener, template, tagged))
                self._mark_data(opener, position + 2)
                self._expressions.append([template, tagged, 0])
                self._last_significant = "{"
                return position + 2
            else:
                position += 1
        raise _UnreadableScriptError("a template literal is not closed")

    def _regex(self, opener: int) -> int:
        code, position, in_class = self._code, opener + 1, False
        while position < len(code):
            char = code[position]
            if char == "\n":
                raise _UnreadableScriptError("a regular expression is not closed on its line")
            if char == "\\":
                position += 2
                continue
            if char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif char == "/" and not in_class:
                self._mark_data(opener, position + 1)
                self._ended_operand()
                return position + 1
            position += 1
        raise _UnreadableScriptError("a regular expression is not closed")


def _tools_call_spans(code: str, is_code: list[bool]) -> list[tuple[int, int]]:
    """``(open paren, close paren)`` of each ``tools.<Name>(...)`` call."""
    spans: list[tuple[int, int]] = []
    for match in _TOOLS_CALL_RE.finditer(code):
        if not is_code[match.start()]:
            continue
        opened = match.end() - 1
        depth = 0
        for index in range(opened, len(code)):
            if not is_code[index]:
                continue
            if code[index] == "(":
                depth += 1
            elif code[index] == ")":
                depth -= 1
                if depth == 0:
                    spans.append((opened, index))
                    break
        else:
            raise _UnreadableScriptError("a tools call is not closed")
    return spans


def _inner(literal: _Literal, spans: list[tuple[int, int]]) -> bool:
    """Whether ``literal`` is text of a call that fires its own PreToolUse."""
    return literal.dollar_tagged or any(opened < literal.start < closed for opened, closed in spans)


def script_scan_views(code: str) -> list[str]:
    """The texts of ``code`` a guard scans: inner calls left out, then escapes decoded.

    A script the lexer cannot read is returned whole, as its only view.
    """
    try:
        lexed = _Lexer(code).run()
        spans = _tools_call_spans(code, lexed.is_code)
    except _UnreadableScriptError:
        return [code]
    masked: list[str] = []
    decoded: list[str] = []
    cursor = 0
    for literal in lexed.literals:
        masked.append(code[cursor : literal.start])
        decoded.append(code[cursor : literal.start])
        body = code[literal.start : literal.end]
        if _inner(literal, spans):
            blank = " " * len(body)
            masked.append(blank)
            decoded.append(blank)
        else:
            masked.append(body)
            decoded.append(_decode(body))
        cursor = literal.end
    masked.append(code[cursor:])
    decoded.append(code[cursor:])
    views = ["".join(masked)]
    decoded_view = "".join(decoded)
    if decoded_view != views[0]:
        views.append(decoded_view)
    return views


def _before_gap(code: str, lexed: _Lexed, position: int) -> int:
    """The last index before ``position`` that is neither whitespace nor a comment, or -1.

    Each literal walks back only over the gap that ends at it, and the gaps of
    different literals do not overlap, so the walks together read each
    character at most once: nothing can be padded past.
    """
    index = position - 1
    while index >= 0 and (code[index].isspace() or lexed.is_comment[index]):
        index -= 1
    return index


def _follows_read_call(code: str, lexed: _Lexed, opener: int) -> bool:
    """Whether the literal opening at ``opener`` is the first argument of a read call."""
    paren = _before_gap(code, lexed, opener)
    if paren < 0 or code[paren] != "(" or not lexed.is_code[paren]:
        return False
    name_end = _before_gap(code, lexed, paren)
    name_start = name_end
    while (
        name_start >= 0
        and lexed.is_code[name_start]
        and _IDENTIFIER_CHAR_RE.match(code[name_start])
    ):
        name_start -= 1
    return code[name_start + 1 : name_end + 1] in _READ_CALL_NAMES


def read_call_literals(code: str) -> list[str]:
    """The decoded literal first argument of each read call in ``code``.

    A template argument is its text chunks joined, its ``${...}`` expressions
    left out (``${dir}/name`` gives ``/name``). Found inside inner calls too.
    """
    try:
        lexed = _Lexer(code).run()
    except _UnreadableScriptError:
        return [_decode(match.group(2)) for match in _READ_CALL_FALLBACK_RE.finditer(code)]
    found: list[str] = []
    by_template: dict[int, list[str]] = {}
    for literal in lexed.literals:
        text = _decode(code[literal.start : literal.end])
        if literal.template is not None and literal.template in by_template:
            by_template[literal.template].append(text)
            continue
        if not _follows_read_call(code, lexed, literal.opener):
            continue
        if literal.template is None:
            found.append(text)
        else:
            by_template[literal.template] = [text]
    found.extend("".join(chunks) for chunks in by_template.values())
    return found
