"""Reading the expression of a ``find`` command.

A leaf module: it imports nothing from the daemon, so the secret-file matcher
and the search-reach reader (which sit on opposite sides of an import cycle) can
both use the one reader instead of each keeping a copy.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from typing import Final

_FIND: Final[str] = "find"
#: The `find` actions that run another command on what they find.
FIND_EXEC_ACTIONS: Final[frozenset[str]] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
#: The words that end such a command (`;` as the shell hands it over, or `+`).
FIND_EXEC_TERMINATORS: Final[frozenset[str]] = frozenset({";", "+"})
#: The `find` tests whose operand is a regular expression matched against the
#: whole path, never a path to open.
FIND_REGEX_TESTS: Final[frozenset[str]] = frozenset({"-regex", "-iregex"})
#: The `find` tests whose operand is a glob matched against a name, a path or a link's text.
FIND_NAME_TESTS: Final[frozenset[str]] = frozenset(
    {"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-lname", "-ilname"}
)
#: The `find` action that removes what it finds.
FIND_DELETE_ACTION: Final[str] = "-delete"


def find_exec_end(
    words: Sequence[str],
    start: int,
    terminators: frozenset[str] = FIND_EXEC_TERMINATORS,
) -> int | None:
    """Index of the terminator that ends the ``find`` action command starting at ``start``.

    ``start`` is the index of the first word after the ``-exec``-style action.
    None when no word from there on is a terminator (the command runs to the end).
    """
    return next((i for i in range(start, len(words)) if words[i] in terminators), None)


def find_regex_operand_indexes(
    words: Sequence[str], tests: frozenset[str] = FIND_REGEX_TESTS
) -> list[int]:
    """Indexes of the operands of ``tests``, the regular expressions by default, in a ``find``.

    ``words`` is the whole command, ``find`` first. Empty when it is not a
    ``find`` command, and also when it acts on what it finds: it runs another
    command (:data:`FIND_EXEC_ACTIONS`) or removes the files
    (:data:`FIND_DELETE_ACTION`). The expression then decides which files are
    touched, so its text is not inert.
    """
    if not words or words[0].rsplit("/", 1)[-1] != _FIND:
        return []
    if any(word in FIND_EXEC_ACTIONS or word == FIND_DELETE_ACTION for word in words):
        return []
    return [index + 1 for index, word in enumerate(words[:-1]) if word in tests]


#: A name glob that ``find`` and :mod:`fnmatch` read alike: no bracket, brace, escape or ``/``.
_PLAIN_NAME_GLOB: Final[re.Pattern[str]] = re.compile(r"[\w.*?+@%,~-]+")
_NAME_OF_FILE: Final[frozenset[str]] = frozenset({"-name", "-iname"})
_PRINTING: Final[frozenset[str]] = frozenset({"-print", "-print0"})
_WITH_VALUE: Final[frozenset[str]] = (FIND_NAME_TESTS - _NAME_OF_FILE) | frozenset(
    {
        "-type",
        "-xtype",
        "-maxdepth",
        "-mindepth",
        "-mtime",
        "-mmin",
        "-atime",
        "-amin",
        "-ctime",
        "-cmin",
        "-size",
        "-newer",
        "-user",
        "-group",
        "-perm",
        "-links",
        "-inum",
        "-regex",
        "-iregex",
        "-regextype",
    }
)
_ALONE: Final[frozenset[str]] = frozenset(
    {
        "-empty",
        "-xdev",
        "-mount",
        "-prune",
        "-depth",
        "-readable",
        "-writable",
        "-executable",
        "-true",
        "-noleaf",
    }
)


class _ListsMoreError(Exception):
    """The expression may list a file whatever its name, or is not understood."""


class _ExpressionReader:
    """One pass over a ``find`` expression, for :func:`find_listed_names`."""

    def __init__(self, words: Sequence[str]) -> None:
        self._words = words
        self._at = 0
        self._acts = self._holds_an_action(0, len(words))

    def _holds_an_action(self, start: int, end: int) -> bool:
        return any(
            word in _PRINTING or word in FIND_EXEC_ACTIONS for word in self._words[start:end]
        )

    def whole(self) -> tuple[str, ...] | None:
        names = self._either(outermost=True)
        if self._at != len(self._words):
            raise _ListsMoreError
        return names

    def _next(self) -> str:
        if self._at >= len(self._words):
            raise _ListsMoreError
        self._at += 1
        return self._words[self._at - 1]

    def _peek(self) -> str | None:
        return self._words[self._at] if self._at < len(self._words) else None

    def _either(self, *, outermost: bool) -> tuple[str, ...] | None:
        """The names of each ``-o`` branch together; None when one branch names none.

        An outermost branch with no action lists nothing once another branch has one.
        """
        found: dict[str, None] = {}
        named = True
        while True:
            start = self._at
            names = self._all()
            acts = self._holds_an_action(start, self._at)
            if acts or not (outermost and self._acts):
                named = named and names is not None
                found.update(dict.fromkeys(names or ()))
            if self._peek() not in ("-o", "-or"):
                return tuple(found) if named and found else None
            self._at += 1

    def _all(self) -> tuple[str, ...] | None:
        """The names the tests of one branch ask for: the first that asks for any."""
        names: tuple[str, ...] | None = None
        while (word := self._peek()) is not None and word not in ("-o", "-or", ")"):
            self._at += 1
            if word in ("-a", "-and"):
                continue
            asked = self._one(word, named=names is not None)
            names = names if names is not None else asked
        return names

    def _one(self, word: str, *, named: bool) -> tuple[str, ...] | None:
        if word == "(":
            start = self._at
            asked = self._either(outermost=False)
            if self._next() != ")":
                raise _ListsMoreError
            if not named and self._holds_an_action(start, self._at):
                # It lists by the names inside, which the tests after the group do not see.
                raise _ListsMoreError
            return asked
        if word in ("!", "-not"):
            self._one(self._next(), named=False)
            return None
        if word in _NAME_OF_FILE:
            glob = self._next()
            return (glob.lower(),) if _PLAIN_NAME_GLOB.fullmatch(glob) else None
        if word in _WITH_VALUE:
            self._next()
            return None
        if word in _ALONE:
            return None
        if not named:
            raise _ListsMoreError
        if word in FIND_EXEC_ACTIONS:
            end = find_exec_end(self._words, self._at)
            if end is None:
                raise _ListsMoreError
            self._at = end + 1
            return None
        if word in _PRINTING:
            return None
        raise _ListsMoreError


def find_listed_names(expression: Sequence[str]) -> tuple[str, ...] | None:
    """The name globs, in lower case, one of which every file ``expression`` lists matches.

    ``expression`` is what follows the starting points of a ``find``. None when a file may
    be listed, or handed to an ``-exec``, whatever its name, and when a part is not known.
    """
    names: tuple[str, ...] | None = None
    with contextlib.suppress(_ListsMoreError):
        names = _ExpressionReader(expression).whole()
    return names
