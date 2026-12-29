"""Find heredocs in shell text, by bash's grammar.

Plan 00466 N120. Every caller that separates a heredoc body from the shell
around it must first agree on where a heredoc STARTS and what closes it. Three
regexes did that with three delimiter charsets, and none accepted ``<<\\EOF``.
A delimiter a site failed to recognise exposed the body to it as shell, so a
prose apostrophe there broke the tokeniser behind the write-target guards.

The rules pinned here, all bash's (5.2):

1. ``<<`` and ``<<-`` open a heredoc; ``<<<`` is a here-string and never does.
2. The delimiter is the next WORD: optional blanks, then characters up to an
   unquoted metacharacter (blank, newline, ``|&;()<>``). Any word is legal,
   ``EOF-1``, ``END.MD`` and ``my-notes`` included.
3. The delimiter is that word after quote removal (``'...'``, ``"..."``,
   ``\\x``, ``$'...'`` decoded, ``$"..."``). ANY quoting in it makes the body
   literal, so ``<<\\EOF``, ``<<E"O"F`` and ``<<$'EOF'`` are quoted heredocs
   closed by ``EOF``. A ``$( )``, ``$(( ))`` or backtick span in the word is
   kept verbatim, blanks and quotes included, and quotes inside it do not
   make the heredoc quoted: ``<<$(echo)`` is closed by the line ``$(echo)``.
4. ``<<`` is an operator only where bash reads a command: at top level, in a
   ``$( )``, ``<( )`` or ``>( )`` and in a backtick substitution (also inside
   double quotes, which is what makes ``-m "$(cat <<'EOF' ... EOF)"`` a
   heredoc). Inside quotes, a
   comment, ``${ }``, ``$[ ]``, ``$(( ))``, a bare ``(( ))``, an array
   ``a=( )`` or a pattern ``@( )`` it is text or a shift. A ``#`` right after
   an opening backtick starts a comment, which ends at the newline or at the
   closing backtick. An ANSI-C ``$'...'`` string ends at its first UNESCAPED
   quote; ``$$`` is the pid, so a quote after it is a plain one.
5. A backtick substitution ends at its first unescaped backtick, whatever
   quotes sit in between; an operator it opened gets no body outside it.
6. Bodies start after the next newline that is not inside a quote, and one
   closes only on a line that IS the delimiter (after leading tabs, for
   ``<<-``). Inside a substitution, ``EOF)`` also ends it, as bash does. An
   UNQUOTED body joins a line ending in an odd run of backslashes to the next
   before it compares; a quoted body joins nothing.
7. A backslash-newline outside a quoted body, a single-quoted string, an
   ANSI-C string and a comment is removed before bash reads the line.

**Where the scanner cannot be sure how bash splits operators from bodies, it
STOPS** (Plan 00466 N101 round 10, coordinator ruling). A heredoc bash sees
and the scanner misses is as unsafe as the reverse: its body is then read as
commands, and a fake ``<<Y`` in it hides later lines bash runs. So past
``stopped_at`` no body is reported, every newline is a command break, and a
caller that denies on what a command does must treat that text as
unreadable. The uncertain shapes: an unterminated quote or substitution, a
``$((``/``((`` bash re-parses as subshells, a backslash-newline that glues a
two-character token (``$\\⏎(``, ``a\\⏎#``), a ``${``/``$[`` in a delimiter
word, a newline inside an expansion or array while a body is pending, and a
backtick substitution whose end falls inside a quote, a comment or a body.
Round 11 adds two: the reserved word ``case`` inside a substitution, whose
patterns end in a ``)`` that closes nothing (only where bash reads a command
word, so an argument spelled ``case`` stops nothing), and a newline inside a substitution
while an operator opened outside it is pending (bash starts that body after
the substitution).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.ansi_c import ansi_c_string
from claude_code_hooks_daemon.utils.evaluation_clock import CHECK_STRIDE, check_evaluation_deadline
from claude_code_hooks_daemon.utils.request_memo import request_memoised

#: Characters after which an unquoted ``#`` starts a WORD, and so a comment.
COMMENT_PRECEDERS: Final[str] = " \t\n;&|()<>"

_HEREDOC: Final[str] = "<<"
_STRIP_TABS: Final[str] = "-"
_BLANKS: Final[str] = " \t"
_NEWLINE: Final[str] = "\n"
_TAB: Final[str] = "\t"
_BACKSLASH: Final[str] = "\\"
_CONTINUATION: Final[str] = "\\\n"
_METACHARACTERS: Final[str] = " \t\n|&;()<>"
_DOUBLE_QUOTE_ESCAPABLE: Final[str] = '$`"\\\n'
_SUBSTITUTION_CLOSE: Final[str] = ")"
_PID: Final[str] = "$$"
_ANSI_C_OPEN: Final[str] = "$'"
_LOCALE_OPEN: Final[str] = '$"'
_SUBSTITUTION_OPEN: Final[str] = "$("
_ARITHMETIC_OPEN: Final[str] = "$(("
_PARAMETER_OPEN: Final[str] = "${"
_BRACKET_OPEN: Final[str] = "$["
_BARE_ARITHMETIC_OPEN: Final[str] = "(("
#: Characters before a bare ``((`` that leave it at the start of a command.
_COMMAND_START_PRECEDERS: Final[str] = " \t\n;&|("
#: What a ``$`` joined by a backslash-newline would turn into a token.
_GLUE_AFTER_DOLLAR: Final[str] = "({['\"$"
#: What a word character joined by a backslash-newline would turn into a
#: token: ``a(`` opens an array or pattern, ``a#`` is no comment.
_GLUE_AFTER_WORD: Final[str] = "(#"
#: Characters that make a two-character token with themselves: ``((``,
#: ``<<`` and the ``))`` that closes an arithmetic expansion.
_GLUE_DOUBLED: Final[str] = "(<)"
#: What a ``$`` joined by a backslash-newline turns into an expansion inside
#: double quotes.
_GLUE_AFTER_DOLLAR_IN_DOUBLE: Final[str] = "({[$"
_ASSIGNMENT_WORD: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=\Z"
)
#: The ``case`` reserved word, whose patterns end in a ``)`` that closes
#: nothing. Checked in a ``$( )`` span's text with its continuations removed.
_CASE_WORD: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s;&|()<>`])case(?=[\s;&|()<>]|$)")
_CASE: Final[str] = "case"
#: Operators a command word follows.
_COMMAND_WORD_PRECEDERS: Final[str] = "\n;&|("
#: Reserved words a command word follows, when each is a command word itself.
_BEFORE_A_COMMAND_WORD: Final[frozenset[str]] = frozenset(
    {"!", "{", "then", "else", "elif", "do", "if", "while", "until", "time", "coproc"}
)
#: Reserved words whose NAME word a compound command follows.
_NAMING_KEYWORDS: Final[frozenset[str]] = frozenset({"function", "coproc"})
_TIME: Final[str] = "time"
_TIME_POSIX: Final[str] = "-p"
_ASSIGNMENT_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?="
)
_PROCESS_SUBSTITUTION_OPENERS: Final[str] = "<>"
#: A newline ending a line whose trailing backslash run is odd: the
#: continuation bash removes. A backslash before a carriage return escapes
#: the ``\r`` instead, and bash joins nothing there.
_ODD_CONTINUATION: Final[re.Pattern[str]] = re.compile(r"(?<!\\)(?:\\\\)*(\\\n)")

_UNQUOTED: Final[str] = "unquoted"
_DOUBLE: Final[str] = "double"
_SUBSTITUTION: Final[str] = "substitution"
_BACKTICK: Final[str] = "backtick"
_ARITHMETIC: Final[str] = "arithmetic"
_PARAMETER: Final[str] = "parameter"
_BRACKET: Final[str] = "bracket"
_ARRAY: Final[str] = "array"
_PATTERN: Final[str] = "pattern"

#: Frames in which bash reads a command, so ``<<`` can be an operator.
_OPERATOR_FRAMES: Final[frozenset[str]] = frozenset({_UNQUOTED, _SUBSTITUTION, _BACKTICK})
#: Frames in which an unquoted ``#`` at a word start begins a comment.
_COMMENT_FRAMES: Final[frozenset[str]] = frozenset({_UNQUOTED, _SUBSTITUTION, _BACKTICK, _ARRAY})
#: Frames holding words, not commands: a body cannot start inside one.
_WORD_FRAMES: Final[frozenset[str]] = frozenset(
    {_PARAMETER, _BRACKET, _ARITHMETIC, _ARRAY, _PATTERN}
)
#: Frames that close at their matching ``)``.
_PAREN_FRAMES: Final[frozenset[str]] = frozenset({_SUBSTITUTION, _ARRAY, _PATTERN})
#: Substitution frames, command and process, in which bash reads a command.
_COMMAND_SUBSTITUTION_FRAMES: Final[frozenset[str]] = frozenset({_SUBSTITUTION, _BACKTICK})
#: Characters a join-mode scan never glues forward from: a quote or escape
#: opens a span read whole, a ``#`` may open a comment, and a blank or a
#: newline ends a token.
_NO_GLUE_LOOKAHEAD: Final[str] = "'\"`\\#" + _BLANKS + _NEWLINE
#: Glues a join-mode scan joins before it stops at the next, as a plain scan
#: does. No command written by hand comes near it.
_MAX_GLUE_JOINS: Final[int] = 256

#: The line git writes above a conflict: seven signs at its start, a blank and a name.
_CONFLICT_OPENS: Final[re.Pattern[str]] = re.compile(r"^<{7}(?= [^\s<])", re.MULTILINE)


def conflict_openers_blanked(text: str) -> str:
    """``text`` without the signs of each line that opens a merge conflict, offsets kept.

    They look like the start of a here-string, and hand nothing over (GitHub #1283).
    """
    return _CONFLICT_OPENS.sub(lambda signs: " " * len(signs[0]), text)


@dataclass(frozen=True)
class HeredocOperator:
    """One ``<<`` operator: its span in the text and the delimiter it names."""

    start: int
    end: int
    delimiter: str
    quoted: bool
    strip_tabs: bool


@dataclass(frozen=True)
class Heredoc:
    """An operator and its body, as offsets into the scanned text.

    ``body_start`` to ``closer_end`` covers the body lines and the closing line,
    without the newline after it. Unterminated, all three run to the end.
    """

    operator: HeredocOperator
    body_start: int
    closer_start: int
    closer_end: int
    terminated: bool

    def body(self, text: str) -> str:
        """The body lines, without the newline before the closer."""
        if not self.terminated:
            return text[self.body_start :]
        return text[self.body_start : max(self.body_start, self.closer_start - 1)]


@dataclass(frozen=True)
class HeredocScan:
    """Every heredoc in the text, each newline that ENDS a command, and more.

    ``breaks`` are top-level newlines only: one inside a quoted argument or a
    substitution continues the command, and one inside a body is data.

    ``stopped_at`` is where the scanner could no longer be sure how bash
    splits operators from bodies (see the module docstring), or None. No
    heredoc is reported past it and every later newline is a break.

    ``continuations`` are the offsets of the backslashes whose
    backslash-newline :func:`remove_line_continuations` removes: every one
    bash removes, plus those in quoted strings and quoted bodies whose removal
    moves no boundary. Kept: one in a comment, one that stopped the scan, and
    one in a quoted body whose removal would change which line closes it.

    ``comments`` are the spans of the comments bash skips, each from its ``#``
    to the end of its text. None is reported that ends past ``stopped_at``.
    """

    heredocs: list[Heredoc] = field(default_factory=list)
    breaks: list[int] = field(default_factory=list)
    stopped_at: int | None = None
    continuations: list[int] = field(default_factory=list)
    comments: list[tuple[int, int]] = field(default_factory=list)


def find_heredoc_operators(line: str) -> list[HeredocOperator]:
    """Every heredoc operator on one line, in order. See the module docstring.

    A line is often a fragment -- the opener of ``-m "$(cat <<'EOF'`` leaves
    its substitution open -- so every operator the scan read is reported,
    whether or not the scan could place its body.
    """
    scanner = _Scanner(line)
    scanner.run()
    return scanner.operators


def _fresh_scan(scan: HeredocScan) -> HeredocScan:
    """``scan`` with its own lists, for a caller of the memoised :func:`scan_heredocs`."""
    return HeredocScan(
        list(scan.heredocs),
        list(scan.breaks),
        scan.stopped_at,
        list(scan.continuations),
        list(scan.comments),
    )


@request_memoised(_fresh_scan)
def scan_heredocs(text: str) -> HeredocScan:
    """Every heredoc in ``text`` with its body, and where each command ends."""
    return _Scanner(text).run()


def substitution_end(text: str, open_paren: int) -> int | None:
    """Index just past the ``)`` closing the command or process substitution
    whose ``(`` is at ``open_paren``, read by bash's grammar: heredoc bodies,
    quotes, comments and nested expansions included. None when the scan
    cannot be sure where it ends (see ``stopped_at``) or it never does."""
    scanner = _Scanner(text, start=open_paren + 1, outer=_Frame(_SUBSTITUTION, open_paren, 1))
    return scanner.run_to_close()


def remove_line_continuations(command: str, *, keep_quoted: bool = False) -> str:
    """``command`` with each backslash-newline in ``scan.continuations`` removed.

    Derived from the scan, so a rescan of the result finds the same heredocs,
    breaks and stop as the raw text did (Plan 00466 N101 round 10, MAJOR B).

    Two differences from the plain scan (round 11, MAJOR D). A
    backslash-newline that glues two characters into one token (``$\\⏎(``)
    is joined, as bash joins it before it reads the token, so the result
    holds the token bash read and that stop has nothing left to be unsure
    of. And past a stop every backslash-newline ending an odd backslash run
    is joined, as the regex before the scanner joined it: the text there is
    read as commands, and a pattern split across lines must be seen whole.
    Two stay, because joining either would undo the stop in the rescan: one a
    quoted body kept to keep its closer, and a glue past the join bound.

    With ``keep_quoted`` a backslash-newline inside single quotes, ANSI-C quotes
    or a quoted heredoc body is kept, as bash keeps it, for a caller that judges
    the text a shell later runs from it.
    """
    if _CONTINUATION not in command:
        return command
    scanner = _Scanner(command, join_glue=True, keep_quoted=keep_quoted)
    scan = scanner.run()
    text = scanner.text
    removed = dict.fromkeys(scan.continuations, len(_CONTINUATION))
    if scan.stopped_at is not None:
        for match in _ODD_CONTINUATION.finditer(text):
            start = match.start(1)
            if start >= scan.stopped_at and start not in scanner.kept:
                removed[start] = match.end(1) - start
    parts: list[str] = []
    copied_to = 0
    for index in sorted(removed):
        parts.append(text[copied_to:index])
        copied_to = index + removed[index]
    parts.append(text[copied_to:])
    return "".join(parts)


@dataclass
class _Frame:
    """One scanning context: where it opened, its paren depth, and for a
    backtick substitution the offset of its closing backtick."""

    context: str
    start: int = 0
    depth: int = 0
    end: int = -1


class _Scanner:
    """A context stack over the text: quotes, substitutions, expansions."""

    def __init__(
        self,
        text: str,
        *,
        start: int = 0,
        outer: _Frame | None = None,
        join_glue: bool = False,
        keep_quoted: bool = False,
    ) -> None:
        self._text = text
        self._join_glue = join_glue
        self._keep_quoted = keep_quoted
        self._glue_joins = 0
        #: Quoted-body continuations kept because removing one moves a closer.
        self.kept: set[int] = set()
        self._index = start
        self._stack: list[_Frame] = [_Frame(_UNQUOTED)]
        if outer is not None:
            self._stack.append(outer)
        self._backticks: list[_Frame] = []
        self._pending: list[HeredocOperator] = []
        self.operators: list[HeredocOperator] = []
        self._continuations: set[int] = set()
        self._heredocs: list[Heredoc] = []
        self._breaks: list[int] = []
        self._comments: list[tuple[int, int]] = []
        #: Each `)` that closed a part of a word: ``$( )``, ``$(( ))``, ``<( )``, an array.
        self._word_closers: set[int] = set()
        self._stopped_at: int | None = None
        #: ``keep_quoted``: the quoting a shell running the quoted body being read is in.
        self._body_quoting = _ScriptQuoting()
        #: The last recorded quoted-body continuation and the closing view of the
        #: normalised line through it, carried to the line it joins.
        self._joined_through: tuple[int, str] | None = None

    @property
    def text(self) -> str:
        """The text scanned: the input, less any glue a join-mode scan
        joined. Every offset the scan reports is into this text."""
        return self._text

    def run(self) -> HeredocScan:
        steps = 0
        while self._step():
            steps += 1
            if steps % CHECK_STRIDE == 0:
                # A guard's evaluation deadline, when one is bound (a no-op otherwise).
                check_evaluation_deadline()
        return self._finish()

    def run_to_close(self) -> int | None:
        """Scan until the frame the scan started in closes; see
        :func:`substitution_end`."""
        outer = self._stack[1]
        while self._step():
            if all(frame is not outer for frame in self._stack):
                return None if self._stopped_at is not None else self._index
        return None

    def _step(self) -> bool:
        """Advance over one construct; False once the text is done with."""
        if self._index >= len(self._text):
            return False
        if self._backticks and self._index >= self._backticks[-1].end:
            innermost = self._backticks[-1]
            if self._stack[-1] is not innermost or self._index > innermost.end:
                self._leave_backtick_early(innermost)
                return True
        frame = self._stack[-1]
        if frame.context == _DOUBLE:
            return self._double_quoted(frame)
        return self._unquoted(frame)

    # -- stopping ----------------------------------------------------------

    def _stop(self, at: int) -> None:
        """Report nothing as a body from ``at`` on; see the module docstring."""
        self._stopped_at = at if self._stopped_at is None else min(self._stopped_at, at)
        self._pending = []

    def _leave_backtick_early(self, frame: _Frame) -> None:
        """Bash ended ``frame`` at its first unescaped backtick, and the scan
        reached it inside something else: resume after it, uncertain."""
        self._stop(frame.start)
        while self._stack[-1] is not frame:
            self._stack.pop()
        self._stack.pop()
        self._backticks.pop()
        self._index = frame.end + 1

    def _finish(self) -> HeredocScan:
        end = len(self._text)
        if len(self._stack) > 1:
            # An expansion, quote or substitution still open at the end: bash
            # reads on for its close, so nothing after its start is certain.
            self._stop(self._stack[1].start)
        heredocs = self._heredocs + [
            Heredoc(operator, end, end, end, terminated=False) for operator in self._pending
        ]
        breaks = self._breaks
        stopped_at = self._stopped_at
        if stopped_at is not None:
            heredocs = [heredoc for heredoc in heredocs if heredoc.closer_end <= stopped_at]
            later = (i for i in range(stopped_at, end) if self._text[i] == _NEWLINE)
            breaks = sorted({*(b for b in breaks if b < stopped_at), *later})
        comments = [span for span in self._comments if stopped_at is None or span[1] <= stopped_at]
        return HeredocScan(heredocs, breaks, stopped_at, sorted(self._continuations), comments)

    # -- contexts ----------------------------------------------------------

    def _double_quoted(self, frame: _Frame) -> bool:
        if self._join_glue and self._text[self._index] == "$":
            self._join_glue_after(self._index, in_double=True)
        text, index = self._text, self._index
        char = text[index]
        if char == _BACKSLASH:
            if text.startswith(_CONTINUATION, index):
                self._continuations.add(index)
            self._index += 2
        elif char == '"':
            self._stack.pop()
            self._index += 1
        elif text.startswith(_PID, index):
            self._index += len(_PID)
        elif self._open_expansion(index):
            pass
        elif char == "`":
            return self._backtick(frame)
        else:
            self._index += 1
        return True

    def _unquoted(self, frame: _Frame) -> bool:
        if self._join_glue and self._text[self._index] not in _NO_GLUE_LOOKAHEAD:
            self._join_glue_after(self._index, in_double=False)
        text, index = self._text, self._index
        char = text[index]
        context = frame.context
        if char == _NEWLINE:
            return self._newline(frame)
        if char == _BACKSLASH:
            return self._backslash()
        if text.startswith(_PID, index):
            self._index += len(_PID)
            return True
        if text.startswith(_ANSI_C_OPEN, index):
            ansi_c = ansi_c_string(text, index + len(_ANSI_C_OPEN))
            if ansi_c is None:
                self._stop(index)
                return False
            self._add_quoted_continuations(index + len(_ANSI_C_OPEN), ansi_c[1], escapes=True)
            self._index = ansi_c[1]
            return True
        if char == "'":
            closing = text.find("'", index + 1)
            if closing < 0:
                self._stop(index)
                return False
            self._add_quoted_continuations(index + 1, closing, escapes=False)
            self._index = closing + 1
            return True
        if char == '"':
            self._stack.append(_Frame(_DOUBLE, index))
            self._index += 1
            return True
        if char == "#" and context in _COMMENT_FRAMES and self._starts_word(frame, index):
            self._comment(index)
            return True
        if char == "`":
            return self._backtick(frame)
        if char == _CASE[0] and context in _COMMAND_SUBSTITUTION_FRAMES and self._reads_case(frame):
            # A pattern's `)` closes nothing until `esac`, and the scanner
            # does not model it (round 11, BLOCKER C).
            self._stop(index)
        if self._open_expansion(index):
            return True
        if context == _PARAMETER:
            if char == "}":
                self._stack.pop()
            self._index += 1
            return True
        if context == _BRACKET:
            self._count(frame, char, "[", "]")
            self._index += 1
            return True
        if context == _ARITHMETIC:
            return self._arithmetic(frame, char)
        if char == "(":
            self._open_paren(frame)
            return True
        if char == ")" and context in _PAREN_FRAMES:
            self._count(frame, char, "(", ")")
            self._index += 1
            return True
        if char == "<" and context in _OPERATOR_FRAMES:
            return self._redirection(frame)
        self._index += 1
        return True

    def _open_expansion(self, index: int) -> bool:
        """Push the ``$((``, ``$(``, ``${`` or ``$[`` opening at ``index``."""
        text = self._text
        if text.startswith(_ARITHMETIC_OPEN, index):
            self._stack.append(_Frame(_ARITHMETIC, index, 2))
            self._index += len(_ARITHMETIC_OPEN)
        elif text.startswith(_SUBSTITUTION_OPEN, index):
            self._stack.append(_Frame(_SUBSTITUTION, index, 1))
            self._index += len(_SUBSTITUTION_OPEN)
        elif text.startswith(_PARAMETER_OPEN, index):
            self._stack.append(_Frame(_PARAMETER, index))
            self._index += len(_PARAMETER_OPEN)
        elif text.startswith(_BRACKET_OPEN, index):
            self._stack.append(_Frame(_BRACKET, index, 1))
            self._index += len(_BRACKET_OPEN)
        else:
            return False
        return True

    def _count(self, frame: _Frame, char: str, opener: str, closer: str) -> None:
        """Track nesting in ``frame``; pop it at its close."""
        if char == opener:
            frame.depth += 1
        elif char == closer:
            frame.depth -= 1
            if frame.depth == 0:
                self._word_closers.add(self._index)
                self._stack.pop()

    def _arithmetic(self, frame: _Frame, char: str) -> bool:
        """``(`` and ``)`` in ``$(( ))`` or ``(( ))``; quotes stay live.

        A ``)`` that leaves one paren open with no second ``)`` after it means
        bash re-parses the text as subshells, and ran what we read as data.
        """
        text, index = self._text, self._index
        if char == "(":
            frame.depth += 1
        elif char == ")":
            frame.depth -= 1
            if frame.depth == 1:
                if text.startswith(")", index + 1):
                    if text.startswith(_ARITHMETIC_OPEN, frame.start):
                        self._word_closers.add(index + 1)
                    self._stack.pop()
                    self._index += 2
                    return True
                self._stop(frame.start)
                frame.context = _SUBSTITUTION
        self._index += 1
        return True

    def _open_paren(self, frame: _Frame) -> None:
        text, index = self._text, self._index
        before = self._char_before(index)
        if before != "" and before in _PROCESS_SUBSTITUTION_OPENERS:
            # `<(` and `>(` are read like `$(`: a body in one closes at `E)`.
            self._stack.append(_Frame(_SUBSTITUTION, self._index_before(index), 1))
            self._index += 1
            return
        if (
            text.startswith(_BARE_ARITHMETIC_OPEN, index)
            and frame.context in _OPERATOR_FRAMES
            and (before == "" or before in _COMMAND_START_PRECEDERS)
        ):
            self._stack.append(_Frame(_ARITHMETIC, index, 2))
            self._index += len(_BARE_ARITHMETIC_OPEN)
            return
        if before != "" and before not in _METACHARACTERS:
            kind = _ARRAY if _ASSIGNMENT_WORD.match(self._word_before(index)) else _PATTERN
            self._stack.append(_Frame(kind, index, 1))
        elif frame.context in _PAREN_FRAMES:
            frame.depth += 1
        self._index += 1

    def _word_before(self, index: int) -> str:
        start = index
        while start > 0 and self._text[start - 1] not in _METACHARACTERS:
            start -= 1
        return self._text[start:index]

    def _starts_word(self, frame: _Frame, index: int) -> bool:
        """Is ``index`` at a word start, past any continuation bash removed?"""
        before = self._index_before(index)
        if before < 0 or self._text[before] in COMMENT_PRECEDERS:
            return before not in self._word_closers and not self._is_escaped(before)
        return frame.context == _BACKTICK and before == frame.start

    def _is_escaped(self, index: int) -> bool:
        """Does a backslash make the sign at ``index`` a part of its word? One before a
        newline does not: it joins the lines, or it ends a comment."""
        if index < 0 or self._text[index] == _NEWLINE:
            return False
        start = index
        while start > 0 and self._text[start - 1] == _BACKSLASH:
            start -= 1
        return (index - start) % 2 == 1

    def _reads_case(self, frame: _Frame) -> bool:
        """Is the word at the cursor the reserved word ``case``, continuations
        joined, at a position where bash reads a command word?"""
        text, index = self._text, self._index
        before = self._index_before(index)
        if not (
            before < 0
            or text[before] in _METACHARACTERS
            or (frame.context == _BACKTICK and before == frame.start)
        ):
            return False
        word: list[str] = []
        while index < len(text) and len(word) <= len(_CASE):
            if text.startswith(_CONTINUATION, index):
                index += len(_CONTINUATION)
                continue
            if text[index] in _METACHARACTERS:
                break
            word.append(text[index])
            index += 1
        return "".join(word) == _CASE and self._at_command_word(frame, self._index)

    def _at_command_word(self, frame: _Frame, index: int) -> bool:
        """Does bash read the word at ``index`` as a command word (round 12,
        review 11 MAJOR 2)? It does at the frame's opening, after a command
        operator or ``f()``, and after a reserved word a command follows,
        ``time -p``, ``function f``, ``coproc NAME`` or assignments, each of
        them at a command word in turn. Where bash reads no keyword the
        extra stop only costs a rephrase."""
        cursor = index
        while True:
            word, start = self._previous_word(frame, cursor)
            if start is None:
                return True
            if not word:
                return self._operator_starts_a_command(frame, start)
            if word == _TIME_POSIX:
                word, start = self._previous_word(frame, start)
                if word != _TIME or start is None:
                    return False
            elif not (word in _BEFORE_A_COMMAND_WORD or _ASSIGNMENT_PREFIX.match(word)):
                word, start = self._previous_word(frame, start)
                if word not in _NAMING_KEYWORDS or start is None:
                    return False
            cursor = start

    def _operator_starts_a_command(self, frame: _Frame, offset: int) -> bool:
        """Is the metacharacter at ``offset`` one a command word follows: a
        list or pipe operator, an opening paren, or the ``)`` of ``f()``?"""
        char = self._text[offset]
        if char in _COMMAND_WORD_PRECEDERS:
            return True
        if char != _SUBSTITUTION_CLOSE:
            return False
        before = self._index_before(offset)
        while before >= 0 and self._text[before] in _BLANKS:
            before = self._index_before(before)
        return before >= 0 and self._text[before] == "("

    def _previous_word(self, frame: _Frame, index: int) -> tuple[str, int | None]:
        """The word ending before ``index``, past blanks and continuations,
        with its start. An operator gives ``""`` and its offset, and the
        text's or the backtick frame's opening gives ``""`` and None."""
        text = self._text
        cursor = self._index_before(index)
        while cursor >= 0 and text[cursor] in _BLANKS:
            cursor = self._index_before(cursor)
        if cursor < 0 or (frame.context == _BACKTICK and cursor == frame.start):
            return "", None
        if text[cursor] in _METACHARACTERS:
            return "", cursor
        chars: list[str] = []
        start = cursor
        while cursor >= 0 and text[cursor] not in _METACHARACTERS:
            if frame.context == _BACKTICK and cursor == frame.start:
                break
            chars.append(text[cursor])
            start = cursor
            cursor = self._index_before(cursor)
        return "".join(reversed(chars)), start

    def _comment(self, index: int) -> None:
        """Skip a comment: to the newline, or to the backtick closing a
        substitution it sits in. A backslash-newline in it is kept."""
        end = self._text.find(_NEWLINE, index)
        end = len(self._text) if end < 0 else end
        if self._backticks:
            end = min(end, self._backticks[-1].end)
        self._comments.append((index, end))
        self._index = end

    def _backtick(self, frame: _Frame) -> bool:
        if frame.context == _BACKTICK and self._index == frame.end:
            # Bash reads the substitution's text on its own: an operator
            # opened in it has an empty body there and none outside it
            # (bash 5.2 runs the lines after `x=`cat <<X`` as commands).
            self._pending = [op for op in self._pending if op.start < frame.start]
            self._stack.pop()
            self._backticks.pop()
            self._index += 1
            return True
        end = _verbatim_span_end(self._text, self._index)
        if end < 0:
            self._stop(self._index)
            return False
        opened = _Frame(_BACKTICK, self._index, end=end - 1)
        self._stack.append(opened)
        self._backticks.append(opened)
        self._index += 1
        return True

    # -- continuations -----------------------------------------------------

    def _backslash(self) -> bool:
        index = self._index
        if self._text.startswith(_CONTINUATION, index):
            if not self._glues_a_token(index) or self._can_join_glue():
                # In join mode a glue left here follows a character read as
                # part of a longer construct (`$$`, a closing quote), which a
                # rescan of the joined text reads the same way.
                self._continuations.add(index)
            else:
                self._stop(index)
                # Kept in the normalised text, so its rescan stops here too.
                self.kept.add(index)
        self._index += 2
        return True

    def _glues_a_token(self, index: int) -> bool:
        """Would removing the backslash-newline at ``index`` make a
        two-character token the raw text does not have?"""
        before = self._char_before(index)
        after = self._char_after_continuations(index + len(_CONTINUATION))
        return _is_glue(before, after, in_double=False)

    def _join_glue_after(self, index: int, *, in_double: bool) -> None:
        """Join mode: remove the backslash-newlines after ``index`` if they
        glue its character to the next into one token, as bash removes them
        before it reads the token. Backtick ends ahead move back with them."""
        text = self._text
        after = index + 1
        if not text.startswith(_CONTINUATION, after) or not self._can_join_glue():
            return
        end = after
        while text.startswith(_CONTINUATION, end):
            end += len(_CONTINUATION)
        if not _is_glue(text[index], text[end : end + 1], in_double=in_double):
            return
        self._glue_joins += 1
        self._text = text[:after] + text[end:]
        for frame in self._backticks:
            if frame.end > index:
                frame.end -= end - after

    def _can_join_glue(self) -> bool:
        """Join mode, with joins to spare. Each join copies the text, so a
        bound keeps the scan linear; past it a glue stops the scan and is
        kept, as in a plain scan."""
        return self._join_glue and self._glue_joins < _MAX_GLUE_JOINS

    def _char_before(self, index: int) -> str:
        """The character bash sees before ``index``, past removed continuations."""
        cursor = self._index_before(index)
        return self._text[cursor] if cursor >= 0 else ""

    def _index_before(self, index: int) -> int:
        """Offset of :meth:`_char_before`, or -1 at the start of the text."""
        cursor = index - 1
        while cursor >= 1 and (cursor - 1) in self._continuations:
            cursor -= len(_CONTINUATION)
        return cursor

    def _char_after_continuations(self, index: int) -> str:
        while self._text.startswith(_CONTINUATION, index):
            index += len(_CONTINUATION)
        return self._text[index] if index < len(self._text) else ""

    def _add_quoted_continuations(self, start: int, end: int, *, escapes: bool) -> None:
        """Record the backslash-newlines in a quoted span, which bash keeps.

        Removing them moves no boundary and lets a pattern read ``'git
        pu\\⏎sh'`` handed to ``bash -c`` as the command it becomes. In an
        ANSI-C string ``\\\\`` is one escape, so pairs are walked. With
        ``keep_quoted`` none is recorded.
        """
        if self._keep_quoted:
            return
        text = self._text
        found = text.find(_CONTINUATION, start, end)
        while found >= 0:
            # Jumped to with `find`, so a long span costs no Python step per character.
            # With escapes, a backslash after an odd run of them is the second of a pair.
            before = found
            while escapes and before > start and text[before - 1] == _BACKSLASH:
                before -= 1
            if (found - before) % 2 == 0:
                self._continuations.add(found)
            found = text.find(_CONTINUATION, found + 2, end)

    # -- heredocs ----------------------------------------------------------

    def _newline(self, frame: _Frame) -> bool:
        """A command ends here at top level; any pending bodies start after it."""
        if self._pending and (
            frame.context in _WORD_FRAMES or any(op.start < frame.start for op in self._pending)
        ):
            # Bash starts a pending body only once the word this newline sits
            # in is complete, which it may not be (bash 5.2 read
            # `cat <<X ${y:-a⏎b}` with the body after `b}`). An operator
            # opened outside the substitution this newline sits in gets its
            # body after the substitution, not inside it (round 11, S-b).
            self._stop(self._index)
        if len(self._stack) == 1:
            self._breaks.append(self._index)
        self._index += 1
        pending, self._pending = self._pending, []
        limit = self._backticks[-1].end if self._backticks else len(self._text)
        for position, operator in enumerate(pending):
            if position > 0 and self._text.startswith(_NEWLINE, self._index):
                # The next body starts on the line after the previous closer.
                self._index += 1
            heredoc = self._read_body(
                operator, inside_substitution=frame.context == _SUBSTITUTION, limit=limit
            )
            if heredoc is None:
                return True
            self._heredocs.append(heredoc)
            if not heredoc.terminated:
                # The rest of the text is this body; later operators get none.
                self._pending = pending[position + 1 :]
                self._index = len(self._text)
                return False
        return True

    def _read_body(
        self, operator: HeredocOperator, *, inside_substitution: bool, limit: int
    ) -> Heredoc | None:
        """Read one body from the cursor; None when the scan had to stop."""
        text = self._text
        body_start = cursor = self._index
        self._body_quoting = _ScriptQuoting()
        lines = 0
        while cursor < limit:
            lines += 1
            if lines % CHECK_STRIDE == 0:
                # One body is read inside a single scan step: the deadline is checked here.
                check_evaluation_deadline()
            logical, line_end, joined = self._body_line(
                operator, cursor, limit, inside_substitution
            )
            candidate = logical.lstrip(_TAB) if operator.strip_tabs else logical
            if candidate == operator.delimiter:
                self._index = line_end
                return Heredoc(operator, body_start, cursor, line_end, terminated=True)
            if inside_substitution and candidate.startswith(
                operator.delimiter + _SUBSTITUTION_CLOSE
            ):
                if joined:
                    self._stop(operator.start)
                    self._index = line_end
                    return None
                closer_end = cursor + (len(logical) - len(candidate)) + len(operator.delimiter)
                self._index = closer_end
                return Heredoc(operator, body_start, cursor, closer_end, terminated=True)
            cursor = line_end + 1
        if limit < len(text):
            # A body still open where its backtick substitution ends.
            self._stop(operator.start)
            self._index = limit
            return None
        end = len(text)
        return Heredoc(operator, body_start, end, end, terminated=False)

    def _body_line(
        self, operator: HeredocOperator, cursor: int, limit: int, inside_substitution: bool
    ) -> tuple[str, int, bool]:
        """``(line bash compares, offset of its end, whether it joined lines)``.

        An unquoted body joins a line ending in an odd run of backslashes to
        the next, as bash does. A quoted body joins nothing, but each of its
        backslash-newlines is recorded for normalising unless removing it
        would change the closer. A line is cut at ``limit``.
        """
        text = self._text
        line_end = _line_end(text, cursor, limit)
        line = text[cursor:line_end]
        if operator.quoted:
            self._quoted_body_continuation(operator, cursor, line_end, limit, inside_substitution)
            return line, line_end, False
        parts = [line]
        joined = False
        while _odd_trailing_backslashes(parts[-1]) and line_end < limit:
            self._continuations.add(line_end - 1)
            parts[-1] = parts[-1][:-1]
            next_start = line_end + 1
            next_end = _line_end(text, next_start, limit)
            parts.append(text[next_start:next_end])
            line_end = next_end
            joined = True
        return "".join(parts), line_end, joined

    def _quoted_body_continuation(
        self,
        operator: HeredocOperator,
        cursor: int,
        line_end: int,
        limit: int,
        inside_substitution: bool,
    ) -> None:
        """Record the backslash-newline ending this quoted-body line, unless
        removing it would change which line closes the body."""
        text = self._text
        if self._keep_quoted:
            # The body is a script a shell may run: it joins a backslash-newline as
            # bash does (outside the body's own single quotes and comments) and keeps
            # any other, which the shell then reads as a newline.
            continued = _ends_in_script_continuation(text[cursor:line_end], self._body_quoting)
            if not continued or line_end >= limit:
                if text.startswith(_CONTINUATION, line_end - 1) and line_end < limit:
                    self.kept.add(line_end - 1)
                return
        elif not text.startswith(_CONTINUATION, line_end - 1) or line_end >= limit:
            return
        next_end = _line_end(text, line_end + 1, limit)
        next_line = text[line_end + 1 : next_end]
        # Only a bounded prefix of the normalised line decides whether it closes.
        cap = len(operator.delimiter) + len(_SUBSTITUTION_CLOSE) + 1
        through_this = _closing_view(
            self._joined_prefix(cursor, operator.strip_tabs, cap),
            text[cursor : line_end - 1],
            operator.strip_tabs,
            cap,
        )
        joined = _closing_view(through_this, next_line, operator.strip_tabs, cap)

        def closes(line: str) -> bool:
            candidate = line.lstrip(_TAB) if operator.strip_tabs else line
            if candidate == operator.delimiter:
                return True
            return inside_substitution and candidate.startswith(
                operator.delimiter + _SUBSTITUTION_CLOSE
            )

        if closes(next_line) or closes(joined):
            self.kept.add(line_end - 1)
        else:
            self._continuations.add(line_end - 1)
            self._joined_through = (line_end - 1, through_this)

    def _joined_prefix(self, cursor: int, strip_tabs: bool, cap: int) -> str:
        """The closing view of the normalised line before ``cursor``'s line joins it.

        The previous quoted-body line's view is carried forward, so a run of
        continuation lines is read once (linear). Only a line whose joined
        predecessor was recorded elsewhere is walked back over, once.
        """
        if not (cursor >= 2 and (cursor - 2) in self._continuations):
            return ""
        carried = self._joined_through
        if carried is not None and carried[0] == cursor - 2:
            return carried[1]
        text = self._text
        start = cursor
        steps = 0
        while start >= 2 and (start - 2) in self._continuations:
            start = text.rfind(_NEWLINE, 0, start - 1) + 1
            steps += 1
            if steps % CHECK_STRIDE == 0:
                check_evaluation_deadline()
        return _closing_view("", text[start:cursor].replace(_CONTINUATION, ""), strip_tabs, cap)

    def _redirection(self, frame: _Frame) -> bool:
        text, start = self._text, self._index
        cursor = start
        run = 0
        while cursor < len(text):
            if text[cursor] == "<":
                run += 1
                cursor += 1
            elif text.startswith(_CONTINUATION, cursor):
                self._continuations.add(cursor)
                cursor += len(_CONTINUATION)
            else:
                break
        self._index = cursor
        if run != len(_HEREDOC) or self._stopped_at is not None:
            return True
        strip_tabs = text.startswith(_STRIP_TABS, cursor)
        if strip_tabs:
            cursor += len(_STRIP_TABS)
        while cursor < len(text):
            if text[cursor] in _BLANKS:
                cursor += 1
            elif text.startswith(_CONTINUATION, cursor):
                self._continuations.add(cursor)
                cursor += len(_CONTINUATION)
            else:
                break
        # Inside backticks the closing backtick ends the word: bash has already
        # cut the substitution's text out before it reads the heredoc.
        terminators = _METACHARACTERS + ("`" if frame.context == _BACKTICK else "")
        word = self._read_word(cursor, terminators)
        if word is None:
            # The word runs into an unterminated quote, or holds something
            # whose extent the scanner does not model: nothing later can be
            # placed. The scan resumes after the `<<`.
            self._stop(start)
            return True
        delimiter, quoted, word_end = word
        if word_end == cursor:
            return True
        operator = HeredocOperator(start, word_end, delimiter, quoted, strip_tabs)
        self._pending.append(operator)
        self.operators.append(operator)
        self._index = word_end
        return True

    def _read_word(self, start: int, terminators: str) -> tuple[str, bool, int] | None:
        """``(delimiter, quoted, end)`` for the word at ``start``; None if
        left open or holding a ``${ }`` or ``$[ ]``."""
        text = self._text
        parts: list[str] = []
        quoted = False
        index = start
        while index < len(text) and text[index] not in terminators:
            char = text[index]
            if text.startswith(_CONTINUATION, index):
                self._continuations.add(index)
                index += len(_CONTINUATION)
            elif char == _BACKSLASH:
                if index + 1 >= len(text):
                    return None
                parts.append(text[index + 1])
                quoted = True
                index += 2
            elif text.startswith(_PID, index):
                parts.append(_PID)
                index += len(_PID)
            elif text.startswith(_PARAMETER_OPEN, index) or text.startswith(_BRACKET_OPEN, index):
                return None
            elif text.startswith(_ANSI_C_OPEN, index):
                ansi_c = ansi_c_string(text, index + len(_ANSI_C_OPEN))
                if ansi_c is None:
                    return None
                parts.append(ansi_c[0])
                quoted = True
                index = ansi_c[1]
            elif text.startswith(_LOCALE_OPEN, index) or char == '"':
                opener = len(_LOCALE_OPEN) if char == "$" else 1
                closing, inner, continuations = _double_quoted_span(text, index + opener)
                if closing < 0:
                    return None
                self._continuations.update(continuations)
                parts.append(inner)
                quoted = True
                index = closing + 1
            elif text.startswith(_SUBSTITUTION_OPEN, index) or char == "`":
                span_end = _verbatim_span_end(text, index)
                if (
                    span_end < 0
                    or _CONTINUATION in text[index:span_end]
                    or (char == "$" and _CASE_WORD.search(text[index:span_end]))
                ):
                    # A `case` pattern's `)` ended the span early.
                    return None
                parts.append(text[index:span_end])
                index = span_end
            elif char == "'":
                closing = text.find("'", index + 1)
                if closing < 0:
                    return None
                parts.append(text[index + 1 : closing])
                quoted = True
                index = closing + 1
            else:
                parts.append(char)
                index += 1
        return "".join(parts), quoted, index


def _is_glue(before: str, after: str, *, in_double: bool) -> bool:
    """Do ``before`` and ``after`` make one token once the backslash-newline
    between them is removed?"""
    if not before or not after:
        return False
    if before == "$":
        return after in (_GLUE_AFTER_DOLLAR_IN_DOUBLE if in_double else _GLUE_AFTER_DOLLAR)
    if in_double:
        return False
    if before in _GLUE_DOUBLED:
        return after == before
    return before not in _METACHARACTERS and after in _GLUE_AFTER_WORD


def _line_end(text: str, start: int, limit: int) -> int:
    """End of the line at ``start``; ``limit`` if it gets there first."""
    end = text.find(_NEWLINE, start, limit)
    return limit if end < 0 else end


def _closing_view(prefix: str, piece: str, strip_tabs: bool, cap: int) -> str:
    """The first ``cap`` characters a closer test sees of ``prefix`` joined to ``piece``.

    ``prefix`` is already such a view. A ``<<-`` body strips the joined line's
    leading tabs, which may run on into ``piece`` while ``prefix`` is empty.
    Comparing the view to a delimiter shorter than ``cap`` decides the same as
    comparing the whole line: a view ``cap`` long is longer than the delimiter.
    """
    if strip_tabs and not prefix:
        piece = piece.lstrip(_TAB)
    return (prefix + piece[:cap])[:cap]


def _odd_trailing_backslashes(line: str) -> bool:
    return (len(line) - len(line.rstrip(_BACKSLASH))) % 2 == 1


@dataclass
class _ScriptQuoting:
    """Where a shell reading a script line by line stands: its open quote, if any
    (``'``, ``$'`` or ``"``), and the character before the cursor."""

    quote: str = ""
    previous: str = _NEWLINE


_SINGLE: Final[str] = "'"
_ANSI_C: Final[str] = "$'"
_DOUBLE_QUOTE: Final[str] = '"'
_COMMENT: Final[str] = "#"


def _ends_in_script_continuation(line: str, state: _ScriptQuoting) -> bool:
    """Does a shell running ``line`` (one line of a script) join it to the next?

    Bash removes a backslash-newline outside single quotes, ANSI-C quotes and
    comments, and keeps any other. ``state`` carries the quoting from line to
    line and is advanced past ``line``. One linear pass.
    """
    index, length = 0, len(line)
    while index < length:
        char = line[index]
        quote = state.quote
        if char == _BACKSLASH and quote != _SINGLE:
            if index + 1 == length:
                # An unescaped backslash ending the line: joined, except in ANSI-C text.
                return quote != _ANSI_C
            index += 2
            state.previous = line[index - 1]
            continue
        if quote in (_SINGLE, _ANSI_C):
            if char == _SINGLE:
                state.quote = ""
        elif quote == _DOUBLE_QUOTE:
            if char == _DOUBLE_QUOTE:
                state.quote = ""
        elif char == _COMMENT and state.previous in COMMENT_PRECEDERS:
            state.previous = _NEWLINE
            return False
        elif line.startswith(_ANSI_C, index):
            state.quote = _ANSI_C
            index += 1
        elif char in (_SINGLE, _DOUBLE_QUOTE):
            state.quote = char
        state.previous = line[index]
        index += 1
    state.previous = _NEWLINE
    return False


def _verbatim_span_end(text: str, start: int) -> int:
    """Index past the ``$( )``, ``$(( ))`` or backtick span at ``start``, or -1.

    Quotes inside a ``$( )`` span are skipped whole, so a ``)`` or a blank in
    them does not end it. A backtick span ends at the first unescaped
    backtick, as bash ends it, quotes or not.
    """
    if text[start] == "`":
        index = start + 1
        while index < len(text):
            if text[index] == _BACKSLASH:
                index += 2
            elif text[index] == "`":
                return index + 1
            else:
                index += 1
        return -1
    depth = 0
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == _BACKSLASH or text.startswith(_PID, index):
            index += 2
        elif text.startswith(_ANSI_C_OPEN, index):
            ansi_c = ansi_c_string(text, index + len(_ANSI_C_OPEN))
            if ansi_c is None:
                return -1
            index = ansi_c[1]
        elif char == "'":
            closing = text.find("'", index + 1)
            if closing < 0:
                return -1
            index = closing + 1
        elif char == '"':
            closing, _inner, _continuations = _double_quoted_span(text, index + 1)
            if closing < 0:
                return -1
            index = closing + 1
        else:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            index += 1
            if depth == 0:
                return index
    return -1


def _double_quoted_span(text: str, start: int) -> tuple[int, str, list[int]]:
    """Index of the closing ``"`` (or -1), the text inside with escapes
    removed, and the backslash-newlines bash removed from it."""
    parts: list[str] = []
    continuations: list[int] = []
    index = start
    while index < len(text):
        char = text[index]
        if char == '"':
            return index, "".join(parts), continuations
        if (
            char == _BACKSLASH
            and index + 1 < len(text)
            and text[index + 1] in _DOUBLE_QUOTE_ESCAPABLE
        ):
            if text[index + 1] == _NEWLINE:
                continuations.append(index)
            else:
                parts.append(text[index + 1])
            index += 2
            continue
        parts.append(char)
        index += 1
    return -1, "", []
