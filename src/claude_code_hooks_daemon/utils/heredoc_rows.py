"""Rows of a quoted here-document that a ``while read`` loop keeps as text (GitHub #1211).

``while read -r name piece; do run "$name" "$piece"; done <<'ROWS'`` puts each row into variables.
Bash expands nothing in the rows, and nothing in a value it uses in quotes, so a ``*`` there names
no file. :func:`row_globs_blanked` takes the words with such a character out of the rows. A name
written in full stays in the text, so a row that names a file is judged as before.

The answer relaxes a guard, so a row is text only when the reader places every use of what the
loop reads:

* the here-document has a quoted delimiter and ends the line of the ``done`` that closes the loop;
* ``$name`` stands in quotes wherever the script names it, or where bash expands no file names: an
  assignment, a ``[[ ]]`` and a ``case``;
* neither the value, nor one made from it, nor an argument of a function of the script goes to a
  command that expands it itself: ``eval``, ``bash -c``, ``xargs``, ``find``, a ``git`` command
  that takes paths;
* the value is not written to a file that the script sources or gives to a shell;
* no shell reads the rows from the loop's input.

Known limits: an unknown helper is taken to use its words as text, and a file the value is written
to is known by a redirect after the value and by the same spelling where it runs.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, HeredocScan, scan_heredocs
from claude_code_hooks_daemon.utils.simple_commands import SHELL_INTERPRETERS

_OPERATOR: Final = "<<"
_BLANK: Final = "_"
#: A word with a character that makes a file pattern.
_GLOB_WORD: Final = re.compile(
    r"(?<![^\s;|&()<>\"'=:,`$])[^\s;|&()<>\"'=:,`$*?\[]*[*?\[][^\s;|&()<>\"'=:,`$]*"
)

#: How bash treats a character: taken as it is, filled in between double quotes, as the shell's
#: own, or as the shell's own in a substitution.
_LITERAL: Final = "l"
_QUOTED: Final = "q"
_SHELL: Final = "s"
_INNER: Final = "i"
#: What a frame of :func:`_levels` was opened by.
_DOUBLE: Final = '"'
_BRACE: Final = "{"
_GROUP: Final = "("
_SUBSTITUTION: Final = "$("
_BACKTICK: Final = "`"

_INDIRECT: Final = re.compile(r"\$\{!")
_USE: Final = re.compile(r"\$\{?(?P<name>[A-Za-z_]\w*|[1-9@*])")
_POSITIONAL: Final = re.compile(r"[1-9@*]")
_SEPARATOR: Final = re.compile(r"[;|&\n]")
_LOOP_WORD: Final = re.compile(r"(?:^|(?<=[\s;&|(){}]))(?P<word>do|done)(?=[\s;&|)]|$)")
_WHILE: Final = re.compile(r"(?:^|(?<=[\s;&|(){}]))while(?=\s)")
_ENDS_IN_DONE: Final = re.compile(r"(?:^|[\s;])(?P<done>done)[ \t]*$")
_HEADER: Final = re.compile(
    r"while[ \t]+(?:IFS=(?:\$?'[^'\n]*'|\"[^\"$`\n]*\"|\\?[^\s'\"$`]*)[ \t]+)?read(?:[ \t]+-r)?"
    r"(?P<names>(?:[ \t]+[A-Za-z_]\w*)*)[ \t]*"
    r"(?:\|\|[ \t]*\[\[?[ \t]+(?:-n[ \t]+)?\"?\$\{?[A-Za-z_]\w*\}?\"?[ \t]+\]\]?[ \t]*)?[;\n]\s*"
)
_DEFAULT_NAME: Final = "REPLY"

_FUNCTION: Final = re.compile(
    r"(?:^|(?<=[\s;]))(?:function[ \t]+(?P<named>[\w-]+)[ \t]*(?:\([ \t]*\))?"
    r"|(?P<plain>[\w-]+)[ \t]*\([ \t]*\))\s*(?P<open>\{)(?=\s)"
)
_CURLY: Final = re.compile(r"(?:^|(?<=[\s;&|()]))[{}](?=[\s;&|)<>]|$)")
_WORD: Final = re.compile(r"(?<![\w./$-])[\w-]+(?![\w./=-])")
#: What an assignment, a loop over a list and ``printf -v`` put a value into.
_TARGET: Final = re.compile(
    r"(?:^|(?<=[\s({]))(?P<assigned>[A-Za-z_]\w*)(?:\[[^\]\s]*\])?\+?="
    r"|(?:^|(?<=\s))for[ \t]+(?P<listed>[A-Za-z_]\w*)[ \t]+in(?=\s)"
    r"|(?:^|(?<=\s))printf[ \t]+-v[ \t]+(?P<printed>[A-Za-z_]\w*)"
)
#: The word up to a use is an assignment of one value: bash splits and expands nothing in it.
_ASSIGNS_IT: Final = re.compile(r"(?:^|\s)[A-Za-z_]\w*\+?=[^\s(]*$")
_CASE: Final = re.compile(r"(?:^|\s)case[ \t]+[^\s;]*$")

_SHELLS: Final = "|".join(sorted(SHELL_INTERPRETERS))
_COMMAND_START: Final = r"(?:^|(?<=[\s;&|(){}/`]))"
#: A shell that reads its input as a program, or a command that builds others from its input.
_RUNS_ITS_INPUT: Final = re.compile(
    rf"{_COMMAND_START}(?:(?:{_SHELLS})(?:[ \t]+-(?!\w*c)[\w-]+)*[ \t]*(?=[;|&)<>}}`\n]|$)"
    r"|(?:xargs|parallel)(?=\s))"
)
#: A command that expands its words, joins them into a command, or takes them as other words.
_EXPANDS_ITS_WORDS: Final = re.compile(
    rf"{_COMMAND_START}(?:(?:eval|ssh|su|watch|trap|xargs|parallel|find|fd|rg|rsync|tar|zip|compgen"
    rf"|mapfile|readarray|read)(?=\s)|(?:{_SHELLS})(?:[ \t]+[^\s;|&]+)*?[ \t]+-\w*c(?=\s)|set[ \t]+--"
    r"|git[ \t](?:[^\n]*[ \t])?(?:add|archive|checkout|diff|grep|log|ls-files|restore|rm|show)(?=\s))"
    r"|(?:^|(?<=\s))--(?:include|exclude|exclude-dir)(?=[=\s])"
)

_REDIRECT: Final = re.compile(r">[>|]?[ \t]*")
#: What runs the file it is given.
_RUNS_A_FILE: Final = re.compile(
    rf"{_COMMAND_START}(?:\.|source|(?:{_SHELLS})(?:[ \t]+-[\w-]+)*)[ \t]+(?=[^\s;|&<>-])"
)
_OPERAND: Final = re.compile(r"[^\s;|&()<>]*")


@dataclass(frozen=True)
class _Segment:
    """One simple command: its place, and the offset of each variable it uses by name."""

    start: int
    end: int
    uses: dict[str, list[int]]


def _levels(text: str) -> str | None:
    """How bash treats each character of ``text``, or None where a quote is not closed."""
    level = [_SHELL] * len(text)
    frames: list[str] = []
    index = 0

    def current() -> str:
        for frame in reversed(frames):
            if frame == _DOUBLE:
                return _QUOTED
            if frame in (_SUBSTITUTION, _BACKTICK):
                return _INNER
        return _SHELL

    while index < len(text):
        char = text[index]
        here = current()
        top = frames[-1] if frames else ""
        level[index] = here
        width = 1
        if char == "\\":
            level[index : index + 2] = [_LITERAL] * len(text[index : index + 2])
            width = 2
        elif char == _DOUBLE:
            level[index] = _QUOTED
            if top == _DOUBLE:
                frames.pop()
            else:
                frames.append(_DOUBLE)
        elif char == "'" and here != _QUOTED:
            closes = _single_quote_end(text, index)
            if closes < 0:
                return None
            width = closes + 1 - index
            level[index : closes + 1] = [_LITERAL] * width
        elif text.startswith("${", index):
            frames.append(_BRACE)
            level[index + 1] = here
            width = 2
        elif char == "}" and top == _BRACE:
            frames.pop()
        elif text.startswith(("$(", "<(", ">("), index) and (char == "$" or here != _QUOTED):
            frames.append(_SUBSTITUTION)
            level[index + 1] = here
            width = 2
        elif char == "(" and here != _QUOTED:
            frames.append(_GROUP)
        elif char == ")" and top in (_GROUP, _SUBSTITUTION):
            frames.pop()
        elif char == _BACKTICK:
            if _BACKTICK in frames:
                del frames[len(frames) - 1 - frames[::-1].index(_BACKTICK) :]
            else:
                frames.append(_BACKTICK)
        index += width
    return "".join(level) if _DOUBLE not in frames else None


def _single_quote_end(text: str, opened: int) -> int:
    """The offset of the quote that closes the one at ``opened``, or -1."""
    if not text.startswith("$'", opened - 1) or opened == 0:
        return text.find("'", opened + 1)
    index = opened + 1
    while index < len(text) and text[index] != "'":
        index += 2 if text[index] == "\\" else 1
    return index if index < len(text) else -1


class _Script:
    """A script without its here-document bodies and comments, offsets kept."""

    def __init__(self, text: str, scan: HeredocScan) -> None:
        plain = list(text)
        for start, end in (
            *((heredoc.body_start, heredoc.closer_end) for heredoc in scan.heredocs),
            *scan.comments,
        ):
            plain[start:end] = [char if char == "\n" else " " for char in text[start:end]]
        self._text = "".join(plain)
        levels = _levels(self._text)
        self.placed = levels is not None and _INDIRECT.search(self._text) is None
        self._levels = levels or _SHELL * len(text)
        #: The script with a quote for each character in quotes, so that a quoted word is still
        #: a word; a substitution in quotes is kept.
        self.shell = "".join(
            char if level in (_SHELL, _INNER) or char == "\n" else _DOUBLE
            for char, level in zip(self._text, self._levels, strict=True)
        )
        self._functions = dict(self._function_spans())
        #: What an unquoted here-document fills in for a shell to run.
        self._filled = {
            use["name"]
            for heredoc in scan.heredocs
            if not heredoc.operator.quoted
            and _RUNS_ITS_INPUT.search(self._line_of(heredoc.operator.start)) is not None
            for use in _USE.finditer(text, heredoc.body_start, heredoc.closer_end)
        }
        self._files_run = {
            self._word_at(found.end()) for found in _RUNS_A_FILE.finditer(self.shell)
        }
        self._segments = list(self._split())
        self._by_name: dict[str, list[_Segment]] = defaultdict(list)
        for segment in self._segments:
            for name in segment.uses:
                self._by_name[name].append(segment)

    def _line_of(self, at: int) -> str:
        start = self.shell.rfind("\n", 0, at) + 1
        end = self.shell.find("\n", at)
        return self.shell[start : end if end >= 0 else len(self.shell)]

    def _word_at(self, at: int) -> str:
        """The word at ``at`` without its quotes."""
        word = _OPERAND.match(self.shell, at)
        return self._text[at : word.end() if word else at].replace(_DOUBLE, "")

    def _function_spans(self) -> Iterator[tuple[str, tuple[int, int]]]:
        for found in _FUNCTION.finditer(self.shell):
            depth = 0
            for curly in _CURLY.finditer(self.shell, found.start("open")):
                depth += 1 if curly.group() == "{" else -1
                if depth == 0:
                    yield (
                        found["named"] or found["plain"],
                        (found.end("open"), curly.start()),
                    )
                    break

    def _key(self, name: str, at: int) -> str:
        """``name``, or for an argument of a function one name for all that function is given."""
        if _POSITIONAL.fullmatch(name) is None:
            return name
        inside = [
            (end - start, function)
            for function, (start, end) in self._functions.items()
            if start <= at < end
        ]
        return _arguments_of(min(inside)[1] if inside else "")

    def _split(self) -> Iterator[_Segment]:
        ends = [
            found.start()
            for found in _SEPARATOR.finditer(self._text)
            if self._levels[found.start()] == _SHELL
        ]
        start = 0
        for end in (*ends, len(self._text)):
            uses: dict[str, list[int]] = defaultdict(list)
            for use in _USE.finditer(self._text, start, end):
                if self._levels[use.start()] != _LITERAL:
                    uses[self._key(use["name"], use.start())].append(use.start())
            if uses:
                yield _Segment(start, end, dict(uses))
            start = end + 1

    def loop_fed_by(self, heredoc: Heredoc) -> tuple[list[str], tuple[int, int]] | None:
        """The names the ``while read`` loop that takes ``heredoc`` reads, and its body."""
        operator = heredoc.operator
        line_start = self._text.rfind("\n", 0, operator.start) + 1
        line_end = self._text.find("\n", operator.end)
        closes = _ENDS_IN_DONE.search(self.shell[line_start : operator.start])
        if closes is None or line_end < 0 or self._text[operator.end : line_end].strip():
            return None
        done = line_start + closes.start("done")
        depth = 0
        for word in reversed(list(_LOOP_WORD.finditer(self.shell, 0, done))):
            if word["word"] == "done":
                depth += 1
            elif depth:
                depth -= 1
            else:
                opens = [found.start() for found in _WHILE.finditer(self.shell, 0, word.start())]
                header = _HEADER.fullmatch(self._text, opens[-1], word.start()) if opens else None
                if header is None:
                    return None
                return header["names"].split() or [_DEFAULT_NAME], (word.end(), done)
        return None

    def keeps_as_text(self, names: list[str], body: tuple[int, int]) -> bool:
        """Whether nothing expands a value of ``names``, and no shell reads the loop's input."""
        if self._gives_its_input_to_a_shell(body, set()):
            return False
        waiting = list(names)
        followed: set[str] = set()
        while waiting:
            check_evaluation_deadline()
            name = waiting.pop()
            if name in followed:
                continue
            followed.add(name)
            if name in self._filled:
                return False
            for segment in self._by_name.get(name, []):
                if not self._is_text_in(segment, name):
                    return False
                waiting += self._handed_on_by(segment)
        return True

    def _gives_its_input_to_a_shell(self, span: tuple[int, int], seen: set[str]) -> bool:
        if _RUNS_ITS_INPUT.search(self.shell[span[0] : span[1]]) is not None:
            return True
        for function in self._called_in(*span) - seen:
            seen.add(function)
            if self._gives_its_input_to_a_shell(self._functions[function], seen):
                return True
        return False

    def _called_in(self, start: int, end: int) -> set[str]:
        return {
            word.group()
            for word in _WORD.finditer(self.shell[start:end])
            if word.group() in self._functions
        }

    def _is_text_in(self, segment: _Segment, name: str) -> bool:
        shell = self.shell[segment.start : segment.end]
        if _EXPANDS_ITS_WORDS.search(shell) is not None or self._is_piped_to_a_shell(segment.end):
            return False
        uses = segment.uses[name]
        written = {
            self._word_at(segment.start + found.end())
            for found in _REDIRECT.finditer(shell)
            if segment.start + found.start() > uses[0]
        }
        if written & self._files_run - {""}:
            return False
        return all(self._expands_nothing(segment, at) for at in uses)

    def _is_piped_to_a_shell(self, end: int) -> bool:
        while self._text.startswith("|", end) and not self._text.startswith("||", end):
            following = end + 1
            end = next(
                (
                    found.start()
                    for found in _SEPARATOR.finditer(self._text, following)
                    if self._levels[found.start()] == _SHELL
                ),
                len(self._text),
            )
            if _RUNS_ITS_INPUT.search(self.shell[following:end]) is not None:
                return True
        return False

    def _expands_nothing(self, segment: _Segment, at: int) -> bool:
        level = self._levels[at]
        if level == _QUOTED:
            return True
        if level == _INNER:
            return False
        before, after = self.shell[segment.start : at], self.shell[at : segment.end]
        return (
            _ASSIGNS_IT.search(before) is not None
            or _CASE.search(before) is not None
            or before.rfind("[[") > before.rfind("]]")
            or ("]]" in after and "[[" not in after[: after.find("]]")])
        )

    def _handed_on_by(self, segment: _Segment) -> list[str]:
        """What a value used in ``segment`` may be in after it."""
        targets = [
            name
            for found in _TARGET.finditer(self.shell[segment.start : segment.end])
            for name in found.groups()
            if name
        ]
        called = self._called_in(segment.start, segment.end)
        return targets + [_arguments_of(function) for function in called]


def _arguments_of(function: str) -> str:
    return f"{function}()"


def _text_rows(script: str) -> list[tuple[int, int]]:
    """The body of each here-document of ``script`` whose rows a loop keeps as text."""
    if _OPERATOR not in script:
        return []
    scan = scan_heredocs(script)
    fed = [heredoc for heredoc in scan.heredocs if heredoc.operator.quoted and heredoc.terminated]
    if not fed or scan.stopped_at is not None:
        return []
    read = _Script(script, scan)
    if not read.placed:
        return []
    found: list[tuple[int, int]] = []
    for heredoc in fed:
        loop = read.loop_fed_by(heredoc)
        if loop is not None and read.keeps_as_text(*loop):
            found.append((heredoc.body_start, heredoc.closer_start))
    return found


def row_globs_blanked(script: str) -> str:
    """``script`` without the file patterns of the rows its loops keep as text, offsets kept."""
    pieces: list[str] = []
    index = 0
    for start, end in sorted(_text_rows(script)):
        rows = _GLOB_WORD.sub(lambda word: _BLANK * len(word.group()), script[start:end])
        pieces += [script[index:start], rows]
        index = end
    return "".join([*pieces, script[index:]])


def rows_put_to_use(before: str, after: str) -> str:
    """The rows with a file pattern that were text in ``before`` and are no longer in ``after``.

    ``before`` and ``after`` are a file around an edit. The rows were let pass as text, so they are
    judged again once an edit elsewhere takes that reading away.
    """
    was = _pattern_rows(before)
    if not was:
        return ""
    still = _pattern_rows(after)
    lines = set(after.splitlines())
    return "".join(f"{row}\n" for row in was if row not in still and row in lines)


def _pattern_rows(script: str) -> list[str]:
    return [
        row
        for start, end in _text_rows(script)
        for row in script[start:end].splitlines()
        if _GLOB_WORD.search(row) is not None
    ]
