"""A Bash command with its variables written out, where it shows every value they can have.

GitHub #1128: ``for d in roles collections; do ls "./$d"/*; done`` was judged with the variable
cut out, as a glob of the folder above. :func:`literal_value_views` spells such a command once
per value, so a caller can judge what the command really names.

The views replace the command as written, so they relax a guard and the reading is closed by
construction. A variable is written out only when every use of it follows a literal, non-empty
value on every path: a plain assignment outside any branch, loop, pipe or subshell, or the
``for`` whose body holds the use. Every other value it is given anywhere is tried as well.
Text that could set a variable some other way (``read``, ``eval``, a function, a sourced file)
or that this reader does not model gives no views, and the caller judges the command as written.
"""

from __future__ import annotations

import bisect
import itertools
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline

#: Views made for one command; one needing more gives none.
MAX_VIEWS: Final = 16
#: How many times values are written out: one may be built from another (``w=$s/x``).
_MAX_ROUNDS: Final = 4

_NAME: Final = r"[A-Za-z_][A-Za-z0-9_]*"
_QUOTING: Final = str.maketrans("", "", "'\"")
#: What may set a variable, split a value or change how text is read without this reader seeing it.
_UNCERTAIN: Final = re.compile(
    r"\\|`|<<|\(\(|\(\s*\)|\$\[|\$'|\$\"|\$\{(?!" + _NAME + r"\})"
    r"|\]\+?="
    r"|\b(?:IFS|read|readarray|mapfile|getopts|declare|typeset|local|export|readonly|unset|eval"
    r"|source|let|select|alias|trap|coproc|wait|function|case|enable)\b"
)
_REFERENCE: Final = re.compile(rf"\$(?:\{{({_NAME})\}}|({_NAME}))")
_ASSIGNMENT: Final = re.compile(rf"({_NAME})=(.*)", re.DOTALL)
#: A word that gives a name a value.
_SETS_A_NAME: Final = re.compile(_NAME + r"(?:\[[^\]]*\])?\+?=")
#: Any text that could give a name a value, wherever it stands.
_GIVES_A_VALUE: Final = re.compile(rf"(?<![A-Za-z0-9_$])({_NAME})(?=\+?=|\[)")
#: A name that stands as text, so not as ``$name``.
_BARE_NAME: Final = re.compile(rf"(?<![A-Za-z0-9_$])(?<!\$\{{){_NAME}")
#: Letters of options are no name bash could set.
_OPTION: Final = re.compile(r"-[A-Za-z]+")
#: A redirection that puts a file's number in a variable.
_NUMBER_KEPT: Final = re.compile(r"\{.*\}", re.DOTALL)
#: What lets bash make another word of one: a variable, braces or a glob.
_MADE_LATER: Final = re.compile(r"[${*?\[]")
#: A format of ``printf`` that sets the variable its argument names.
_COUNTS: Final = re.compile(r"%[^%A-Za-z]*[hlLjztq]*n")
_PRINTF: Final = "printf"
_TIME: Final = "time"
_COMPARES: Final = "[["
_TESTS: Final = frozenset({_COMPARES, "[", "test"})
_IS_SET: Final = "-v"
#: Between these ``[[`` works out both sides as numbers, which may set a variable.
_COMPARES_NUMBERS: Final = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
#: Variables bash sets by itself, so an assignment does not say what they hold.
_KEPT_BY_BASH: Final = re.compile(
    r"_|S?RANDOM|SECONDS|LINENO|EPOCH\w+|(?:OLD)?PWD|DIRSTACK|GROUPS|FUNCNAME|E?UID|PPID|HISTCMD"
    r"|PIPESTATUS|COLUMNS|LINES|REPLY|OPT\w+|COMP\w+|BASH\w*"
)
#: Quoting whose quotes hold no quote character of the other kind, which is part of the text.
_PLAINLY_QUOTED: Final = re.compile(r"""(?:[^'"]|'[^'"]*'|"[^'"]*")*""")
#: A value that is one word and the same text in any quoting.
_LITERAL: Final = re.compile(r"[A-Za-z0-9._/+@%,:=-]+")

_WORD_ENDS: Final = " \t\n;&|()<>"
_OPERATOR: Final = re.compile(r"&&|\|\||\|&|&>>?|>&|<&|<>|>>|>\||[;&|()<>\n]")
_REDIRECTIONS: Final = frozenset({"&>", "&>>", ">&", "<&", "<>", ">>", ">|", "<", ">"})
_SEQUENCE: Final = frozenset({";", "\n"})
_LOOPS: Final = frozenset({"while", "until"})
_OPENS_A_BRANCH: Final = frozenset({"if", "{"})
_CLOSES_A_BRANCH: Final = frozenset({"fi", "}"})
_BEFORE_COMMAND: Final = frozenset({"then", "else", "elif", "!", _TIME})
#: A sourced file may set anything; the other two may be what sources it.
_SOURCES: Final = frozenset({".", "command", "builtin"})
_MOVES: Final = frozenset({"cd", "pushd", "popd"})
_FOR: Final = "for"
_IN: Final = "in"
_DO: Final = "do"
_DONE: Final = "done"


class _NotReadError(Exception):
    """The reader met text it does not model."""


@dataclass
class _Token:
    """A word or an operator, with its offset."""

    text: str
    start: int
    is_word: bool


@dataclass
class _Loop:
    """A ``for`` over literal values, and the offsets of its body."""

    name: str
    values: list[str]
    start: int = -1
    end: int = -1


@dataclass
class _Values:
    """Everything a command shows about the value of one name."""

    values: list[str] = field(default_factory=list)
    #: Where the name is given a value this reader understood.
    understood: set[int] = field(default_factory=set)
    #: From where on a plain assignment holds.
    assigned_at: int | None = None
    assignments: int = 0
    loops: list[_Loop] = field(default_factory=list)
    unknown: bool = False

    def add(self, value: str) -> None:
        """Record one more value the name is given."""
        if value not in self.values:
            self.values.append(value)


@dataclass
class _Use:
    """One ``$name``."""

    start: int
    end: int
    name: str


def _tokens(command: str) -> Iterator[_Token]:
    """The words and operators of ``command``; a quoted substitution is not read."""
    index = 0
    while index < len(command):
        check_evaluation_deadline()
        char = command[index]
        if char in " \t":
            index += 1
            continue
        operator = _OPERATOR.match(command, index)
        if operator is not None:
            yield _Token(operator.group(), index, is_word=False)
            index = operator.end()
            continue
        if char == "#":
            raise _NotReadError
        start = index
        while index < len(command) and command[index] not in _WORD_ENDS:
            if command.startswith("$(", index):
                break
            if command[index] in "'\"":
                end = command.find(command[index], index + 1)
                if end < 0 or (command[index] == '"' and "$(" in command[index:end]):
                    raise _NotReadError
                index = end
            index += 1
        if index < len(command) and command[index] in "<>":
            if command[start:index].isdigit():
                continue  # the number of the file the redirection is for
            if _NUMBER_KEPT.fullmatch(command, start, index) is not None:
                raise _NotReadError
        yield _Token(command[start:index], start, is_word=True)
        if command.startswith("$(", index):
            index += 1


def _literal(text: str) -> str | None:
    """The value of a word that is one literal, or None."""
    if _PLAINLY_QUOTED.fullmatch(text) is None:
        return None
    value = text.translate(_QUOTING)
    return value if _LITERAL.fullmatch(value) is not None else None


class _Reader:
    """Reads a command's structure once, collecting what it shows about each name."""

    def __init__(self, command: str) -> None:
        self._tokens = list(_tokens(command))
        self.names: dict[str, _Values] = {}
        #: What is open: ``(``, a branch opener, a loop word, or the loop of a ``for``.
        self._open: list[str | _Loop] = []
        #: Where the last list put behind (``&``) ends.
        self._last_behind = max((t.start for t in self._tokens if t.text == "&"), default=-1)
        #: The words that give a name a value, and the lists of the ``for`` loops with their name.
        self.assignments = [
            (token.start, token.start + len(token.text))
            for token in self._tokens
            if token.is_word and _SETS_A_NAME.match(token.text) is not None
        ]
        self.lists: list[tuple[int, int, str]] = []
        #: Whether a name is given what a substitution prints.
        self.keeps_output = any(
            before.is_word
            and after.text == "("
            and after.start == before.start + len(before.text) + 1
            and _SETS_A_NAME.match(before.text) is not None
            for before, after in itertools.pairwise(self._tokens)
        )

    def run(self) -> dict[str, _Values]:
        """Read every token."""
        tokens = self._tokens
        self._refuse_what_sets_a_name_unseen()
        index = 0
        at_command = True
        before = ";"  # the operator that ended the statement before this one
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if not token.is_word:
                if token.text in _REDIRECTIONS:
                    if index >= len(tokens) or not tokens[index].is_word:
                        raise _NotReadError
                    index += 1  # its target
                    continue
                if token.text == "(":
                    self._open.append("(")
                elif token.text == ")":
                    self._close("(")
                    if index < len(tokens) and (
                        tokens[index].is_word or tokens[index].text in _REDIRECTIONS
                    ):
                        raise _NotReadError  # `x=$(y) command`: its command is not looked at
                if token.text != "\n" or at_command is False:
                    before = token.text  # a newline after `&&` does not end the statement
                at_command = token.text != ")"
                continue
            if not at_command:
                continue
            word = token.text
            if word == _FOR:
                index = self._for(index)
                at_command, before = True, _DO
            elif word in _LOOPS or word in _OPENS_A_BRANCH:
                self._open.append(word)
                before = word
            elif word in _CLOSES_A_BRANCH:
                self._close(*_OPENS_A_BRANCH)
                at_command = False
            elif word == _DO:
                before = word
            elif word == _DONE:
                loop = self._close(*_LOOPS)
                if isinstance(loop, _Loop):
                    loop.end = token.start
                at_command = False
            elif word in _BEFORE_COMMAND:
                before = word
                if word == _TIME and index < len(tokens) and tokens[index].text.startswith("-"):
                    raise _NotReadError  # its option stands where the command is looked for
            elif _ASSIGNMENT.fullmatch(word) is not None:
                index = self._assignments(index - 1, before)
                # `x=1 command`, also with a redirection between them.
                at_command = index < len(tokens) and (
                    tokens[index].is_word or tokens[index].text in _REDIRECTIONS
                )
            elif _SETS_A_NAME.match(word) is not None:
                continue  # `x+=1 command`
            else:
                plain = word.translate(_QUOTING)
                if plain in _SOURCES or (plain in _MOVES and self._in_a_loop()):
                    raise _NotReadError  # after a move a later pass starts somewhere else
                if not plain or (
                    plain not in _TESTS
                    and _MADE_LATER.search(plain) is not None
                    and ("/" not in plain or "{" in plain)
                ):
                    raise _NotReadError  # a command the text does not name may be `read`
                at_command = False
        if self._open:
            raise _NotReadError
        return self.names

    def _refuse_what_sets_a_name_unseen(self) -> None:
        """Give up on a ``printf`` or a test that may set a variable the text does not name."""
        test = ""
        for index, token in enumerate(self._tokens):
            plain = token.text.translate(_QUOTING)
            if not token.is_word:
                if test != _COMPARES and token.text not in _REDIRECTIONS:
                    test = ""
                continue
            if plain == _PRINTF:
                form = self._tokens[index + 1] if index + 1 < len(self._tokens) else None
                if form is None or not form.is_word:
                    raise _NotReadError
                text = form.text.translate(_QUOTING)
                if (
                    text.startswith("-")
                    or _MADE_LATER.search(text) is not None
                    or _COUNTS.search(text) is not None
                ):
                    raise _NotReadError
            if plain in _TESTS:
                test = plain
            elif plain == "]]":
                test = ""
            elif (test and plain == _IS_SET) or (test == _COMPARES and plain in _COMPARES_NUMBERS):
                raise _NotReadError

    def names_set_elsewhere(self) -> set[str]:
        """The names that stand as text where this reader did not read them being given a value.

        Whatever sets a variable has to name it (``printf %n d``, ``[[ d++ -eq 0 ]]``), so a name
        found only as ``$d`` and in its own assignments holds nothing else.
        """
        found: set[str] = set()
        for token in self._tokens:
            check_evaluation_deadline()
            plain = token.text.translate(_QUOTING)
            if not token.is_word or _OPTION.fullmatch(plain) is not None:
                continue
            for text in {token.text, plain}:
                for match in _BARE_NAME.finditer(text):
                    entry = self.names.get(match.group())
                    if entry is None or (match.start() == 0 and token.start in entry.understood):
                        continue
                    found.add(match.group())
        return found

    def _in_a_loop(self) -> bool:
        return any(isinstance(item, _Loop) or item in _LOOPS for item in self._open)

    def _close(self, *openers: str) -> str | _Loop:
        """Close the innermost open construct, which must be one of ``openers`` (or a ``for``)."""
        if not self._open:
            raise _NotReadError
        item = self._open.pop()
        if isinstance(item, _Loop):
            if "while" not in openers:
                raise _NotReadError
        elif item not in openers:
            raise _NotReadError
        return item

    def _for(self, index: int) -> int:
        """Read ``NAME in values; do`` from after ``for``; the index after ``do``."""
        tokens = self._tokens
        if index + 1 >= len(tokens) or tokens[index + 1].text != _IN:
            raise _NotReadError
        name = tokens[index]
        entry = self.names.setdefault(name.text, _Values())
        entry.understood.add(name.start)
        self.lists.append((tokens[index + 1].start, 0, name.text))
        index += 2
        loop = _Loop(name.text, [])
        while index < len(tokens) and tokens[index].is_word:
            value = _literal(tokens[index].text)
            if value is None:
                entry.unknown = True
            else:
                loop.values.append(value)
                entry.add(value)
            index += 1
        while index < len(tokens) and tokens[index].text in _SEQUENCE:
            index += 1
        if index >= len(tokens) or tokens[index].text != _DO:
            raise _NotReadError
        entry.unknown = entry.unknown or not loop.values
        loop.start = tokens[index].start
        self.lists[-1] = (self.lists[-1][0], loop.start, name.text)
        entry.loops.append(loop)
        self._open.append(loop)
        return index + 1

    def _assignments(self, index: int, before: str) -> int:
        """Read the assignments a statement begins with; the index of what follows them."""
        tokens = self._tokens
        found: list[tuple[_Token, str, str | None]] = []
        while index < len(tokens) and tokens[index].is_word:
            match = _ASSIGNMENT.fullmatch(tokens[index].text)
            if match is None:
                return index  # given to one command only: not understood, so the name is dropped
            found.append((tokens[index], match.group(1), _literal(match.group(2))))
            index += 1
        after = tokens[index].text if index < len(tokens) else ";"
        if after in _REDIRECTIONS or after == "(":
            return index
        # `d=a && b &` puts the assignment behind too.
        joined = after == "&&" and tokens[index].start > self._last_behind
        always = not self._open and before in _SEQUENCE and (after in _SEQUENCE or joined)
        for token, name, value in found:
            entry = self.names.setdefault(name, _Values())
            entry.understood.add(token.start)
            entry.assignments += 1
            if value is None:
                entry.unknown = True
                continue
            entry.add(value)
            if always and entry.assigned_at is None:
                entry.assigned_at = token.start
        return index


def _uses(command: str) -> list[_Use]:
    """Each ``$name`` bash expands; one inside single quotes is another shell's."""
    uses: list[_Use] = []
    in_single = in_double = False
    index = 0
    while index < len(command):
        char = command[index]
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif command.startswith("$$", index) and not in_single:
            index += 2  # the process id
            continue
        elif char == "$" and not in_single:
            match = _REFERENCE.match(command, index)
            if match is not None:
                uses.append(_Use(index, match.end(), match.group(1) or match.group(2)))
                index = match.end()
                continue
        index += 1
    return uses


def _in_own_loops(uses: list[_Use], entry: _Values) -> bool:
    """Whether each use stands in the body of a ``for`` that gives the name its value."""
    return all(any(loop.start < use.start < loop.end for loop in entry.loops) for use in uses)


def _given_on(reader: _Reader, uses: list[_Use], by_name: dict[str, list[_Use]]) -> set[str]:
    """The names whose value another variable may still hold when they have their next one.

    A view gives each use one value, so it does not show the values such a variable collects.
    A ``for`` over the value gives it on only where the name it sets is read outside its body.
    """
    starts = [use.start for use in uses]

    def used_between(start: int, end: int) -> set[str]:
        inside = uses[bisect.bisect_left(starts, start) : bisect.bisect_left(starts, end)]
        return {use.name for use in inside}

    if reader.keeps_output:
        return set(by_name)
    given_on: set[str] = set()
    for start, end in reader.assignments:
        given_on |= used_between(start, end)
    lists = [(used_between(start, end), name) for start, end, name in reversed(reader.lists)]
    for used, name in lists:
        if not _in_own_loops(by_name.get(name, []), reader.names[name]):
            given_on |= used
    changed = True
    while changed:
        check_evaluation_deadline()
        changed = False
        for used, name in lists:
            if name in given_on and not used <= given_on:
                given_on |= used
                changed = True
    return given_on


def _choices(command: str, reader: _Reader) -> dict[tuple[str, int], list[_Use]]:
    """The uses to write out, grouped by what has one value at a time.

    A key is ``(name, offset)``: the uses in the body of the only ``for`` that gives the name
    a value share one value per pass, any other use is a group of its own.
    """
    names = reader.names
    for match in _GIVES_A_VALUE.finditer(command):
        entry = names.get(match.group(1))
        if entry is not None and match.start() not in entry.understood:
            entry.unknown = True
    for name in reader.names_set_elsewhere():
        names[name].unknown = True
    by_name: dict[str, list[_Use]] = {}
    all_uses = _uses(command)
    for use in all_uses:
        by_name.setdefault(use.name, []).append(use)
    given_on = _given_on(reader, all_uses, by_name)
    groups: dict[tuple[str, int], list[_Use]] = {}
    for name, uses in by_name.items():
        entry = names.get(name)
        if entry is None or entry.unknown or _KEPT_BY_BASH.fullmatch(name) is not None:
            continue
        if len(entry.values) > 1 and name in given_on:
            continue
        since = entry.assigned_at if entry.assigned_at is not None else len(command)
        if not all(
            use.start > since or any(loop.start < use.start < loop.end for loop in entry.loops)
            for use in uses
        ):
            continue
        shared = len(entry.values) == 1 or (len(entry.loops) == 1 and not entry.assignments)
        for use in uses:
            groups.setdefault((name, -1 if shared else use.start), []).append(use)
    return groups


def literal_value_views(command: str) -> list[str]:
    """Every way ``command`` reads with its literally assigned variables written out.

    Empty when no variable can be written out, or when that takes over :data:`MAX_VIEWS` views.
    A value built from another variable is written out once that one is.
    """
    views = _views_once(command)
    for _round in range(_MAX_ROUNDS - 1):
        deeper = [each for view in views for each in _views_once(view) or [view]]
        if deeper == views or len(deeper) > MAX_VIEWS:
            break
        views = deeper
    return views


def _views_once(command: str) -> list[str]:
    """:func:`literal_value_views` for the values written as plain text in ``command`` itself."""
    if "$" not in command or _UNCERTAIN.search(command.translate(_QUOTING)) is not None:
        return []
    if _UNCERTAIN.search(command) is not None:
        return []
    try:
        reader = _Reader(command)
        names = reader.run()
    except _NotReadError:
        return []
    groups = _choices(command, reader)
    if not groups:
        return []
    count = 1
    for name, _at in groups:
        count *= len(names[name].values)
        if count > MAX_VIEWS:
            return []
    written_out = {use.start for uses in groups.values() for use in uses}
    # `$z$d` with d=a is `${z}a`: `$za` would be another variable.
    kept = [
        (use.start, use.end, f"${{{use.name}}}")
        for use in _uses(command)
        if use.start not in written_out and use.end in written_out
    ]
    views: list[str] = []
    for chosen in itertools.product(*(names[name].values for name, _at in groups)):
        spelled = sorted(
            [
                *kept,
                *(
                    (use.start, use.end, value)
                    for uses, value in zip(groups.values(), chosen, strict=True)
                    for use in uses
                ),
            ]
        )
        parts: list[str] = []
        at = 0
        for start, end, value in spelled:
            parts += (command[at:start], value)
            at = end
        views.append("".join([*parts, command[at:]]))
    return views
