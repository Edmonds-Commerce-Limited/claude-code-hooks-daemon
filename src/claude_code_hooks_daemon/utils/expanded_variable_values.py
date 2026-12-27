"""The glob words a shell text's variables hand to pathname expansion (GitHub #842).

Quotes keep a glob from the assignment only: after ``x='*'`` an unquoted ``$x`` is expanded
like a typed ``*``. Bash expands the whole word the variable stands in, so ``g='*.txt'; cat
sub/$g`` reads ``sub/*.txt``. :func:`expanded_glob_words` returns those words with the values
written in, so a caller judging globs can judge them as if they had been typed. A part whose
value the text does not show is left as a variable, which the caller reads as any text.

Every value a name is given anywhere counts, through other variables, lists, loop words and
defaults, and by the routes of :class:`ValueRoutes` (``read``, ``printf -v``, ``mapfile``,
arguments). The words returned are only ever judged in addition to the text's own.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections import ChainMap
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.ansi_c import ansi_c_string
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.heredoc_operators import (
    Heredoc,
    scan_heredocs,
    substitution_end,
)
from claude_code_hooks_daemon.utils.operand_rereads import reads_earlier_text
from claude_code_hooks_daemon.utils.string_pattern_spans import string_pattern_spans
from claude_code_hooks_daemon.utils.value_routes import (
    CLOSERS,
    OPENERS,
    Command,
    ValueRoutes,
    is_made_up,
)

logger = logging.getLogger(__name__)

_GLOB_CHARACTERS: Final = frozenset("*?[")
_NAME: Final = r"[A-Za-z_][A-Za-z0-9_]*"
_ASSIGNMENT: Final = re.compile(rf"({_NAME})(?:\[[^\]\s]*\])?(\+?)=")
#: Commands that read a quoted ``name=value`` word as an assignment.
_DECLARES: Final = frozenset({"export", "declare", "typeset", "local", "readonly"})
_LOOPS: Final = frozenset({"for", "select"})
_CASE: Final = "case"
_IN: Final = "in"
#: Reserved words another command follows.
_BEFORE_COMMAND: Final = frozenset(
    {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "time"}
)
#: Between these a command may not run, or not in this shell.
_OPENS: Final = frozenset({"if", "case", "do", "{"})
_CLOSES: Final = frozenset({"fi", "esac", "done", "}"})
_UNSET: Final = "unset"
#: ``$_``: the last word of the command before.
_LAST_WORD: Final = "_"
_FUNCTION: Final = "function"
_PRINTED: Final = "__printed_by_"
_SEPARATORS: Final = "IFS"
#: A conversion of ``printf``, which stands for text that is not known here.
_CONVERSION: Final = re.compile(r"%[^%A-Za-z]*[A-Za-z]|%%")
_CONDITIONS: Final = ("&&", "||")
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
_SPECIAL_PARAMETER: Final = re.compile(r"\$(?:[?*@#$!0-9-]|(?P<braced>\{[!#]?(?:[0-9]+|[@*?$-])))")
#: What a function or the script is called with.
_ARGUMENT: Final = re.compile(r"\$\{?(?:[1-9][0-9]*|[@*])")
_FIRST_ARGUMENT: Final = re.compile(r"\$\{?0")
#: ``$((...))``, and ``((...))`` that begins with a number: a shell without the second runs what
#: is in it as a command.
_ARITHMETIC: Final = re.compile(r"(?<!\\)\$\(\(|(?<![^\s;&|])\(\((?=\s*[0-9]++(?![\w./:-]))")
#: What arithmetic is not followed past: it may hold a command, or end otherwise.
_ARITHMETIC_EDGE: Final = re.compile(r"[()'\"`\\\n]")
#: A variable in a key, with nothing in it that runs a command or gives a value.
_KEY_VARIABLE: Final = rf"\$\{{[!#]?{_NAME}(?:\[[\w@*]*+\])?\}}|\$(?![({{'\"])"
#: The key of an element, in brackets: bash expands no pathname in it. Its length is bounded, so
#: that many open brackets cost no more than their number.
_KEY: Final = (
    rf"\[(?:{_KEY_VARIABLE}|\\.|'[^'\n]{{0,200}}+'"
    rf"|\"(?:{_KEY_VARIABLE}|\\.|[^\"\\$`\n]){{0,200}}+\"|[^\]\"'\\$`\n]){{0,200}}+\]"
)
#: The key of an element in a list: ``([key]=text)``.
_ELEMENT: Final = re.compile(rf"{_KEY}\+?=")
_ELEMENT_ASSIGNMENT: Final = re.compile(rf"({_NAME}){_KEY}(\+?=)")
_SUBSCRIPT: Final = re.compile(_KEY)
_BRACE_OPERATOR: Final = re.compile(r":?[-=+?]|//?|[%#^,@:]")
_ANSI_C_OPEN: Final = "$'"
#: Characters with no meaning to the scan, in shell code and inside double quotes.
_PLAIN_CODE: Final = re.compile(r"[^\s;&|<>()#'\"\\$`}]+")
_PLAIN_QUOTED: Final = re.compile(r"[^\"\\$`}]+")
_WORD_ENDS: Final = frozenset(" \t\n;&|<>()")
_COMMAND_ENDS: Final = frozenset("\n;&|()")
_HERE_STRING: Final = "<<<"
_HEREDOC: Final = "<<"
_SUBSTITUTION: Final = "$("
_REDIRECTIONS: Final = frozenset("<>")

#: A part nobody can resolve: a variable without a value.
_UNKNOWN: Final = "${_}"
#: Stands for a character that means nothing here: reported as ``?``, but no glob by itself.
_LITERAL_CHARACTER: Final = "\ue000"
#: Text is not read again as shell code: what would mean something there is any one character.
_AS_ONE_CHARACTER: Final = str.maketrans(dict.fromkeys("'\"\\`$;&|<>(){}#!", _LITERAL_CHARACTER))
#: Stands for a line break in quoted text. A word with one matches no name but one that holds a
#: line break too, so it is not reported.
_LITERAL_LINE_BREAK: Final = "\ue001"
#: The same for quoted text of a word, whose blanks and globs are characters too.
_QUOTED_AS_ONE_CHARACTER: Final = str.maketrans(
    {
        **dict.fromkeys("'\"\\`$;&|<>(){}#! \t*?[]", _LITERAL_CHARACTER),
        "\n": _LITERAL_LINE_BREAK,
    }
)
_WITHOUT_QUOTES: Final = str.maketrans("", "", "'\"\\")
#: What makes the word before it the name of a function.
_MARKS: Final = re.compile(r"\([ \t]*\)")

#: Ways to write one word out before its variables are varied one at a time.
_MAX_COMBINATIONS: Final = 64
#: Words and values written out for one text; past it every value is reported as it stands.
_MAX_SPELLINGS: Final = 20_000
_MAX_CHAIN: Final = 50
#: Values one name is taken to hold at one place; past it an unknown one stands for the oldest.
_MAX_HELD: Final = 8
#: How many shells deep a quoted body is read.
_MAX_SHELL_DEPTH: Final = 3


class _TooManyError(Exception):
    """Writing the words out would pass a bound."""


@dataclass(frozen=True)
class _Text:
    """Literal text of a word."""

    text: str
    quoted: bool


@dataclass
class _Reference:
    """A variable in a word."""

    name: str
    #: Whether bash splits and expands its value here.
    expands: bool
    #: ``${!name}``: the value of any variable.
    any_name: bool = False
    #: It stands before every value the text gives it, so it may still be empty.
    maybe_empty: bool = False
    #: The operator of ``${name op text}``, and the text.
    operator: str = ""
    text: list[_Part] = field(default_factory=list)


_Part = _Text | _Reference
_UNKNOWN_PART: Final = _Reference("", expands=False)


@dataclass
class _Unfinished:
    """A command whose reading goes on behind the substitution in it."""

    command: str | None
    words: list[list[_Part]]
    input: list[list[_Part]]
    collects: str | None


@dataclass
class _Frame:
    """One nesting level: shell code, a double-quoted string, or the inside of ``${ }``."""

    kind: str
    #: The word being read, or the text of the braces.
    parts: list[_Part] | None = None
    reference: _Reference | None = None
    #: Inside ``${ }``: whether that is in double quotes, where a single quote is a character.
    in_quotes: bool = False
    #: The first word of the command being read, the words that followed it, and what it reads.
    command: str | None = None
    words: list[list[_Part]] = field(default_factory=list)
    input: list[list[_Part]] = field(default_factory=list)
    #: The variable a list or a loop gives its words to; the depth a list closes at.
    collects: str | None = None
    closes_at: int | None = None
    depth: int = 0
    here_string: bool = False
    #: The next word is the target of a redirection.
    redirects: bool = False
    #: For each open parenthesis, the command that a process substitution is a word of.
    outer: list[_Unfinished | None] = field(default_factory=list)
    loop_name: str = ""
    #: The variable that stands for what a substitution prints.
    prints_to: str | None = None


_CODE: Final = "code"
_BACKTICK: Final = "backtick"
_QUOTES: Final = "quotes"
_BRACES: Final = "braces"


def _outside_substitutions_blanked(text: str, heredoc: Heredoc) -> str:
    """The body of ``heredoc`` with only its command substitutions left: bash runs those."""
    kept: list[str] = []
    index = copied = heredoc.body_start
    end = heredoc.closer_start
    while index < end:
        char = text[index]
        past: int | None = None
        if char == "\\":
            index += 2
            continue
        if text.startswith("$((", index):
            index += 3
            continue
        if text.startswith("$(", index):
            past = substitution_end(text, index + 1) or end
        elif char == "`":
            closing = text.find("`", index + 1)
            past = closing + 1 if closing >= 0 else end
        if past is None:
            index += 1
            continue
        past = min(past, end)
        kept += (" " * (index - copied), text[index:past])
        index = copied = past
    kept.append(" " * (heredoc.closer_end - copied))
    return "".join(kept)


def _without_heredoc_text(text: str) -> tuple[str, list[str]]:
    """``text`` with what bash does not expand in heredoc bodies blanked, and the bodies."""
    pieces: list[str] = []
    bodies: list[str] = []
    copied = 0
    for heredoc in scan_heredocs(text).heredocs:
        if heredoc.body_start < copied:
            continue
        body = heredoc.body(text)
        bodies.append(body if heredoc.operator.quoted else body.replace("\\$", "$"))
        pieces.append(text[copied : heredoc.body_start])
        if heredoc.operator.quoted:
            pieces.append(" " * (heredoc.closer_end - heredoc.body_start))
        else:
            pieces.append(_outside_substitutions_blanked(text, heredoc))
        copied = heredoc.closer_end
    pieces.append(text[copied:])
    return "".join(pieces), bodies


class _Reader:
    """Reads a shell text once from the left, collecting its values and its words."""

    def __init__(self, text: str, *, routes: bool) -> None:
        #: Whether a value counts that a name gets by other ways than an assignment.
        self._follows = routes
        self.text, self.bodies = _without_heredoc_text(text)
        self._reads_last_words = reads_earlier_text(text)
        self.values: dict[str, list[list[_Part]]] = {}
        #: Words holding a variable whose value bash expands there.
        self.words: list[list[_Part]] = []
        #: Quoted text a second shell may read.
        self.quoted: list[str] = []
        self._frames = [_Frame(_CODE)]
        self._unexpanded = _joined([*string_pattern_spans(text), *_arithmetic_spans(self.text)])
        self._next_span = 0
        #: Names that hold one of their values by now, whichever branches ran.
        self._certain: set[str] = set()
        #: Names the command being read assigns.
        self._assigned: set[str] = set()
        self._written: dict[str, list[list[_Part]]] = {}
        #: The values each name may hold by now; an empty one while it may be unassigned.
        self._held: dict[str, list[list[_Part]]] = {}
        self._nesting = 0
        #: The command being read follows ``&&``, ``||`` or ``|``.
        self._conditional = False
        self._substitutions = 0
        self._heredocs = iter(self.bodies)
        #: Texts a second shell reads that knows this one's variables.
        self.programs: list[str] = []
        self._routes: ValueRoutes[_Part] = ValueRoutes(
            self.text,
            give=self._give,
            refer=lambda name: _Reference(name, expands=False),
            form=_formatted,
            quote=lambda word: _Text(word, quoted=True),
        )

    def run(self) -> None:
        """Read the whole text."""
        index = 0
        while index < len(self.text):
            check_evaluation_deadline()
            frame = self._frames[-1]
            if frame.kind == _QUOTES:
                index = self._quoted(index)
            elif frame.kind == _BRACES:
                index = self._in_braces(index, frame)
            else:
                index = self._code(index, frame)
        while self._frames:
            frame = self._frames.pop()
            if frame.kind in (_CODE, _BACKTICK):
                self._end_word(frame)
                frame.outer.clear()
                self._close_substitution(frame)
        self._routes.finish()
        self.programs = self._routes.programs

    # ── One step ────────────────────────────────────────────────────────────

    def _quoted(self, index: int) -> int:
        """Read one piece of a double-quoted string."""
        text = self.text
        if text[index] == '"':
            self._frames.pop()
            return index + 1
        plain = _PLAIN_QUOTED.match(text, index)
        if plain is None and text[index] != "}":
            return self._expansion(index, quoted=True)
        piece = plain.group() if plain is not None else "}"
        self._add(_Text(piece, quoted=True))
        return index + len(piece)

    def _in_braces(self, index: int, frame: _Frame) -> int:
        """Read one piece of the text in ``${name op text}``."""
        text = self.text
        char = text[index]
        if char == "}":
            self._frames.pop()
            return index + 1
        if char == '"':
            self._frames.append(_Frame(_QUOTES))
            return index + 1
        if char == "'" and not frame.in_quotes:
            return self._single_quoted(index)
        if char in "\\$`":
            return self._expansion(index, quoted=frame.in_quotes)
        plain = _PLAIN_CODE.match(text, index)
        piece = plain.group() if plain is not None else char
        self._add(_Text(piece, quoted=frame.in_quotes))
        return index + len(piece)

    def _code(self, index: int, frame: _Frame) -> int:
        """Read one piece of shell code."""
        text = self.text
        char = text[index]
        if frame.parts is None and char == "#":
            end = text.find("\n", index)
            return len(text) if end < 0 else end
        if frame.parts is None:
            past = self._element_key(index, frame)
            if past is not None:
                return past
        if char in _WORD_ENDS or char.isspace():
            return self._word_end(index, frame)
        if char == '"':
            self._add(_Text("", quoted=True))
            self._frames.append(_Frame(_QUOTES))
            return index + 1
        if char == "'":
            return self._single_quoted(index)
        plain = _PLAIN_CODE.match(text, index)
        if plain is None and char not in "#}":
            return self._expansion(index, quoted=False)
        piece = plain.group() if plain is not None else char
        self._add(_Text(piece, quoted=False))
        return index + len(piece)

    def _element_key(self, index: int, frame: _Frame) -> int | None:
        """The offset past ``[key]=`` in a list or ``name[key]=`` before a command, if it is there."""
        if frame.closes_at is not None:
            element = _ELEMENT.match(self.text, index)
            if element is None:
                return None
            self._add(_Text("", quoted=False))
            return element.end()
        if frame.command is not None and frame.command not in _DECLARES:
            return None
        assignment = _ELEMENT_ASSIGNMENT.match(self.text, index)
        if assignment is None:
            return None
        self._add(_Text("[]".join(assignment.groups()), quoted=False))
        return assignment.end()

    def _single_quoted(self, index: int) -> int:
        """Read ``'...'``; the offset past it."""
        end = self.text.find("'", index + 1)
        end = len(self.text) if end < 0 else end
        self._add(_Text(self.text[index + 1 : end], quoted=True))
        return end + 1

    def _word_end(self, index: int, frame: _Frame) -> int:
        """Read one character that ends a word."""
        text = self.text
        char = text[index]
        if char == "(" and self._opens_a_list(frame):
            return index + 1
        if char in _REDIRECTIONS and _is_a_descriptor(frame.parts):
            frame.parts = None
        self._end_word(frame)
        if text.startswith(_HERE_STRING, index):
            frame.here_string = True
            return index + len(_HERE_STRING)
        if text.startswith(_HEREDOC, index):
            body = next(self._heredocs, None)
            if body is not None:
                frame.input.append([_Text(body, quoted=True)])
            frame.redirects = True
            return index + len(_HEREDOC)
        if char in _REDIRECTIONS and text[index + 1 : index + 2] != "(":
            frame.redirects = True
            return index + 1
        if char == "|" and text[index - 1 : index] == ">":
            return index + 1
        if char == "&" and (
            text[index - 1 : index] in ("<", ">") or text[index + 1 : index + 2] == ">"
        ):
            return index + 1  # part of a redirection
        marks = _MARKS.match(text, index) if char == "(" and not frame.words else None
        if marks is not None and frame.command is not None:
            self._routes.defines(frame.command)
            frame.command, frame.input = None, []
            return marks.end()
        resumed: _Unfinished | None = None
        if char == "(":
            frame.depth += 1
            if frame.closes_at is None:
                self._open_parenthesis(index, frame)
        elif char == ")":
            frame.depth -= 1
            if frame.closes_at is None:
                resumed = self._close_substitution(frame)
            if frame.closes_at is not None and frame.depth <= frame.closes_at:
                frame.collects = frame.closes_at = None
                return index + 1
            if frame.depth < 0 and frame.kind == _CODE and len(self._frames) > 1:
                self._frames.pop()
                return index + 1
            frame.depth = max(frame.depth, 0)
        if char in _COMMAND_ENDS and frame.closes_at is None:
            self._end_command(index, frame)
            if char not in "()":
                self._report(frame, char if text[index : index + 2] != "||" else "")
            frame.command, frame.words, frame.input, frame.collects = None, [], [], None
            frame.redirects = False
        if resumed is not None:
            frame.command, frame.words = resumed.command, resumed.words
            frame.input, frame.collects = resumed.input, resumed.collects
        return index + 1

    def _open_parenthesis(self, index: int, frame: _Frame) -> None:
        """Begin a subshell, or a process substitution inside a command that goes on after it."""
        before = self.text[index - 1 : index]
        if before not in _REDIRECTIONS:
            frame.outer.append(None)
            self._report(frame, "(")
            self._routes.opened("(")
            return
        frame.outer.append(_Unfinished(frame.command, frame.words, frame.input, frame.collects))
        self._routes.opened(before + "(")

    def _report(self, frame: _Frame, separator: str) -> None:
        """Tell the routes about the command that ends here, once."""
        texts = [_as_typed(word) for word in frame.words]
        self._routes.ended(
            Command(frame.command, texts, frame.words, frame.input, [*map(_as_typed, frame.input)]),
            pipes=separator == "|",
        )
        frame.command, frame.words, frame.input = None, [], []

    def _end_command(self, index: int, frame: _Frame) -> None:
        """Settle which names the command ending at ``index`` has assigned for certain."""
        if len(self._frames) > 1:
            return
        text = self.text
        condition = text.startswith(_CONDITIONS, index)
        kept = frame.command is None or frame.command in _DECLARES
        runs_here = condition or text[index] in ";\n"
        if kept and runs_here and not (self._nesting or frame.depth or self._conditional):
            self._certain |= self._assigned
            self._held.update(self._written)
        self._assigned.clear()
        self._written.clear()
        if text[index] in "&|":
            # The second `&` of `&&` is no end of its own; one `&` puts the command behind.
            self._conditional = condition or text[index] == "|" or self._conditional
        else:
            self._conditional = False

    def _opens_a_list(self, frame: _Frame) -> bool:
        """Begin the list of ``name=(`` when that is what the word before ``(`` says."""
        parts = frame.parts
        if parts is None or len(parts) != 1 or not isinstance(parts[0], _Text):
            return False
        assignment = _ASSIGNMENT.fullmatch(parts[0].text)
        if assignment is None or parts[0].quoted:
            return False
        frame.parts = None
        self._assigned.add(assignment.group(1))
        frame.collects, frame.closes_at = assignment.group(1), frame.depth
        frame.depth += 1
        return True

    def _expansion(self, index: int, *, quoted: bool) -> int:
        """Read an escape, a substitution or a variable at ``index``."""
        text = self.text
        char = text[index]
        if char == "\\":
            if not text.startswith("\\\n", index):
                self._add(_Text(text[index + 1 : index + 2], quoted=True))
            return index + 2
        if char == "`":
            return self._backtick(index, quoted=quoted)
        if text.startswith(_SUBSTITUTION, index):
            self._open_substitution(index, _CODE, quoted=quoted)
            return index + 2
        if not quoted:
            opens = text.startswith(_ANSI_C_OPEN, index)
            ansi_c = ansi_c_string(text, index + len(_ANSI_C_OPEN)) if opens else None
            if ansi_c is not None:
                self._add(_Text(ansi_c[0], quoted=True))
                return ansi_c[1]
        special = _SPECIAL_PARAMETER.match(text, index)
        if special is not None:
            reference = _Reference("", expands=False)
            routes = self._routes
            holder = routes.arguments if _ARGUMENT.match(text, index) is not None else ""
            if _FIRST_ARGUMENT.match(text, index) is not None:
                holder = routes.shell_arguments
            if holder:
                expands = not quoted and not self._is_pattern(index)
                reference = _Reference(holder, expands=expands)
            self._add(reference)
            if special.group("braced"):
                return self._open_braces(special.end(), reference, quoted=quoted)
            return special.end()
        use = _USE.match(text, index)
        if use is None:
            self._add(_Text(char, quoted=True))
            return index + 1
        name, prefix = use.group(1) or use.group(3), use.group(2)
        if name == _LAST_WORD and self._reads_last_words:
            name = self._routes.last_word()
        expands = not quoted and prefix != "#" and not self._is_pattern(index)
        reference = _Reference(
            "" if prefix == "#" else name,
            expands=expands,
            any_name=prefix == "!",
            maybe_empty=name not in self._certain,
        )
        self._add(reference)
        return self._open_braces(use.end(), reference, quoted=quoted) if use.group(3) else use.end()

    def _open_braces(self, index: int, reference: _Reference, *, quoted: bool) -> int:
        """Begin the rest of ``${name...}``; the offset of its text."""
        subscript = _SUBSCRIPT.match(self.text, index)
        if subscript is not None:
            index = subscript.end()
        operator = _BRACE_OPERATOR.match(self.text, index)
        if operator is not None:
            reference.operator = operator.group()
            index = operator.end()
        self._frames.append(
            _Frame(_BRACES, parts=reference.text, reference=reference, in_quotes=quoted)
        )
        return index

    def _open_substitution(self, index: int, kind: str, *, quoted: bool) -> None:
        """Begin a substitution: a variable that holds what it prints, as far as that is shown."""
        self._substitutions += 1
        name = f"{_PRINTED}{self._substitutions}"
        expands = not quoted and not self._is_pattern(index)
        self._add(_Reference(name, expands=expands))
        self.values[name] = [[_UNKNOWN_PART]]
        self._routes.opened(_SUBSTITUTION)
        self._frames.append(_Frame(kind, prints_to=name))

    def _close_substitution(self, frame: _Frame) -> _Unfinished | None:
        """End a substitution or a subshell; the command that goes on, with what it now reads."""
        self._report(frame, "")
        texts = self._routes.closed(")")
        if frame.outer:
            resumed = frame.outer.pop()
            if resumed is not None:
                resumed.input = [*resumed.input, *texts]
            return resumed
        if frame.prints_to is not None and self._follows:
            self.values[frame.prints_to] += texts
        return None

    def _backtick(self, index: int, *, quoted: bool) -> int:
        """Open a backtick substitution, or close the one being read."""
        for position in range(len(self._frames) - 1, max(len(self._frames) - 4, 0), -1):
            if self._frames[position].kind == _BACKTICK:
                self._end_word(self._frames[position])
                self._frames[position].outer.clear()
                self._close_substitution(self._frames[position])
                del self._frames[position:]
                return index + 1
        self._open_substitution(index, _BACKTICK, quoted=quoted)
        return index + 1

    # ── What was found ──────────────────────────────────────────────────────

    def _add(self, part: _Part) -> None:
        """Add ``part`` to the word, or the braces, being read."""
        for frame in reversed(self._frames):
            if frame.kind != _QUOTES:
                if frame.parts is None:
                    frame.parts = []
                frame.parts.append(part)
                return

    def _end_word(self, frame: _Frame) -> None:
        """Record the word that ends here: a value, a use, or a name bash reads."""
        parts, frame.parts = frame.parts, None
        if parts is None:
            return
        here_string, frame.here_string = frame.here_string, False
        if len(parts) > 1 or (isinstance(parts[0], _Text) and parts[0].quoted):
            self.quoted.append(_as_typed(parts))
        if here_string:
            frame.input.append(parts)
            return
        if frame.redirects:
            frame.redirects = False
            self._use(parts)
            return
        if frame.collects is not None:
            self.values.setdefault(frame.collects, []).append(parts)
            self._hold(frame.collects, [parts])
            self._use(parts)
            return
        if self._assigns(parts, frame):
            return
        if frame.command is None:
            word = _as_typed(parts)
            if word in OPENERS:
                self._routes.opened(word)
            elif word in CLOSERS:
                self._routes.closed(word)
            if word in _OPENS:
                self._nesting += 1
            elif word in _CLOSES:
                self._nesting = max(self._nesting - 1, 0)
            if word not in _BEFORE_COMMAND:
                frame.command = word
        else:
            frame.words.append(parts)
            if frame.command == _FUNCTION:
                self._routes.defines(_as_typed(parts))
                frame.command, frame.words = None, []
                return
            if frame.command == _UNSET:
                self._certain.discard(_as_typed(parts))
            if frame.command in _LOOPS and len(frame.words) <= 2:
                if len(frame.words) == 1:
                    frame.loop_name = _as_typed(parts)
                elif _as_typed(parts) == _IN:
                    frame.collects = frame.loop_name
                return
            if frame.command == _CASE and len(frame.words) == 1:
                return
        self._use(parts)

    def _assigns(self, parts: list[_Part], frame: _Frame) -> bool:
        """Whether the word is an assignment, whose value is then recorded."""
        first = next((part for part in parts if part != _Text("", quoted=True)), None)
        if not isinstance(first, _Text):
            return False
        if first.quoted and frame.command not in _DECLARES:
            return False
        assignment = _ASSIGNMENT.match(first.text)
        if assignment is None:
            return False
        name = assignment.group(1)
        #: The other elements of the list keep their values, and may have none.
        element = first.text.startswith("[", assignment.end(1))
        if not element:
            self._assigned.add(name)
        given = self.values.setdefault(name, [])
        value: list[_Part] = [_Text(first.text[assignment.end() :], quoted=first.quoted)]
        value += parts[parts.index(first) + 1 :]
        if assignment.group(2):
            value = [_Reference(name, expands=False), *value]
        written = [value]
        if any(_is_plain_use(part, name) for part in value):
            # The value is built from the name's own: from each it may hold by now.
            held = self._held.get(name, [[]])
            written = [_with_own_value(value, name, before) for before in held]
            if element and [] not in held:
                written.append(_with_own_value(value, name, []))
        given += written
        if not element:
            self._written[name] = written
        self._hold(name, written)
        return True

    def _give(self, name: str, value: list[_Part]) -> None:
        """Record a value ``name`` gets by another route than an assignment."""
        if not self._follows:
            return
        self.values.setdefault(name, []).append(value)
        self._hold(name, [value])

    def _hold(self, name: str, values: list[list[_Part]]) -> None:
        """Note that ``name`` may hold ``values`` from here on, besides what it held."""
        held = [*self._held.get(name, [[]]), *values]
        if len(held) > _MAX_HELD:
            # An unknown value stands for those left out; the empty one is kept.
            unset: list[list[_Part]] = [[]] if [] in held else []
            held = [*unset, [_UNKNOWN_PART], *held[2 - _MAX_HELD :]]
        self._held[name] = held

    def _use(self, parts: list[_Part]) -> None:
        if any(isinstance(part, _Reference) and part.expands for part in parts):
            self.words.append(parts)

    def _is_pattern(self, index: int) -> bool:
        """Whether ``index`` is where bash matches a string and expands no pathname."""
        spans = self._unexpanded
        while self._next_span < len(spans) and spans[self._next_span][1] <= index:
            self._next_span += 1
        return self._next_span < len(spans) and spans[self._next_span][0] <= index


def _arithmetic_spans(text: str) -> list[tuple[int, int]]:
    """Where arithmetic with no command in it stands, whose variables name no path."""
    spans: list[tuple[int, int]] = []
    found = _ARITHMETIC.search(text)
    while found is not None:
        check_evaluation_deadline()
        depth, past = 0, found.end()
        for edge in _ARITHMETIC_EDGE.finditer(text, found.end()):
            past = edge.end()
            if edge.group() == "(" and (
                text[edge.start() - 1] != "$" or text[past : past + 1] == "("
            ):
                depth += 1
            elif edge.group() == ")" and depth:
                depth -= 1
            else:
                if edge.group() == ")" and text[past : past + 1] == ")":
                    past += 1
                    spans.append((found.start(), past))
                break
        found = _ARITHMETIC.search(text, past)
    return spans


def _joined(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """``spans`` in order, those that overlap made one."""
    joined: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined


def _is_a_descriptor(parts: list[_Part] | None) -> bool:
    """Whether the word right before a redirection is its number (``2>``)."""
    if parts is None or len(parts) != 1 or not isinstance(parts[0], _Text):
        return False
    return parts[0].text.isdigit() and not parts[0].quoted


def _formatted(parts: list[_Part], printed: list[_Part]) -> list[_Part]:
    """A format of ``printf`` with ``printed`` for each conversion."""
    written: list[_Part] = []
    for part in parts:
        if not isinstance(part, _Text):
            written.append(part)
            continue
        copied = 0
        for found in _CONVERSION.finditer(part.text):
            written.append(_Text(part.text[copied : found.start()], quoted=part.quoted))
            written += printed or [_UNKNOWN_PART]
            copied = found.end()
        written.append(_Text(part.text[copied:], quoted=part.quoted))
    return written


def _is_plain_use(part: _Part, name: str) -> bool:
    """Whether ``part`` is ``$name`` or ``${name}``, with no operator."""
    return isinstance(part, _Reference) and part.name == name and not part.operator


def _with_own_value(value: list[_Part], name: str, before: list[_Part]) -> list[_Part]:
    """``value`` with each ``$name`` in it replaced by ``before``, its value until now."""
    if len(before) > _MAX_COMBINATIONS:
        before = [_UNKNOWN_PART]
    written: list[_Part] = []
    for part in value:
        written += before if _is_plain_use(part, name) else [part]
    return written if len(written) <= 2 * _MAX_COMBINATIONS else [_UNKNOWN_PART, *value]


def _as_typed(parts: Iterable[_Part]) -> str:
    """A word with its quotes removed and its variables as they are."""
    return "".join(
        part.text if isinstance(part, _Text) else f"${{{part.name or '_'}}}" for part in parts
    )


def _has_glob(text: str) -> bool:
    return not _GLOB_CHARACTERS.isdisjoint(text)


def _add_matched_text(text: str, values: dict[str, list[list[_Part]]]) -> None:
    """Give ``BASH_REMATCH`` the left side of every ``=~`` in ``text`` as its value."""
    at = text.find(_MATCH_OPERATOR)
    while at >= 0:
        check_evaluation_deadline()
        window = text[max(0, at - _LONGEST_LEFT_SIDE) : at]
        begin = max(window.rfind(end) + len(end) if end in window else 0 for end in _TERM_ENDS)
        left = window[begin:].translate(_WITHOUT_QUOTES).strip()
        value: list[_Part] = []
        copied = 0
        for use in _USE.finditer(left):
            value.append(_Text(left[copied : use.start()], quoted=False))
            value.append(_Reference(use.group(1) or use.group(3), expands=False))
            copied = use.end()
        value.append(_Text(left[copied:], quoted=False))
        values.setdefault(_MATCHED, []).append(value)
        at = text.find(_MATCH_OPERATOR, at + len(_MATCH_OPERATOR))


class _Speller:
    """Writes values into words."""

    def __init__(
        self,
        values: Mapping[str, list[list[_Part]]],
        inherited: Mapping[str, list[list[_Part]]],
        *,
        any_name: bool,
    ) -> None:
        self._values = values
        #: What the variables of the shell that starts this one hold.
        self._inherited = inherited
        self._any_name = any_name
        self._known: dict[str, list[str]] = {}
        self._open: list[str] = []
        #: How often a name was met while its own values were being written out.
        self._cycles = 0
        #: How many variables deep the writing is, through values and defaults.
        self._depth = 0
        self._spelled = 0

    def _count(self, number: int) -> None:
        self._spelled += number
        if self._spelled > _MAX_SPELLINGS:
            raise _TooManyError

    def values_of(self, name: str) -> list[str]:
        """Every text the variable ``name`` may hold, as far as the text shows it."""
        known = self._known.get(name)
        if known is not None:
            return known
        given = [*self._values.get(name, []), *self._inherited.get(name, [])]
        if name in self._open:
            # A value built from the name itself (`x=$x/*`): the ones it began with.
            self._cycles += 1
            given = [value for value in given if all(isinstance(part, _Text) for part in value)]
        cycles = self._cycles
        self._open.append(name)
        found: dict[str, None] = {}
        for value in given:
            found.update(dict.fromkeys(self._texts(value, as_value=True)))
        self._open.pop()
        if cycles == self._cycles and name not in self._open:
            self._known[name] = list(found)  # else it depends on where the reading began
        return list(found)

    def separators(self) -> str:
        """The characters ``IFS`` is given that are blanks nowhere else."""
        given = "".join(self.values_of(_SEPARATORS)) if _SEPARATORS in self._values else ""
        return "".join(char for char in set(given) if not char.isspace() and char not in "*?[")

    def word(self, parts: list[_Part]) -> list[str]:
        """The glob words bash makes of a word whose variables hold a glob."""
        if not any(
            isinstance(part, _Reference)
            and part.expands
            and any(map(_has_glob, self._options(part, as_value=False)))
            for part in parts
        ):
            return []
        return [
            word
            for text in self._texts(parts, as_value=False)
            for word in text.split()
            if _has_glob(word)
        ]

    def _texts(self, parts: Sequence[_Part], *, as_value: bool) -> list[str]:
        """Every way ``parts`` read; past a bound, with one variable varied at a time."""
        options = [self._options(part, as_value=as_value) for part in parts]
        combinations = 1
        for option in options:
            combinations *= len(option)
            if combinations > _MAX_COMBINATIONS:
                break
        else:
            self._count(combinations)
            return ["".join(chosen) for chosen in itertools.product(*options)]
        found: list[str] = []
        others = [option[0] if len(option) == 1 else _UNKNOWN for option in options]
        for index, option in enumerate(options):
            if len(option) > 1:
                self._count(len(option))
                before, after = "".join(others[:index]), "".join(others[index + 1 :])
                found += [f"{before}{text}{after}" for text in option]
        return found

    def _options(self, part: _Part, *, as_value: bool) -> list[str]:
        """What ``part`` may be, as text of a value or of a word bash expands."""
        if isinstance(part, _Text):
            as_text = part.quoted and not as_value
            return [part.text.translate(_QUOTED_AS_ONE_CHARACTER if as_text else _AS_ONE_CHARACTER)]
        self._depth += 1
        if self._depth > _MAX_CHAIN:
            raise _TooManyError
        found = self._reference(part, as_value=as_value)
        self._depth -= 1
        if as_value or part.expands:
            return found
        quoted = [
            text if "$" in text else text.translate(_QUOTED_AS_ONE_CHARACTER) for text in found
        ]
        return list(dict.fromkeys(quoted))

    def _reference(self, part: _Reference, *, as_value: bool) -> list[str]:
        """The texts of a variable, its operator applied."""
        invented = is_made_up(part.name) or part.name.startswith(_PRINTED)
        unknown = f"${{{part.name}}}" if part.name and not invented else _UNKNOWN
        if part.any_name or (self._any_name and part.name):
            names = list(self._values)
        else:
            names = [part.name] if part.name else []
        held = list(dict.fromkeys(itertools.chain(*map(self.values_of, names))))
        if held and part.maybe_empty and "" not in held:
            held.append("")
        operator = part.operator.lstrip(":") or part.operator
        if operator in ("", "?"):
            return held or [unknown]
        if operator in ("-", "=", "+"):
            given = self._texts(part.text, as_value=as_value)
            if operator == "+":
                return list(dict.fromkeys(["", *given]))
            return list(dict.fromkeys([*(held or [unknown]), *given]))
        # Cut or replaced text: which part is left is not known, only whether it can hold a glob.
        written = _as_typed(part.text) if operator in ("/", "//") else ""
        replacement = written.partition("/")[2]
        if _has_glob(replacement) or any(map(_has_glob, held)):
            return ["*"]
        return [unknown]


def _values_given_by_defaults(parts: Iterable[_Part], values: dict[str, list[list[_Part]]]) -> None:
    """Add the value each ``${name:=text}`` in ``parts`` assigns."""
    waiting = list(parts)
    while waiting:
        part = waiting.pop()
        if isinstance(part, _Reference):
            if part.name and part.operator.endswith("="):
                values.setdefault(part.name, []).append(part.text)
            waiting.extend(part.text)


def expanded_glob_words(
    text: str,
    *,
    second_shell: bool = False,
    _depth: int = 0,
    _inherited: ChainMap[str, list[list[_Part]]] | None = None,
) -> list[str]:
    """The words holding a glob character that ``text``'s variables hand to pathname expansion.

    With ``second_shell`` some shell may read quoted text of ``text`` again, so each quoted
    word and heredoc body is read as a text of its own as well.
    """
    inherited = ChainMap({}) if _inherited is None else _inherited
    if "$" not in text and "`" not in text:
        return []
    if not (inherited or _has_glob(text) or _ANSI_C_OPEN in text):
        return []
    for routes in (True, False):
        reader = _read(text, routes=routes)
        try:
            words = _spelled(reader, inherited)
            break
        except _TooManyError as exc:
            log_and_continue(
                logger,
                exc,
                reason="the values make more words than are written out, so they are written "
                "without the routes of ValueRoutes, and if there are still too many, every value "
                "holding a glob is reported as it stands and stays judged",
                level=logging.DEBUG,
            )
    else:
        words = dict.fromkeys(_glob_words_of(reader.values))
    values = reader.values
    if second_shell and _depth < _MAX_SHELL_DEPTH:
        for body in [*reader.bodies, *reader.quoted]:
            if "=" in body or "=" in text:
                words.update(
                    dict.fromkeys(expanded_glob_words(body, second_shell=True, _depth=_depth + 1))
                )
        known = inherited.new_child(values)
        for body in dict.fromkeys(reader.programs):
            inner = expanded_glob_words(
                body, second_shell=True, _depth=_depth + 1, _inherited=known
            )
            words.update(dict.fromkeys(inner))
    return list(
        dict.fromkeys(
            word.replace(_LITERAL_CHARACTER, "?")
            for word in words
            if _LITERAL_LINE_BREAK not in word
        )
    )


def _read(text: str, *, routes: bool) -> _Reader:
    """``text`` read, with the values that defaults and matches give."""
    reader = _Reader(text, routes=routes)
    reader.run()
    for parts in [*reader.words, *itertools.chain(*reader.values.values())]:
        _values_given_by_defaults(parts, reader.values)
    if _MATCHED in text:
        _add_matched_text(text, reader.values)
    return reader


def _spelled(reader: _Reader, inherited: ChainMap[str, list[list[_Part]]]) -> dict[str, None]:
    """The glob words of what was read, with the values written in."""
    any_name = _NAME_REFERENCE.search(reader.text) is not None
    speller = _Speller(reader.values, inherited, any_name=any_name)
    splits = str.maketrans(dict.fromkeys(speller.separators(), " "))
    words: dict[str, None] = {}
    for parts in reader.words:
        check_evaluation_deadline()
        found = speller.word(parts)
        words.update(dict.fromkeys(found))
        if splits:
            split = " ".join(found).translate(splits).split()
            words.update(dict.fromkeys(filter(_has_glob, split)))
    return words


def _glob_words_of(values: dict[str, list[list[_Part]]]) -> list[str]:
    """Every glob word of every value, as it stands."""
    return [
        word
        for value in itertools.chain(*values.values())
        for word in "".join(
            part.text.translate(_AS_ONE_CHARACTER) if isinstance(part, _Text) else _UNKNOWN
            for part in value
        ).split()
        if _has_glob(word)
    ]
