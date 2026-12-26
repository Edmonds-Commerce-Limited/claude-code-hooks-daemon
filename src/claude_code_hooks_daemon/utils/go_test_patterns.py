"""Which words of a ``go test`` command are patterns it compares with test names.

The value of ``-run``, ``-skip``, ``-bench`` and ``-list`` is a regular expression for the
names of tests, so it opens no file. Every other word may: ``-coverprofile`` names a file,
``-exec`` a program, and what follows ``-args`` goes to the test binary.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

GO_HEAD: Final[str] = "go"
_TEST: Final[str] = "test"
#: The directory ``go`` changes to first; only this option may stand before the subcommand.
_CHANGE_DIRECTORY: Final[str] = "-C"
_BINARY_ARGUMENTS: Final[str] = "-args"
_PATTERN_OPTIONS: Final[frozenset[str]] = frozenset(
    f"-{prefix}{name}" for prefix in ("", "test.") for name in ("run", "skip", "bench", "list")
)
_QUOTES: Final[str] = "'\""


def _one_dash(word: str) -> str:
    """``word`` with the first of two leading dashes left out, as Go reads an option."""
    return word[1:] if word.startswith("--") else word


def go_test_pattern_indexes(words: Sequence[str]) -> list[int]:
    """The indexes of the test name patterns among the ``words`` behind ``go``.

    Args:
        words: The words as written, quotes included. A pattern joined to its option by
            ``=`` is found as that whole word.
    """
    first = 0
    if words and words[0].partition("=")[0] == _CHANGE_DIRECTORY:
        first = 1 if "=" in words[0] else 2
    if first >= len(words) or words[first] != _TEST:
        return []
    found: list[int] = []
    index = first + 1
    while index < len(words):
        name, equals, _value = _one_dash(words[index].lstrip(_QUOTES)).partition("=")
        if name == _BINARY_ARGUMENTS:
            break
        if name in _PATTERN_OPTIONS:
            index += 0 if equals else 1
            if index < len(words):
                found.append(index)
        index += 1
    return found
