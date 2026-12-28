"""Whether a line of a shell script sets a name that it does not write out (GitHub #1227).

``read -r "$1"`` may set any name of the script, so a reader that follows one name through the
lines cannot do so any more. ``read -r n <<< "$1"`` sets ``n`` and nothing else.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

_PIECE: Final = re.compile(
    r"(?P<opens>\()|(?P<closes>\))|(?P<leads>&?[<>]+&?)|(?P<ends>[;&|\n])"
    r"""|(?P<word>(?:[^\s;&|()<>"'`\\]|\\.|"(?:[^"\\]|\\.)*"|'[^']*'|`[^`]*`)+)""",
    re.DOTALL,
)
_SETS: Final = re.compile(
    r"\b(?:declare|typeset|local|export|readonly|read|mapfile|readarray|getopts|printf|unset|let)\b"
)
_ASSIGNS: Final = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
_BEFORE_A_COMMAND: Final = frozenset(
    {
        *("if", "then", "elif", "else", "while", "until", "do", "!", "{", "time"),
        *("command", "builtin"),
    }
)
_OPENS_A_GROUP: Final = "{"
_COMMENT: Final = "#"
#: The options that take a value, which is no name, as their letters.
_OPTIONS_WITH_A_VALUE: Final[Mapping[str, str]] = {
    "read": "dinNptu",
    "mapfile": "dnOsucC",
    "readarray": "dnOsucC",
}
_GETOPTS: Final = "getopts"
_LET: Final = "let"
_PRINTF: Final = "printf"
_PRINTS_INTO: Final = "-v"
_OPTIONS_END: Final = "--"
_QUOTING: Final = re.compile(r"[\\'\"]")
_COMPUTED: Final = re.compile(r"[$`]")
#: A name that stands there in full, whatever its index or its value is.
_WRITTEN_OUT: Final = re.compile(r"[\"']*[A-Za-z_]\w*(?![\w$`\"'\\{])")


def sets_a_computed_name(text: str) -> bool:
    """Whether a command of the line sets a name with an expansion in it."""
    if _SETS.search(text) is None or _COMPUTED.search(text) is None:
        return False
    command = _Command()
    around: list[_Command] = []
    last_end = -1
    for piece in _PIECE.finditer(text):
        kind = piece.lastgroup
        if kind == "opens":
            around.append(command)
            command = _Command()
        elif kind == "closes":
            # One that nothing opened ends the pattern of a case.
            command = around.pop() if around else _Command()
            command.is_led = False
            last_end = piece.end()
        elif kind == "ends":
            command = _Command()
        elif kind == "leads":
            command.is_led = True
        elif piece.start() == last_end and piece[0] != _OPENS_A_GROUP:
            # What stands right behind a bracket still belongs to the word in front of it.
            continue
        elif piece[0].startswith(_COMMENT):
            return False
        elif command.sets_by(piece[0]):
            return True
    return False


class _Command:
    """One command of a line, read word by word."""

    def __init__(self) -> None:
        #: The command when it is one that sets names, and "" until its first word is read.
        self._setter: str | None = ""
        self._takes_options = True
        self._is_value = False
        #: Whether the next word is what a redirection reads or writes.
        self.is_led = False

    def sets_by(self, word: str) -> bool:
        """Whether this next word is a name that is not written out."""
        if self.is_led:
            self.is_led = False
            return False
        if word == _OPENS_A_GROUP:
            self._setter = ""
            return False
        if self._setter is None:
            return False
        if self._setter == "":
            self._begin(word)
            return False
        if self._is_value:
            self._is_value = False
            return False
        if self._takes_options and word.startswith("-"):
            return self._sets_by_option(word)
        self._takes_options = False
        return self._sets_by_operand(word)

    def _begin(self, word: str) -> None:
        name = _QUOTING.sub("", word)
        if name in _BEFORE_A_COMMAND or _ASSIGNS.match(word) is not None:
            return
        self._setter = name if _SETS.fullmatch(name) is not None else None
        # The first operand of getopts says which options there are.
        self._is_value = name == _GETOPTS

    def _sets_by_option(self, word: str) -> bool:
        if word == _OPTIONS_END:
            self._takes_options = False
            return False
        if self._setter == _PRINTF:
            name = word.removeprefix(_PRINTS_INTO)
            self._setter = _PRINTS_INTO if not name else None
            self._takes_options = False
            return name != word and _is_computed(name)
        values = _OPTIONS_WITH_A_VALUE.get(self._setter or "", "")
        for at, letter in enumerate(word):
            if letter in values:
                self._is_value = at == len(word) - 1
                return False
            if _QUOTING.match(letter) is not None or _COMPUTED.match(letter) is not None:
                break
        return _COMPUTED.search(word) is not None

    def _sets_by_operand(self, word: str) -> bool:
        if self._setter == _LET:
            return any(_is_computed(part) for part in word.split(","))
        if self._setter == _PRINTF:
            self._setter = None
            return False
        if self._setter in (_PRINTS_INTO, _GETOPTS):
            self._setter = None
        return _is_computed(word)


def _is_computed(word: str) -> bool:
    return _COMPUTED.search(word) is not None and _WRITTEN_OUT.match(word) is None


__all__ = ["sets_a_computed_name"]
