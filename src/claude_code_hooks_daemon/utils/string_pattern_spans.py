"""Where a shell text holds a pattern bash matches against a string (GitHub #842).

Bash never expands two things as pathnames: the patterns of a ``case`` item, and any word
between ``[[`` and ``]]``. A ``*`` there names no file, though it is spelled like a glob that
does. :func:`string_pattern_spans` says where those places are, so a caller judging globs can
leave them out.

The answer relaxes a guard, so the reader is closed by construction. ``case`` and ``[[``
count only as unquoted words where bash reads a reserved word: the same text as an argument
(``echo case x in *``) or in an array is expanded. A construct counts only once its end is
read. At anything the reader does not model it stops, and only the constructs already closed
are reported: a missing span keeps a glob judged, a wrong one would clear it. Command
substitutions inside a pattern are commands of their own and are never part of a span.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline

_CASE: Final = "case"
_ESAC: Final = "esac"
_IN: Final = "in"
_TEST_OPEN: Final = "[["
_TEST_CLOSE: Final = "]]"
_FUNCTION: Final = "function"
_LOOP_WORDS: Final = frozenset({"for", "select"})
#: Reserved words bash reads another reserved word after.
_RESERVED_BEFORE_COMMAND: Final = frozenset(
    {"if", "while", "until", "then", "do", "else", "elif", "!", "{", "time"}
)
#: Renames a command or a reserved word: with one named anywhere, ``case`` may be anything.
_RENAMES: Final = re.compile(r"alias")
_QUOTING: Final = str.maketrans("", "", "'\"\\")

_BLANKS: Final = " \t"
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
        self.spans: list[tuple[int, int]] = []
        self._heredocs: list[tuple[str, bool]] = []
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
                return self._arithmetic(start), True, False
        if word == _FUNCTION:
            end = self._word(self._blanks(end), None)
            empty = _EMPTY_PARENTHESES.match(self.text, self._blanks(end))
            return (empty.end() if empty is not None else end), True, False
        return end, False, True

    def _parenthesis(self, index: int) -> int:
        """Read a subshell or ``(( ))`` opening at ``index``; the offset past it."""
        if self.text.startswith("((", index):
            return self._arithmetic(index)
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
                raise _NotReadError
            delimiter = text[start:end]
            if "$" in delimiter or "`" in delimiter or "\n" in delimiter:
                raise _NotReadError
            self._heredocs.append((delimiter.translate(_QUOTING), operator.group() == "<<-"))
        return end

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
        while True:
            index = self._gap(index, comments=False)
            if index >= len(text) or text[index] == "#":
                raise _NotReadError
            char = text[index]
            if char in "<>&|()" and not text.startswith(("<(", ">("), index):
                index += 1
                continue
            if char == ";":
                raise _NotReadError
            end = self._word(index, own)
            if text[index:end] == _TEST_CLOSE:
                own.pop()
                self.spans.extend(own)
                return end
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
                    index = self._array(index + 1)
                elif index > start and text[index - 1] in _EXTGLOB_OPERATORS:
                    if index - start == 1 and text[start] == "!" and own is None:
                        raise _NotReadError  # `!(x)`: a glob, or `!` and a subshell
                    index = self._group(index + 1)
                else:
                    break
            elif text.startswith(("<(", ">("), index):
                kept = self._keep(own, kept, index)
                index = kept = self._substitution(index + 2)
            elif char in _WORD_ENDS:
                break
            else:
                index, kept = self._piece(index, own, kept)
        self._keep(own, kept, index)
        if self._heredocs and "\n" in text[start:index]:
            raise _NotReadError
        return index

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
            return min(index + 2, len(text)), kept
        if char == "'":
            return self._closing("'", index + 1) + 1, kept
        if char == '"':
            return self._double_quoted(index + 1, own, kept)
        if char == "`":
            self._keep(own, kept, index)
            end = self._backticks(index + 1)
            return end, end
        if text.startswith("$'", index):
            return self._ansi_c(index + 2), kept
        if text.startswith("$((", index):
            return self._arithmetic(index + 1), kept
        if text.startswith("$(", index):
            self._keep(own, kept, index)
            end = self._substitution(index + 2)
            return end, end
        if text.startswith("${", index):
            return self._braces(index + 2, own, kept)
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
        while index < len(text):
            plain = _IN_BRACES.match(text, index)
            if plain is not None:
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

    def _group(self, index: int) -> int:
        """Read an extended glob's group from past ``(``; the offset past ``)``."""
        text = self.text
        self._go_deeper()
        while index < len(text):
            char = text[index]
            if char == ")":
                self._depth -= 1
                return index + 1
            if char == "(":
                index = self._group(index + 1)
            elif char in "'\"\\":
                index = self._piece(index, None, index)[0]
            elif char in "$`\n":
                raise _NotReadError
            else:
                index += 1
        raise _NotReadError

    def _arithmetic(self, index: int) -> int:
        """Read ``((...))`` from its first parenthesis; the offset past the last one."""
        self._go_deeper()
        text = self.text
        depth = 0
        while index < len(text):
            plain = _IN_ARITHMETIC.match(text, index)
            if plain is not None:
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
                    return index
                if depth == 1 and not text.startswith(")", index):
                    raise _NotReadError  # `((a) | b)` is a subshell holding another
            elif char == "'":
                raise _NotReadError
            else:
                index = self._piece(index, None, index)[0]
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
            elif text.startswith("\\\n", index):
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
        for delimiter, tabbed in self._heredocs:
            while True:
                if index >= len(text):
                    raise _NotReadError
                end = text.find("\n", index)
                line_end = len(text) if end < 0 else end
                line = text[index:line_end]
                index = min(line_end + 1, len(text))
                if (line.lstrip("\t") if tabbed else line) == delimiter:
                    break
        self._heredocs.clear()
        return index


def string_pattern_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` offsets of the parts of ``text`` bash matches against a string.

    These are the patterns of each ``case`` item and the words inside ``[[ ]]``, without the
    command substitutions they hold. Text the reader cannot place has no span.
    """
    if _CASE not in text and _TEST_OPEN not in text:
        return []
    if _RENAMES.search(text.translate(_QUOTING)) is not None:
        return []
    reader = _Reader(text)
    try:
        reader.commands(0, _END_OF_TEXT)
    except _NotReadError:
        # What was closed before this point was read in full; the rest stays judged.
        return sorted(reader.spans)
    return sorted(reader.spans)
