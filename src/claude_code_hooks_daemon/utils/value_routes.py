"""Which texts reach a shell variable other than by an assignment (GitHub #1130).

``read``, ``mapfile`` and ``printf -v`` give a variable its value, and ``$1`` holds what a function
is called with. A reader of the shell text reports each command here as it ends and each group,
loop and function as it opens and closes; this module answers with ``name`` and value. A value is
a list of the reader's own word parts, never looked into here.

A group's texts are handed on under one made-up name, so each step costs the same however many
there are. Not followed: what a command makes of a file, and ``coproc``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Generic, TypeVar

_Part = TypeVar("_Part")

_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FUNCTION: Final = re.compile(
    r"(?:^|[\s;&|({])(?:function[ \t]+([^\s;&|()<>$'\"`{}]+)|([^\s;&|()<>$'\"`{}=]+)[ \t]*\([ \t]*\))"
)
_NOT_A_NAME: Final = re.compile(r"[^A-Za-z0-9_]")
_ARGUMENTS: Final = "__arguments_of_"
_OUTPUT: Final = "__output_of_"
_TEXTS: Final = "__texts_"

_WRAPPERS: Final = frozenset({"builtin", "command"})
_PRINTS: Final = frozenset({"echo", "printf"})
_PRINTF: Final = "printf"
_READ: Final = "read"
_READS_LINES: Final = frozenset({"mapfile", "readarray"})
_SET: Final = "set"
_SHELLS: Final = frozenset({"bash", "sh", "dash", "zsh", "ksh"})
_EVAL: Final = "eval"
#: ``-c``, ``-lc``, ``-euc``: the next word is a program.
_PROGRAM_OPTION: Final = re.compile(r"-[A-Za-z]*c[A-Za-z]*")
_LOOPS: Final = frozenset({"for", "select"})
#: Options of ``read`` and ``mapfile`` that take a value, and the variable used without a name.
_READ_VALUES: Final = "dinNptu"
_LINES_VALUES: Final = "dnOsuCc"
_READ_DEFAULT: Final = "REPLY"
_LINES_DEFAULT: Final = "MAPFILE"

_SUBSHELL: Final = "("
_PROCESS: Final = "<("
_SUBSTITUTION: Final = "$("
_CLOSERS: Final[dict[str, frozenset[str]]] = {
    "}": frozenset({"{"}),
    "fi": frozenset({"if"}),
    "esac": frozenset({"case"}),
    "done": frozenset({"while", "until", "for", "select"}),
    ")": frozenset({_SUBSHELL, _PROCESS, _SUBSTITUTION}),
}
#: The words that open and close what this module follows.
OPENERS: Final = frozenset({"{", "if", "case", "while", "until", "for", "select"})
CLOSERS: Final = frozenset(_CLOSERS) - {")"}


@dataclass
class _Level(Generic[_Part]):
    """A group, loop, branch, function body or substitution; the first one is the whole text."""

    opener: str
    scope: str
    #: The function whose body this is.
    function: str | None = None
    #: What the pipe into it carries.
    given: list[list[_Part]] = field(default_factory=list)
    #: What the pipe into the command being read carries.
    piped: list[list[_Part]] = field(default_factory=list)
    printed: list[list[_Part]] = field(default_factory=list)
    #: What the group that has just closed printed.
    closed: list[list[_Part]] = field(default_factory=list)


@dataclass
class Command(Generic[_Part]):
    """One simple command: its words with quotes removed, and as the reader's parts."""

    name: str | None
    texts: Sequence[str]
    words: Sequence[list[_Part]]
    #: The here-strings and heredoc bodies it reads.
    input: Sequence[list[_Part]]
    input_texts: Sequence[str]


class ValueRoutes(Generic[_Part]):
    """Follows printed texts and arguments to the variables that receive them."""

    def __init__(
        self,
        text: str,
        give: Callable[[str, list[_Part]], None],
        refer: Callable[[str], _Part],
        form: Callable[[list[_Part], list[_Part]], list[_Part]],
    ) -> None:
        self._give = give
        self._refer = refer
        self._form = form
        self._functions = {one or other for one, other in _FUNCTION.findall(text)}
        self._levels: list[_Level[_Part]] = [_Level("", "")]
        #: Programs handed to another shell, or to ``eval``, which know this one's variables.
        self.programs: list[str] = []
        self._defined: str | None = None
        self._bundles = 0
        #: Variables read from no text seen so far, and what process substitutions print.
        self._waiting: list[str] = []
        self._processes: list[list[_Part]] = []

    @property
    def arguments(self) -> str:
        """The name that holds what ``$1`` and ``$@`` may be here."""
        return _made_up(_ARGUMENTS, self._levels[-1].scope)

    def defines(self, function: str) -> None:
        """The next group is the body of ``function``."""
        self._defined = function

    def opened(self, opener: str) -> None:
        """A group, loop or substitution begins."""
        level = self._levels[-1]
        function, self._defined = self._defined, None
        self._levels.append(
            _Level(
                opener,
                level.scope if function is None else function,
                function,
                [] if opener in (_PROCESS, _SUBSTITUTION) else level.piped or level.given,
            )
        )

    def closed(self, closer: str) -> list[list[_Part]]:
        """What ``closer`` ends is over: the texts of a substitution, else nothing.

        An end with no beginning is passed over.
        """
        if len(self._levels) == 1 or self._levels[-1].opener not in _CLOSERS[closer]:
            return []
        level = self._levels.pop()
        texts = self._bundle(level.printed)
        if level.function is not None:
            for value in texts:
                self._give(_made_up(_OUTPUT, level.function), value)
        elif level.opener == _PROCESS:
            self._processes += texts
        elif level.opener == _SUBSTITUTION:
            return texts
        else:
            self._levels[-1].closed = texts
        return []

    def ended(self, command: Command[_Part], *, pipes: bool) -> None:
        """A command is over, and its output goes into the next one when it ``pipes``."""
        level = self._levels[-1]
        name, skipped = command.name, 0
        while name in _WRAPPERS and skipped < len(command.texts):
            name = command.texts[skipped]
            skipped += 1
        if name is None and not command.words and not level.closed:
            return  # a line end after a pipe, or the first half of an operator
        texts, words = command.texts[skipped:], command.words[skipped:]
        self._start_shell([name or "", *texts], words, command.input_texts)
        given = [*command.input] or level.piped or level.given
        output = level.closed
        level.closed = []
        if name == _READ:
            self._receive(_read_names(texts), given)
        elif name in _READS_LINES:
            self._receive(_line_names(texts), given)
        elif name == _PRINTF and texts and texts[0].startswith("-v"):
            target = texts[0][2:] or (texts[1] if len(texts) > 1 else "")
            values = words[1:] if texts[0][2:] else words[2:]
            self._give_each(target, self._printed(name, values))
        elif name in _PRINTS:
            output = self._printed(name, words)
        elif name is not None and name in self._functions:
            self._give_each(_made_up(_ARGUMENTS, name), words)
            output = [[self._refer(_made_up(_OUTPUT, name))]]
        elif name == _SET:
            self._set(texts, words)
        elif name in _LOOPS and len(texts) == 1:
            self._give(texts[0], [self._refer(self.arguments)])
        elif name is not None and not output:
            output = given  # a filter
        output = self._bundle(output)
        level.piped = output if pipes else []
        if not pipes:
            level.printed += output

    def finish(self) -> None:
        """Give what process substitutions print to the variables read from an unseen text."""
        texts = self._bundle(self._processes)
        for name in self._waiting:
            for value in texts:
                self._give(name, value)

    def _start_shell(
        self, texts: Sequence[str], words: Sequence[list[_Part]], input_texts: Sequence[str]
    ) -> None:
        """Note the program a command hands to a shell, and the arguments it gives with it."""
        if texts[0] == _EVAL:
            self.programs += [*texts[1:], " ".join(texts[1:])]
            return
        shell = next(
            (at for at, text in enumerate(texts) if text.rpartition("/")[2] in _SHELLS), None
        )
        if shell is None:
            return
        option = next(
            (
                at
                for at, text in enumerate(texts[shell + 1 :], start=shell + 1)
                if _PROGRAM_OPTION.fullmatch(text)
            ),
            None,
        )
        if option is None:
            self.programs += input_texts
            return
        self.programs += texts[option + 1 : option + 2]
        # Its `$1` stands in no function: it is read as a text of its own. `words` has no name.
        self._give_each(_made_up(_ARGUMENTS, ""), words[option + 1 :])

    def _receive(self, names: Sequence[str], values: list[list[_Part]]) -> None:
        if not values:
            self._waiting += [name for name in names if _NAME.fullmatch(name)]
            return
        bundle = self._bundle(values)
        for name in names:
            self._give_each(name, bundle)

    def _give_each(self, name: str, values: Sequence[list[_Part]]) -> None:
        name = name.partition("[")[0]
        if _NAME.fullmatch(name) is not None:
            for value in values:
                self._give(name, value)

    def _printed(self, name: str | None, words: Sequence[list[_Part]]) -> list[list[_Part]]:
        """What a printing command makes of its words; the first of ``printf`` is a format."""
        if name == _PRINTF and words:
            printed = self._bundle([*words[1:]])
            return [self._form(words[0], printed[0] if printed else []), *printed]
        return [*words]

    def _set(self, texts: Sequence[str], words: Sequence[list[_Part]]) -> None:
        """``set -- a b`` and ``set a b`` change the arguments."""
        first = next(
            (index for index, text in enumerate(texts) if text == "--" or text[:1] not in "-+"),
            len(texts),
        )
        if texts[first : first + 1] == ["--"]:
            first += 1
        self._give_each(self.arguments, words[first:])

    def _bundle(self, values: list[list[_Part]]) -> list[list[_Part]]:
        """``values`` under one name, when there are several."""
        if len(values) <= 1:
            return values
        self._bundles += 1
        name = f"{_TEXTS}{self._bundles}"
        for value in values:
            self._give(name, value)
        return [[self._refer(name)]]


def is_made_up(name: str) -> bool:
    """Whether this module invented ``name``, so that no message should show it."""
    return name.startswith((_ARGUMENTS, _OUTPUT, _TEXTS))


def _made_up(kind: str, name: str) -> str:
    return kind + _NOT_A_NAME.sub("_", name)


def _operands(texts: Sequence[str], valued: str) -> tuple[list[str], list[str]]:
    """The words that are no option, and the value of each ``-a``."""
    operands: list[str] = []
    arrays: list[str] = []
    index = 0
    while index < len(texts):
        text = texts[index]
        index += 1
        if text == "--":
            operands += texts[index:]
            break
        if not text.startswith("-") or len(text) == 1:
            operands.append(text)
            continue
        for at, letter in enumerate(text[1:], start=1):
            if letter not in valued and letter != "a":
                continue
            value = text[at + 1 :]
            if not value and index < len(texts):
                value = texts[index]
                index += 1
            if letter == "a":
                arrays.append(value)
            break
    return operands, arrays


def _read_names(texts: Sequence[str]) -> list[str]:
    operands, arrays = _operands(texts, _READ_VALUES)
    return [*operands, *arrays] or [_READ_DEFAULT]


def _line_names(texts: Sequence[str]) -> list[str]:
    operands, _ = _operands(texts, _LINES_VALUES)
    return operands or [_LINES_DEFAULT]
