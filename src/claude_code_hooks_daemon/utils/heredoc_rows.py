"""Rows of a quoted here-document that a ``while read`` loop keeps as text (GitHub #1211).

``while read -r name piece; do run "$name" "$piece"; done <<'ROWS'`` puts each row into variables.
Bash expands nothing in the rows, and nothing in a value it uses in quotes, so a ``*`` there names
no file. :func:`row_globs_blanked` takes the words with such a character out of the rows. A name
written in full stays in the text, so a row that names a file is judged as before.

The answer relaxes a guard, so a row is text only when the reader places every use of what the
loop reads:

* the here-document has a quoted delimiter and ends the line of the ``done`` that closes the loop;
* ``$name`` stands in quotes wherever the script names it, or where bash expands no file names: an
  assignment, a ``[[ ]]`` and a ``case``. The same holds for each substitution around it, and for
  the output of a function that uses it;
* neither the value, nor one made from it, nor an argument of a function of the script goes to a
  command that expands it itself: ``eval``, ``bash -c``, ``xargs``, ``find``, a ``git`` command
  that takes paths, a shell or a ``read`` behind a pipe. A name in a text such a command is given
  counts as a use;
* the value is not written to a file that the script sources or gives to a shell, unless the
  shell only checks it (``bash -n``);
* no shell reads the rows from the loop's input, and no variable is a reference to another.

Known limits: an unknown helper is taken to use its words as text, a file the value is written to
is known by a redirect after the value and by the same spelling where it runs, a copy that is
started by its own path counts as not run, and what another script does with an exported value is
not looked at.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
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
#: What a frame of :func:`_read_levels` was opened by.
_DOUBLE: Final = '"'
_BRACE: Final = "{"
_GROUP: Final = "("
_SUBSTITUTION: Final = "$("
_BACKTICK: Final = "`"
_NOWHERE: Final = -1

_USE: Final = re.compile(r"\$\{?(?P<name>[A-Za-z_]\w*|[1-9@*])")
_POSITIONAL: Final = re.compile(r"[1-9@*]")
#: A variable that names another one: ``${!name}`` and ``declare -n name=other``. The keys of an
#: array (``${!name[@]}``) and the names with a prefix (``${!name*}``) are none.
_REFERENCE: Final = re.compile(
    r"\$\{!(?!\w+(?:\[[@*]\]|[@*])\})|(?:^|(?<=\s))(?:declare|local|typeset)(?:[ \t]+-\w+)*?[ \t]+-\w*n\w*(?=\s)"
)
_SEPARATOR: Final = re.compile(r"[;|&\n]")
_PIPE: Final = "|"
_NEWLINE: Final = "\n"
_LOOP_WORD: Final = re.compile(r"(?:^|(?<=[\s;&|(){}]))(?P<word>do|done)(?=[\s;&|)]|$)")
_WHILE: Final = re.compile(r"(?:^|(?<=[\s;&|(){}]))while(?=\s)")
_ENDS_IN_DONE: Final = re.compile(r"(?:^|[\s;])(?P<done>done)[ \t]*$")
#: What closes a group of commands, whose output is then that of each of them.
_CLOSES_A_GROUP: Final = re.compile(r"\s*(?:\}|done|fi|esac)(?=[\s)]|$)")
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
#: How the word of an assignment of one value begins: bash splits and expands nothing in it.
_ASSIGNMENT: Final = re.compile(r"[A-Za-z_]\w*\+?=")
_CASE: Final = re.compile(r"(?:^|\s)case\s+$")
_CASE_LENGTH: Final = 12
_BLANKS: Final = (" ", "\t", "\n")

_SHELLS: Final = "|".join(sorted(SHELL_INTERPRETERS))
_COMMAND_START: Final = r"(?:^|(?<=[\s;&|(){}/`]))"
#: A shell that reads its input as a program, or a command that builds others from its input.
_RUNS_ITS_INPUT: Final = re.compile(
    rf"{_COMMAND_START}(?:(?:{_SHELLS})(?:[ \t]+-(?!\w*c)[\w-]+)*[ \t]*(?=[;|&)<>}}`\n]|$)"
    r"|(?:xargs|parallel)(?=\s))"
)
#: A command that puts what it is piped into variables.
_READS_ITS_INPUT: Final = re.compile(rf"{_COMMAND_START}(?:read|mapfile|readarray)(?=\s|$)")
#: A command that expands its words, joins them into a command, or takes them as other words.
_EXPANDS_ITS_WORDS: Final = re.compile(
    rf"{_COMMAND_START}(?:(?:eval|ssh|su|watch|trap|xargs|parallel|find|fd|rg|rsync|tar|zip|compgen"
    r"|mapfile|readarray|read)(?=\s)|set[ \t]+--)"
    r"|(?:^|(?<=\s))--(?:include|exclude|exclude-dir)(?=[=\s])"
)
#: The same for a command that does so with a word of its own further on.
_EXPANDS_WITH_A_LATER_WORD: Final = (
    (
        re.compile(rf"{_COMMAND_START}(?:{_SHELLS})(?=\s)"),
        re.compile(r"(?<=\s)-\w*c(?=\s)"),
    ),
    (
        re.compile(rf"{_COMMAND_START}git(?=\s)"),
        re.compile(r"(?<=\s)(?:add|archive|checkout|diff|grep|log|ls-files|restore|rm|show)(?=\s)"),
    ),
)

_REDIRECT: Final = re.compile(r">[>|]?[ \t]*")
#: What is given a file as a program. ``-o`` and ``-O`` take the word after them.
_TAKES_A_FILE: Final = re.compile(
    rf"{_COMMAND_START}(?:\.|source|(?:{_SHELLS})"
    r"(?P<flags>(?:[ \t]+[-+](?:[A-Za-z]*[oO][ \t]+\w+|[\w-]*))*))[ \t]+(?=[^\s;|&<>+-])"
)
#: Options that leave ``-n`` in force. An interactive shell ignores it, ``+n`` ends it, and
#: ``-norc`` is a name of its own.
_KEEPS_NO_RUN: Final = re.compile(r"--|-[efnuvx]+")
_NO_RUN: Final = "n"
_OPERAND: Final = re.compile(r"[^\s;|&()<>]*")

#: How many substitutions around a use are looked at.
_MOST_AROUND: Final = 20
#: How many scripts keep their answer: the guard asks about one several times.
_SCRIPTS_KEPT: Final = 16


@dataclass(frozen=True)
class _Segment:
    """One simple command with what it does to the values it uses."""

    start: int
    end: int
    #: The offset of each variable it uses by name, and of each function it calls for its output.
    uses: dict[str, list[int]]
    #: The variables a text in it names, which the shell does not fill in here.
    named: frozenset[str]
    #: It expands its words itself, or its output goes to a command that does.
    puts_to_use: bool
    #: What its values are in after it.
    targets: tuple[str, ...]
    #: Each file it writes, by the offset of the redirect.
    files: tuple[tuple[int, str], ...]


def _read_levels(text: str) -> tuple[str, list[int]] | None:
    """How bash treats each character of ``text``, and where the substitution around it opens.

    None where a quote is not closed.
    """
    level = [_SHELL] * len(text)
    around = [_NOWHERE] * len(text)
    #: What opened each frame, how bash treats the text in it, and the substitution around that.
    frames: list[tuple[str, str, int]] = []
    backticks: list[int] = []
    index = 0
    while index < len(text):
        char = text[index]
        top, here, inside = frames[-1] if frames else ("", _SHELL, _NOWHERE)
        level[index] = here
        width = 1
        if char == "\\":
            width = min(2, len(text) - index)
            level[index : index + width] = [_LITERAL] * width
        elif char == _DOUBLE:
            level[index] = _QUOTED
            if top == _DOUBLE:
                frames.pop()
            else:
                frames.append((_DOUBLE, _QUOTED, inside))
        elif char == "'" and here != _QUOTED:
            closes = _single_quote_end(text, index)
            if closes < 0:
                return None
            width = closes + 1 - index
            level[index : closes + 1] = [_LITERAL] * width
        elif text.startswith("${", index):
            frames.append((_BRACE, here, inside))
            level[index + 1] = here
            width = 2
        elif char == "}" and top == _BRACE:
            frames.pop()
        elif text.startswith(("$(", "<(", ">("), index) and (char == "$" or here != _QUOTED):
            frames.append((_SUBSTITUTION, _INNER, index))
            level[index + 1] = here
            width = 2
        elif char == "(" and here != _QUOTED:
            frames.append((_GROUP, here, inside))
        elif char == ")" and top in (_GROUP, _SUBSTITUTION):
            frames.pop()
        elif char == _BACKTICK:
            if backticks:
                del frames[backticks.pop() :]
            else:
                backticks.append(len(frames))
                frames.append((_BACKTICK, _INNER, index))
        around[index : index + width] = [inside] * width
        index += width
    if any(opened == _DOUBLE for opened, _, _ in frames):
        return None
    return "".join(level), around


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
            plain[start:end] = [char if char == _NEWLINE else " " for char in text[start:end]]
        self._text = "".join(plain)
        read = _read_levels(self._text)
        self.placed = read is not None and _REFERENCE.search(self._text) is None
        self._levels, self._around = read or (_SHELL * len(text), [_NOWHERE] * len(text))
        #: The script with a quote for each character in quotes, so that a quoted word is still
        #: a word; a substitution in quotes is kept.
        self._shell = "".join(
            char if level in (_SHELL, _INNER) or char == _NEWLINE else _DOUBLE
            for char, level in zip(self._text, self._levels, strict=True)
        )
        self._input_runs_at = [found.start() for found in _RUNS_ITS_INPUT.finditer(self._shell)]
        self._loops = self._loop_openings()
        self._whiles = [found.start() for found in _WHILE.finditer(self._shell)]
        self._functions: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self._owners_from: list[int] = [0]
        self._owners: list[str] = [""]
        self._place_functions()
        calls = [
            (found.start(), found.group())
            for found in _WORD.finditer(self._shell)
            if found.group() in self._functions
        ]
        self._calls_at = [at for at, _ in calls]
        self._calls = [function for _, function in calls]
        #: What a here-document for a shell names, filled in before or by that shell.
        self._handed_to_a_shell = {
            use["name"]
            for heredoc in scan.heredocs
            if self._line_runs_its_input(heredoc.operator.start)
            for use in _USE.finditer(text, heredoc.body_start, heredoc.closer_end)
        }
        self._files_run = {
            self._word_at(found.end())
            for found in _TAKES_A_FILE.finditer(self._shell)
            if not _only_checks(found["flags"] or "")
        } - {""}
        self._using: dict[str, list[_Segment]] = defaultdict(list)
        self._naming: dict[str, list[_Segment]] = defaultdict(list)
        for segment in self._split():
            for name in segment.uses:
                self._using[name].append(segment)
            for name in segment.named:
                self._naming[name].append(segment)
        self._stays_text: dict[str, bool] = {}

    def _loop_openings(self) -> dict[int, tuple[int, int]]:
        """The ``do`` of each ``done``, both by the offset of the word."""
        openings: dict[int, tuple[int, int]] = {}
        opened: list[tuple[int, int]] = []
        for word in _LOOP_WORD.finditer(self._shell):
            if word["word"] == "do":
                opened.append(word.span("word"))
            elif opened:
                openings[word.start("word")] = opened.pop()
        return openings

    def _place_functions(self) -> None:
        closes: dict[int, int] = {}
        opened: list[int] = []
        for curly in _CURLY.finditer(self._shell):
            if curly.group() == _BRACE:
                opened.append(curly.start())
            elif opened:
                closes[opened.pop()] = curly.start()
        ends: list[tuple[int, str]] = []
        for found in _FUNCTION.finditer(self._shell):
            name, start = found["named"] or found["plain"], found.start("open")
            if start not in closes:
                continue
            self._functions[name].append((start + 1, closes[start]))
            self._leave_functions(ends, start)
            ends.append((closes[start], name))
            self._owners_from.append(start + 1)
            self._owners.append(name)
        self._leave_functions(ends, len(self._shell) + 1)

    def _leave_functions(self, ends: list[tuple[int, str]], at: int) -> None:
        while ends and ends[-1][0] < at:
            self._owners_from.append(ends.pop()[0])
            self._owners.append(ends[-1][1] if ends else "")

    def _function_around(self, at: int) -> str:
        return self._owners[bisect_right(self._owners_from, at) - 1]

    def _line_runs_its_input(self, at: int) -> bool:
        end = self._shell.find(_NEWLINE, at)
        return self._has_one_in(
            self._input_runs_at,
            self._shell.rfind(_NEWLINE, 0, at) + 1,
            end if end >= 0 else len(self._shell),
        )

    @staticmethod
    def _has_one_in(places: list[int], start: int, end: int) -> bool:
        return bisect_left(places, start) < bisect_left(places, end)

    def _calls_in(self, start: int, end: int) -> list[tuple[int, str]]:
        first, last = bisect_left(self._calls_at, start), bisect_left(self._calls_at, end)
        return list(zip(self._calls_at[first:last], self._calls[first:last], strict=True))

    def _word_at(self, at: int) -> str:
        """The word at ``at`` without its quotes."""
        word = _OPERAND.match(self._shell, at)
        return self._text[at : word.end() if word else at].replace(_DOUBLE, "")

    def _key(self, name: str, at: int) -> str:
        """``name``, or for an argument of a function one name for all that function is given."""
        if _POSITIONAL.fullmatch(name) is None:
            return name
        return _arguments_of(self._function_around(at))

    def _split(self) -> Iterator[_Segment]:
        ends = [
            found.start()
            for found in _SEPARATOR.finditer(self._text)
            if self._levels[found.start()] == _SHELL
        ]
        ends.append(len(self._text))
        spans = list(zip([0, *(end + 1 for end in ends[:-1])], ends, strict=True))
        piped = self._pipes_into_use(spans)
        for (start, end), is_piped in zip(spans, piped, strict=True):
            uses: dict[str, list[int]] = defaultdict(list)
            named: set[str] = set()
            for use in _USE.finditer(self._text, start, end):
                if self._levels[use.start()] != _LITERAL:
                    uses[self._key(use["name"], use.start())].append(use.start())
                elif _POSITIONAL.fullmatch(use["name"]) is None:
                    named.add(use["name"])
            calls = self._calls_in(start, end)
            for at, function in calls:
                uses[_output_of(function)].append(at)
            if not uses and not named:
                continue
            shell = self._shell[start:end]
            yield _Segment(
                start,
                end,
                dict(uses),
                frozenset(named),
                puts_to_use=is_piped or self._expands_words(shell, start, end),
                targets=(
                    *(name for found in _TARGET.finditer(shell) for name in found.groups() if name),
                    *(_arguments_of(function) for _, function in calls),
                ),
                files=tuple(
                    (start + found.start(), self._word_at(start + found.end()))
                    for found in _REDIRECT.finditer(shell)
                ),
            )

    def _expands_words(self, shell: str, start: int, end: int) -> bool:
        if self._has_one_in(self._input_runs_at, start, end):
            return True
        if _EXPANDS_ITS_WORDS.search(shell) is not None:
            return True
        for command, word in _EXPANDS_WITH_A_LATER_WORD:
            begins = command.search(shell)
            if begins is not None and word.search(shell, begins.end()) is not None:
                return True
        return False

    def _pipes_into_use(self, spans: list[tuple[int, int]]) -> list[bool]:
        """For each command, whether a later one of its pipe runs or reads what it prints.

        Where a whole group is piped like that, the script is not placed at all.
        """
        piped = [False] * len(spans)
        for number in range(len(spans) - 1, -1, -1):
            start, end = spans[number]
            if not self._text.startswith(_PIPE, end) or self._text.startswith("||", end):
                continue
            following = number + (2 if self._text.startswith("|&", end) else 1)
            while (
                following < len(spans)
                and self._text.startswith(_NEWLINE, spans[following][1])
                and not self._shell[slice(*spans[following])].strip()
            ):
                following += 1
            if following >= len(spans):
                continue
            after = spans[following]
            piped[number] = (
                piped[following]
                or self._has_one_in(self._input_runs_at, *after)
                or _READS_ITS_INPUT.search(self._shell[slice(*after)]) is not None
            )
            shell = self._shell[start:end]
            if piped[number] and (
                _CLOSES_A_GROUP.match(shell) is not None or shell.count(")") > shell.count("(")
            ):
                self.placed = False
        return piped

    def loop_fed_by(self, heredoc: Heredoc) -> tuple[list[str], tuple[int, int]] | None:
        """The names the ``while read`` loop that takes ``heredoc`` reads, and its body."""
        operator = heredoc.operator
        line_start = self._text.rfind(_NEWLINE, 0, operator.start) + 1
        line_end = self._text.find(_NEWLINE, operator.end)
        closes = _ENDS_IN_DONE.search(self._shell[line_start : operator.start])
        if closes is None or line_end < 0 or self._text[operator.end : line_end].strip():
            return None
        done = line_start + closes.start("done")
        if done not in self._loops:
            return None
        opens, body = self._loops[done]
        number = bisect_left(self._whiles, opens)
        if number == 0:
            return None
        header = _HEADER.fullmatch(self._text, self._whiles[number - 1], opens)
        if header is None:
            return None
        return header["names"].split() or [_DEFAULT_NAME], (body, done)

    def keeps_as_text(self, names: list[str], body: tuple[int, int]) -> bool:
        """Whether nothing expands a value of ``names``, and no shell reads the loop's input."""
        return not self._gives_its_input_to_a_shell(body) and all(
            self._is_text_everywhere(name) for name in names
        )

    def _is_text_everywhere(self, name: str) -> bool:
        if name not in self._stays_text:
            self._stays_text[name] = self._follow(name)
        return self._stays_text[name]

    def _follow(self, start: str) -> bool:
        waiting = [start]
        followed = {start}
        handed_on: set[int] = set()
        while waiting:
            check_evaluation_deadline()
            name = waiting.pop()
            if name in self._handed_to_a_shell:
                return False
            reached: set[str] = set()
            for segment in self._using.get(name, []):
                if not self._is_text_in(segment, name):
                    return False
                reached.update(self._printed_by(segment, name))
                if segment.start not in handed_on:
                    handed_on.add(segment.start)
                    reached.update(segment.targets)
            for segment in self._naming.get(name, []):
                if segment.puts_to_use:
                    return False
                reached.update(segment.targets)
            waiting += reached - followed
            followed |= reached
        return True

    def _gives_its_input_to_a_shell(self, body: tuple[int, int]) -> bool:
        waiting = [body]
        seen: set[str] = set()
        while waiting:
            check_evaluation_deadline()
            start, end = waiting.pop()
            if self._has_one_in(self._input_runs_at, start, end):
                return True
            called = {function for _, function in self._calls_in(start, end)} - seen
            seen |= called
            waiting += [span for function in called for span in self._functions[function]]
        return False

    def _is_text_in(self, segment: _Segment, name: str) -> bool:
        uses = segment.uses[name]
        if segment.puts_to_use or any(
            word in self._files_run and at > uses[0] for at, word in segment.files
        ):
            return False
        is_output = name.endswith(_OUTPUT)
        return all(
            self._expands_nothing(segment, self._around[at] if is_output else at) for at in uses
        )

    def _expands_nothing(self, segment: _Segment, at: int) -> bool:
        """Whether bash takes what stands at ``at`` as it is, and each substitution around it."""
        for _ in range(_MOST_AROUND):
            if at == _NOWHERE:
                return True
            level = self._levels[at]
            if self._text[at] in "<>" or level == _INNER:
                return False
            if level == _SHELL and not self._is_taken_whole(segment, at):
                return False
            at = self._around[at]
        return False

    def _is_taken_whole(self, segment: _Segment, at: int) -> bool:
        """Whether the word at ``at`` stands where bash expands no file names."""
        if self._is_assigned(segment, at):
            return True
        shell, start = self._shell, segment.start
        word = self._word_start(segment, at)
        if _CASE.search(shell[max(start, word - _CASE_LENGTH) : word]) is not None:
            return True
        if shell.rfind("[[", start, at) > shell.rfind("]]", start, at):
            return True
        closes = shell.find("]]", at, segment.end)
        return closes >= 0 and shell.find("[[", at, closes) < 0

    def _is_assigned(self, segment: _Segment, at: int) -> bool:
        word = self._word_start(segment, at)
        return (
            _ASSIGNMENT.match(self._shell, word, at) is not None
            and self._shell.find("(", word, at) < 0
        )

    def _word_start(self, segment: _Segment, at: int) -> int:
        return max(
            segment.start,
            *(self._shell.rfind(blank, segment.start, at) + 1 for blank in _BLANKS),
        )

    def _printed_by(self, segment: _Segment, name: str) -> set[str]:
        """The output of each function in which ``segment`` may print the value of ``name``."""
        functions: set[str] = set()
        for at in segment.uses[name]:
            function = self._function_around(at)
            if not function or _output_of(function) in functions:
                continue
            for _ in range(_MOST_AROUND):
                if self._around[at] == _NOWHERE:
                    break
                at = self._around[at]
            if not self._is_assigned(segment, at):
                functions.add(_output_of(function))
        return functions


#: What marks a name of this module for something of a function; no variable ends like that.
_ARGUMENTS: Final = "()"
_OUTPUT: Final = "|"


def _only_checks(options: str) -> bool:
    """Whether a shell with ``options`` reads its file without running it."""
    words = options.split()
    return any(_NO_RUN in word for word in words) and all(
        _KEEPS_NO_RUN.fullmatch(word) for word in words
    )


def _arguments_of(function: str) -> str:
    return function + _ARGUMENTS


def _output_of(function: str) -> str:
    return function + _OUTPUT


@lru_cache(maxsize=_SCRIPTS_KEPT)
def _text_rows(script: str) -> tuple[tuple[int, int], ...]:
    """The body of each here-document of ``script`` with a file pattern that a loop keeps as text."""
    if _OPERATOR not in script:
        return ()
    scan = scan_heredocs(script)
    fed = [
        heredoc
        for heredoc in scan.heredocs
        if heredoc.operator.quoted
        and heredoc.terminated
        and _GLOB_WORD.search(script, heredoc.body_start, heredoc.closer_start) is not None
    ]
    if not fed or scan.stopped_at is not None:
        return ()
    read = _Script(script, scan)
    if not read.placed:
        return ()
    found: list[tuple[int, int]] = []
    for heredoc in fed:
        loop = read.loop_fed_by(heredoc)
        if loop is not None and read.keeps_as_text(*loop):
            found.append((heredoc.body_start, heredoc.closer_start))
    return tuple(found)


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
    still = set(_pattern_rows(after))
    lines = set(after.splitlines())
    return "".join(f"{row}\n" for row in was if row not in still and row in lines)


def _pattern_rows(script: str) -> list[str]:
    return [
        row
        for start, end in _text_rows(script)
        for row in script[start:end].splitlines()
        if _GLOB_WORD.search(row) is not None
    ]
