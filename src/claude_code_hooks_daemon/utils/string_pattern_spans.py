"""Where a shell text holds a pattern bash matches against a string (GitHub #842).

Bash never expands two things as pathnames: the patterns of a ``case`` item, and any word
between ``[[`` and ``]]``. A ``*`` there names no file, though it is spelled like a glob that
does. :func:`string_pattern_spans` says where those places are, so a caller judging globs can
leave them out.

Bash expands no pathname in arithmetic either (GitHub #1132), and the same reader meets it
on its way: :func:`arithmetic_spans` says where. ``((cat *) )`` is a subshell, and a shell
without ``((`` runs its content, so only what is arithmetic to the shell counts.

The answer relaxes a guard, so the reader is closed by construction. ``case`` and ``[[``
count only as unquoted words where bash reads a reserved word: the same text as an argument
(``echo case x in *``) or in an array is expanded. A construct counts only once its end is
read. At anything the reader does not model it stops, and only the constructs already closed
are reported: a missing span keeps a glob judged, a wrong one would clear it. Command
substitutions inside a pattern are commands of their own and are never part of a span, and
neither is text bash uses again: an assigning default (``${x:=*}``), what ``=~`` matches
(``BASH_REMATCH``), or a quoted ``$(`` an arithmetic operand would run.

A shell without ``[[`` runs what follows ``||`` or a newline in it as a command, so each term
of a test must begin as a test does, not with a plain word. Where such a shell may read the
text, a test with a term that begins with a quote or an expansion has no span either: the
shell is named in the text, an interpreter line gives the text to it, or the caller says so
with :func:`marked_for_an_unknown_shell`.

Known limit: a file named ``.bash``, or whose interpreter line names bash, is read as bash.
Nothing in its text shows that somebody starts it with ``sh file``.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, scan_heredocs

_ARITHMETIC_OPEN: Final = "(("
_CASE: Final = "case"
_ESAC: Final = "esac"
_IN: Final = "in"
_TEST_OPEN: Final = "[["
_TEST_CLOSE: Final = "]]"
_FUNCTION: Final = "function"
_MATCHES: Final = "=~"
_JOINED_LINE: Final = "\\\n"
_LOOP_WORDS: Final = frozenset({"for", "select"})
#: Reserved words bash reads another reserved word after.
_RESERVED_BEFORE_COMMAND: Final = frozenset(
    {"if", "while", "until", "then", "do", "else", "elif", "!", "{", "time"}
)
#: With one of these anywhere nothing is certain: an alias may rename ``case``, and
#: ``BASH_COMMAND`` holds the text of a test for a trap to use.
_UNCERTAIN: Final = re.compile(r"alias|BASH_COMMAND")
_QUOTING: Final = str.maketrans("", "", "'\"\\")
#: A sign that a shell other than bash may read the text: it is named, or an interpreter
#: line gives the text to something else.
_ANOTHER_SHELL: Final = re.compile(
    r"^#!(?!.*\bbash\b)|(?<![\w.-])(?:da|a|pda|m?k|ya|po|z)?sh(?![\w.-])|\bbusybox\b", re.MULTILINE
)
_INTERPRETER_LINE: Final = "#!"
#: What makes the text of a here-document on the same line a part of something else.
_JOINS_WORDS: Final = re.compile(r"[$<>]\(|`|\beval\b")
#: A backslash that bash takes out of a here-document it expands.
_HEREDOC_ESCAPE: Final = re.compile(r"\\[$`\\]")
_UNKNOWN_SHELL_LINE: Final = "#!/bin/sh\n"

_BLANKS: Final = " \t"
_BLANK_OR_NOTHING: Final = frozenset({"", " ", "\t", "\n"})
_WORD_ENDS: Final = frozenset(" \t\n;&|<>()")
_EXTGLOB_OPERATORS: Final = "?*+@!"
#: A run of characters with no meaning to the reader, inside a word.
_PLAIN: Final = re.compile(r"[^ \t\n;&|<>()'\"\\$`]+")
_IN_DOUBLE_QUOTES: Final = re.compile(r"[^\"\\$`]+")
_IN_BRACES: Final = re.compile(r"[^}'\"\\$`]+")
#: A quoted text that reads the same whether its quotes are literal or not.
_SAME_EITHER_WAY: Final = re.compile(r"\$?'(?:[^'}\"\\$`]|\\[A-Za-z0-9])*'")
_IN_ARITHMETIC: Final = re.compile(r"[^()'\"\\$`]+")
_ARRAY_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]\s]*\])?\+?=")
_EMPTY_PARENTHESES: Final = re.compile(r"\([ \t]*\)")
_REDIRECTION: Final = re.compile(r"<<<|<<-?|[<>][&|<>]?")
_ARM_END: Final = re.compile(r";;&?|;&")
#: What a term of a test may begin with: an expansion, a quote, an operator or a grouping.
_TERM_START: Final = frozenset("$\"'-!(")
#: Of these, what names a command where a shell without ``[[`` reads the term.
_NAMES_A_COMMAND: Final = "$\"'"
#: A ``$`` before one of these is itself, and may meet a ``(`` once the quotes are gone.
_QUOTE_AFTER_DOLLAR: Final = ('"', "\\")
#: ``${ cmd; }`` and ``${| cmd; }`` run a command (bash 5.3).
_BRACE_COMMAND_START: Final = frozenset(" \t\n|")
#: Quoted text that is a command once something evaluates it.
_LITERAL_COMMAND: Final = re.compile(r"\$\(|`|\$$")
_ESCAPED_COMMAND: Final = re.compile(r"\\(?:`|\$[(\\'\"])")
#: How deeply constructs may nest before the reader stops.
_MAX_DEPTH: Final = 40

_END_OF_TEXT: Final = ""
_CLOSE_PARENTHESIS: Final = ")"


class _NotReadError(Exception):
    """The reader met text it does not model."""


class _Reader:
    """Reads a shell text once from the left, collecting the spans of closed constructs."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._only_bash = not another_shell_may_read(text)
        self.spans: list[tuple[int, int]] = []
        #: The text of closed arithmetic, without the quotes and expansions it holds.
        self.arithmetic: list[tuple[int, int]] = []
        self._heredocs: list[Heredoc] = []
        self._known_heredocs: dict[int, Heredoc] | None = None
        #: Whether the word being read holds quoted text that is a command once evaluated.
        self._holds_command_text = False
        self._depth = 0
        #: How many spans there were when the outermost open substitution began.
        self._before_substitution: int | None = None

    def _go_deeper(self) -> None:
        """Count one nesting construct opened; every one that can hold itself calls this."""
        self._depth += 1
        if self._depth > _MAX_DEPTH:
            raise _NotReadError

    # ── Commands ────────────────────────────────────────────────────────────

    def commands(self, index: int, closer: str) -> int:
        """Read commands from ``index``; the offset of ``closer``, or of an arm's end for ``esac``."""
        self._go_deeper()
        text = self.text
        pending = len(self._heredocs)
        reserved = True  # does bash read a reserved word here?
        after_word = False  # did a plain word just end (a function's name)?
        while True:
            index = self._blanks(index)
            if index >= len(text):
                if closer != _END_OF_TEXT:
                    raise _NotReadError
                break
            char = text[index]
            if char == "\n":
                index = self._newline(index)
                reserved, after_word = True, False
            elif char == "#":
                index = self._comment(index)
            elif char == ")":
                if closer != _CLOSE_PARENTHESIS or len(self._heredocs) != pending:
                    raise _NotReadError
                break
            elif char == ";" and _ARM_END.match(text, index):
                if closer != _ESAC:
                    raise _NotReadError
                break
            elif char in ";|" or (char == "&" and not text.startswith("&>", index)):
                index += 1
                reserved, after_word = True, False
            elif char == "(":
                empty = _EMPTY_PARENTHESES.match(text, index)
                if after_word and empty is not None:
                    index = empty.end()
                    reserved, after_word = True, False
                    continue
                if not reserved:
                    raise _NotReadError
                index = self._parenthesis(index)
                reserved = False
            elif char in "<>&" and not text.startswith(("<(", ">("), index):
                index = self._redirection(index)
                reserved, after_word = False, False
            else:
                end = self._word(index, None)
                word = text[index:end]
                if reserved and word == _ESAC:
                    if closer != _ESAC:
                        raise _NotReadError
                    break
                index, reserved, after_word = self._after_word(word, end, reserved)
        self._depth -= 1
        return index

    def _after_word(self, word: str, end: int, reserved: bool) -> tuple[int, bool, bool]:
        """Where reading goes on after ``word``, and what bash reads there."""
        if not reserved:
            return end, False, False
        if word == _CASE:
            return self._case(end), False, False
        if word == _TEST_OPEN:
            return self._test(end), False, False
        if word in _RESERVED_BEFORE_COMMAND:
            return end, True, False
        if word in _LOOP_WORDS:
            start = self._blanks(end)
            if self.text.startswith("((", start):
                return self._arithmetic(start, None, start)[0], True, False
        if word == _FUNCTION:
            end = self._word(self._blanks(end), None)
            empty = _EMPTY_PARENTHESES.match(self.text, self._blanks(end))
            return (empty.end() if empty is not None else end), True, False
        return end, False, True

    def _parenthesis(self, index: int) -> int:
        """Read a subshell or ``(( ))`` opening at ``index``; the offset past it."""
        if self.text.startswith("((", index):
            return self._arithmetic(index, None, index)[0]
        return self.commands(index + 1, _CLOSE_PARENTHESIS) + 1

    def _redirection(self, index: int) -> int:
        """Read a redirection and its target; a heredoc's body is skipped at the next newline."""
        text = self.text
        if text[index] == "&":
            index += 1
        operator = _REDIRECTION.match(text, index)
        if operator is None:
            raise _NotReadError
        start = self._blanks(operator.end())
        end = self._word(start, None)
        if end == start:
            raise _NotReadError
        if operator.group() in ("<<", "<<-"):
            if self._before_substitution is not None:
                # Bash 5.2 rewrites a substitution holding a heredoc before running it and
                # loses a `;`, so a later `[[` or `case` is an argument and its glob expands.
                del self.spans[self._before_substitution :]
                self.arithmetic.clear()
                raise _NotReadError
            self._heredocs.append(self._heredoc_at(operator.start()))
        return end

    def _heredoc_at(self, index: int) -> Heredoc:
        """The heredoc whose operator is at ``index``, as the shared scanner reads it."""
        if self._known_heredocs is None:
            found = scan_heredocs(self.text).heredocs
            self._known_heredocs = {heredoc.operator.start: heredoc for heredoc in found}
        heredoc = self._known_heredocs.get(index)
        if heredoc is None or not heredoc.terminated:
            raise _NotReadError
        return heredoc

    def _case(self, index: int) -> int:
        """Read a ``case`` from after its first word to past ``esac``."""
        text = self.text
        own: list[tuple[int, int]] = []
        start = self._gap(index)
        index = self._word(start, None)
        subject_end = index
        index = self._gap(index)
        if subject_end == start or not self._is_word(index, _IN):
            raise _NotReadError
        index = self._gap(index + len(_IN))
        while not self._is_word(index, _ESAC):
            if text.startswith("(", index):
                index = self._blanks(index + 1)
            while True:
                end = self._word(index, own)
                if end == index:
                    raise _NotReadError
                index = self._blanks(end)
                if not text.startswith("|", index):
                    break
                index = self._blanks(index + 1)
            if not text.startswith(")", index):
                raise _NotReadError
            index = self.commands(index + 1, _ESAC)
            ended = _ARM_END.match(text, index)
            if ended is not None:
                index = self._gap(ended.end())
        self.spans.extend(own)
        return index + len(_ESAC)

    def _test(self, index: int) -> int:
        """Read a ``[[`` from after its first word to past ``]]``."""
        text = self.text
        own: list[tuple[int, int]] = []
        before_word = 0  # how many spans there were before the last word
        term_starts = False
        runs_elsewhere = False  # may a shell without `[[` run a term of it as a command?
        outer_holds_command_text = self._holds_command_text  # this test may be in a word
        in_regex, regex_depth = False, 0  # a regex holds its own `(` and `|`
        while True:
            start = self._gap(index, comments=False)
            term_starts = term_starts or "\n" in text[index:start]
            index = start
            if index >= len(text) or text[index] == "#":
                raise _NotReadError
            if text.startswith(("&&", "||"), index):
                index += 2
                term_starts, in_regex, regex_depth = True, False, 0
                continue
            char = text[index]
            if char in "()<>" and not text.startswith(("<(", ">("), index):
                index += 1
                regex_depth += (char == "(") - (char == ")") if in_regex else 0
                continue
            if char == "|" and regex_depth > 0:
                index += 1
                continue
            if char in ";|&":
                raise _NotReadError
            spans_before = len(own)
            self._holds_command_text = False
            end = self._word(index, own)
            word = text[index:end]
            if word == _TEST_CLOSE:
                own.pop()
                if not runs_elsewhere:
                    self.spans.extend(own)
                self._holds_command_text = outer_holds_command_text
                return end
            if term_starts and char not in _TERM_START:
                raise _NotReadError
            if term_starts and char in _NAMES_A_COMMAND and not self._only_bash:
                runs_elsewhere = True
            if self._holds_command_text:
                del own[spans_before:]
            if word == _MATCHES:
                del own[before_word:]
                in_regex = True
            before_word = spans_before
            term_starts = term_starts and word == "!"
            index = end

    # ── Words ───────────────────────────────────────────────────────────────

    def _word(self, index: int, own: list[tuple[int, int]] | None) -> int:
        """The end of the word at ``index``; its text outside substitutions goes to ``own``."""
        text = self.text
        start = kept = index
        while index < len(text):
            check_evaluation_deadline()
            plain = _PLAIN.match(text, index)
            if plain is not None:
                index = plain.end()
                continue
            char = text[index]
            if char == "(":
                if index > start and _ARRAY_NAME.fullmatch(text, start, index):
                    if own is not None:
                        raise _NotReadError
                    index = self._array(index + 1)
                elif index > start and text[index - 1] in _EXTGLOB_OPERATORS:
                    if index - start == 1 and text[start] == "!" and own is None:
                        raise _NotReadError  # `!(x)`: a glob, or `!` and a subshell
                    index, kept = self._group(index + 1, own, kept)
                else:
                    break
            elif text.startswith(("<(", ">("), index):
                kept = self._keep(own, kept, index)
                index = kept = self._substitution(index + 2)
            elif char in _WORD_ENDS or self._ends_at_joined_line(index):
                break
            else:
                index, kept = self._piece(index, own, kept)
        self._keep(own, kept, index)
        if self._heredocs and "\n" in text[start:index]:
            raise _NotReadError
        return index

    def _ends_at_joined_line(self, index: int) -> bool:
        """Whether the word ends at a line continuation at ``index``: a blank follows it."""
        text = self.text
        return text.startswith(_JOINED_LINE, index) and text[index + 2 : index + 3] in (" ", "\t")

    def _substitution(self, index: int) -> int:
        """Read a ``$(...)`` or ``<(...)`` from past its opening; the offset past ``)``."""
        outermost = self._before_substitution is None
        if outermost:
            self._before_substitution = len(self.spans)
        end = self.commands(index, _CLOSE_PARENTHESIS) + 1
        if outermost:
            self._before_substitution = None
        return end

    @staticmethod
    def _keep(own: list[tuple[int, int]] | None, start: int, end: int) -> int:
        """Add ``start``-``end`` to ``own`` when it holds text; ``end``."""
        if own is not None and end > start:
            own.append((start, end))
        return end

    def _piece(self, index: int, own: list[tuple[int, int]] | None, kept: int) -> tuple[int, int]:
        """Read the quoted text or expansion at ``index``.

        Returns the offset past it, and from where text not yet given to ``own`` starts.
        """
        text = self.text
        char = text[index]
        if char == "\\":
            if text.startswith(_JOINED_LINE, index):
                raise _NotReadError  # bash joins the two halves before it reads the word
            if _ESCAPED_COMMAND.match(text, index):
                self._holds_command_text = True
            return min(index + 2, len(text)), kept
        if char == "'":
            end = self._closing("'", index + 1)
            if _LITERAL_COMMAND.search(text[index + 1 : end]):
                self._holds_command_text = True
            return end + 1, kept
        if char == '"':
            return self._double_quoted(index + 1, own, kept)
        if char == "`":
            self._keep(own, kept, index)
            end = self._backticks(index + 1)
            return end, end
        if text.startswith("$'", index):
            end = self._ansi_c(index + 2)
            if not self._only_bash and "'" in text[index + 2 : end - 1]:
                raise _NotReadError  # elsewhere the string ends at its first quote
            if "$" in text[index + 2 : end] or "\\" in text[index + 2 : end]:
                self._holds_command_text = True
            return end, kept
        if text.startswith("$((", index):
            return self._arithmetic(index + 1, own, kept)
        if text.startswith("$(", index):
            self._keep(own, kept, index)
            end = self._substitution(index + 2)
            return end, end
        if text.startswith("${", index):
            return self._braces(index + 2, own, kept)
        if text.startswith(_QUOTE_AFTER_DOLLAR, index + 1):
            self._holds_command_text = True
        return index + 1, kept

    def _double_quoted(
        self, index: int, own: list[tuple[int, int]] | None, kept: int
    ) -> tuple[int, int]:
        """Read a double-quoted string from past its opening quote."""
        text = self.text
        while index < len(text):
            plain = _IN_DOUBLE_QUOTES.match(text, index)
            if plain is not None:
                index = plain.end()
            elif text[index] == '"':
                return index + 1, kept
            elif text.startswith("$'", index):
                index += 1
            elif text.startswith(_JOINED_LINE, index) and text[index - 1] != "$":
                index += 2
            else:
                index, kept = self._piece(index, own, kept)
        raise _NotReadError

    def _braces(self, index: int, own: list[tuple[int, int]] | None, kept: int) -> tuple[int, int]:
        """Read ``${...}`` from past its opening brace.

        A single quote inside one means two things (it is literal inside double quotes), so
        only quoted text that ends the expansion at the same place either way is read.
        """
        text = self.text
        self._go_deeper()
        if text[index : index + 1] in _BRACE_COMMAND_START:
            raise _NotReadError
        while index < len(text):
            plain = _IN_BRACES.match(text, index)
            if plain is not None:
                if own is not None and "=" in plain.group():
                    raise _NotReadError  # `${x:=*}` keeps the text for a later `$x`
                index = plain.end()
            elif text[index] == "}":
                self._depth -= 1
                return index + 1, kept
            elif text[index] == "'" or text.startswith("$'", index):
                same = _SAME_EITHER_WAY.match(text, index)
                if same is None:
                    raise _NotReadError
                index = same.end()
            else:
                index, kept = self._piece(index, own, kept)
        raise _NotReadError

    def _array(self, index: int) -> int:
        """Read an array's words from past ``(``; the offset past ``)``."""
        while True:
            index = self._gap(index)
            if self.text.startswith(")", index):
                return index + 1
            end = self._word(index, None)
            if end == index:
                raise _NotReadError
            index = end

    def _group(self, index: int, own: list[tuple[int, int]] | None, kept: int) -> tuple[int, int]:
        """Read an extended glob's group from past ``(``; past ``)``, and as :meth:`_piece`."""
        text = self.text
        self._go_deeper()
        while index < len(text):
            char = text[index]
            if char == ")":
                self._depth -= 1
                return index + 1, kept
            if char == "(":
                index, kept = self._group(index + 1, own, kept)
            elif char in "'\"\\":
                index, kept = self._piece(index, own, kept)
            elif char in "$`\n":
                raise _NotReadError
            else:
                index += 1
        raise _NotReadError

    def _arithmetic(
        self, index: int, own: list[tuple[int, int]] | None, kept: int
    ) -> tuple[int, int]:
        """Read ``((...))`` from its first parenthesis; past the last one, and as :meth:`_piece`."""
        self._go_deeper()
        text = self.text
        # `$((` is arithmetic in every shell, `((` only where the shell knows it.
        counts = self._only_bash or text[index - 1 : index] == "$"
        read: list[tuple[int, int]] = []
        depth = 0
        while index < len(text):
            plain = _IN_ARITHMETIC.match(text, index)
            if plain is not None:
                read.append(plain.span())
                index = plain.end()
                continue
            char = text[index]
            if char == "(":
                depth += 1
                index += 1
            elif char == ")":
                depth -= 1
                index += 1
                if depth == 0:
                    self._depth -= 1
                    if counts:
                        self.arithmetic.extend(read)
                    return index, kept
                if depth == 1 and not text.startswith(")", index):
                    raise _NotReadError  # `((a) | b)` is a subshell holding another
            elif char in "'`":
                raise _NotReadError  # nested backticks in arithmetic split unlike other text
            else:
                index, kept = self._piece(index, own, kept)
        raise _NotReadError

    def _is_word(self, index: int, word: str) -> bool:
        """Whether the word at ``index`` is ``word``, unquoted."""
        end = index + len(word)
        text = self.text
        return text.startswith(word, index) and (end >= len(text) or text[end] in _WORD_ENDS)

    def _closing(self, quote: str, index: int) -> int:
        """The offset of the next ``quote``."""
        end = self.text.find(quote, index)
        if end < 0:
            raise _NotReadError
        return end

    def _ansi_c(self, index: int) -> int:
        """The offset past a ``$'...'`` string, from past its opening quote."""
        text = self.text
        while index < len(text):
            if text[index] == "\\":
                index += 2
            elif text[index] == "'":
                return index + 1
            else:
                index += 1
        raise _NotReadError

    def _backticks(self, index: int) -> int:
        """The offset past a backtick substitution, from past its opening backtick."""
        text = self.text
        while index < len(text):
            if text[index] == "\\":
                index += 2
            elif text[index] == "`":
                return index + 1
            else:
                index += 1
        raise _NotReadError

    # ── Between words ───────────────────────────────────────────────────────

    def _blanks(self, index: int) -> int:
        """The offset past spaces, tabs and line continuations."""
        text = self.text
        while index < len(text):
            if text[index] in _BLANKS:
                index += 1
            elif text.startswith(_JOINED_LINE, index):
                before, after = text[max(index - 1, 0) : index], text[index + 2 : index + 3]
                if before not in _BLANK_OR_NOTHING and after not in _BLANK_OR_NOTHING:
                    raise _NotReadError  # `;\\` and `;` on the next line are one `;;`
                index += 2
            else:
                break
        return index

    def _gap(self, index: int, *, comments: bool = True) -> int:
        """The offset past blanks, newlines and (with ``comments``) comments."""
        while True:
            index = self._blanks(index)
            if self.text.startswith("\n", index):
                index = self._newline(index)
            elif comments and self.text.startswith("#", index):
                index = self._comment(index)
            else:
                return index

    def _comment(self, index: int) -> int:
        """The offset of the newline ending a comment, or the end of the text."""
        end = self.text.find("\n", index)
        return len(self.text) if end < 0 else end

    def _newline(self, index: int) -> int:
        """The offset past a newline and the heredoc bodies that start there."""
        check_evaluation_deadline()
        text = self.text
        index += 1
        for heredoc in self._heredocs:
            if heredoc.body_start != index:
                raise _NotReadError
            index = heredoc.closer_end
            if index < len(text):
                index += 1  # the newline after the closing line
        self._heredocs.clear()
        return index


def marked_for_an_unknown_shell(text: str) -> str:
    """``text`` with an interpreter line for ``sh`` when nothing in it says which shell reads it.

    For a script's text, which any shell may be given; a Bash command is read by bash. Text
    with an interpreter line, or without a pattern position or arithmetic, is returned as it is.
    """
    if text.startswith(_INTERPRETER_LINE) or not any(
        opener in text for opener in (_CASE, _TEST_OPEN, _ARITHMETIC_OPEN)
    ):
        return text
    return _UNKNOWN_SHELL_LINE + text


def another_shell_may_read(text: str) -> bool:
    """Whether ``text`` names a shell other than bash, or is given to one by its first line."""
    return _ANOTHER_SHELL.search(text.translate(_QUOTING)) is not None


def quoted_program_spans(text: str, quoted: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """The offsets in ``text`` of what the shell texts in ``quoted`` compare or calculate with.

    ``quoted`` holds the ``(open, close)`` offsets of quotes whose content is one whole shell
    text (GitHub #1188): what reads it later treats it as :func:`string_pattern_spans` and
    :func:`arithmetic_spans` say. The shell that does is one ``text`` allows for.
    """
    strict = another_shell_may_read(text)
    spans: list[tuple[int, int]] = []
    for opened, closed in quoted:
        program = text[opened + 1 : closed]
        judged = marked_for_an_unknown_shell(program) if strict else program
        shift = opened + 1 + len(program) - len(judged)
        spans.extend(
            (start + shift, end + shift)
            for start, end in (*string_pattern_spans(judged), *arithmetic_spans(judged))
        )
    return spans


def heredoc_program_spans(text: str) -> list[tuple[int, int]]:
    """The offsets in ``text`` of what the programs in its here-documents compare with (#1190).

    For a here-document bash expands: a backslash there takes the meaning from ``$``, a backtick
    and itself, and is gone in the program. One whose text is joined with other words, in a
    substitution or by ``eval``, is no whole program.
    """
    if "<<" not in text or not any(o in text for o in (_CASE, _TEST_OPEN, _ARITHMETIC_OPEN)):
        return []
    strict = another_shell_may_read(text)
    spans: list[tuple[int, int]] = []
    for heredoc in scan_heredocs(text).heredocs:
        line = text[text.rfind("\n", 0, heredoc.operator.start) + 1 : heredoc.operator.start]
        if heredoc.operator.quoted or not heredoc.terminated or _JOINS_WORDS.search(line):
            continue
        body = heredoc.body(text)
        gone = {escape.start() for escape in _HEREDOC_ESCAPE.finditer(body)}
        kept = [at for at in range(len(body)) if at not in gone]
        program = "".join(body[at] for at in kept)
        judged = marked_for_an_unknown_shell(program) if strict else program
        mark = len(judged) - len(program)
        spans.extend(
            (
                heredoc.body_start + kept[start - mark],
                heredoc.body_start + kept[end - mark - 1] + 1,
            )
            for start, end in (*string_pattern_spans(judged), *arithmetic_spans(judged))
            if start < end
        )
    return spans


def string_pattern_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` offsets of the parts of ``text`` bash matches against a string.

    These are the patterns of each ``case`` item and the words inside ``[[ ]]``, without the
    command substitutions they hold. Text the reader cannot place has no span.
    """
    if _CASE not in text and _TEST_OPEN not in text:
        return []
    return sorted(_read(text).spans)


def arithmetic_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` offsets of the parts of ``text`` bash evaluates as arithmetic.

    The text of ``$(( ))``, ``(( ))`` and ``for (( ))``, without the quoted text and the
    expansions in it: a command substitution there runs. Text the reader cannot place has
    no span.
    """
    if _ARITHMETIC_OPEN not in text:
        return []
    return sorted(_read(text).arithmetic)


def _read(text: str) -> _Reader:
    """A reader that has read ``text`` as far as it can."""
    reader = _Reader(text)
    if _UNCERTAIN.search(text.translate(_QUOTING)) is None:
        with contextlib.suppress(_NotReadError):
            # What was closed before that point was read in full; the rest stays judged.
            reader.commands(0, _END_OF_TEXT)
    return reader
