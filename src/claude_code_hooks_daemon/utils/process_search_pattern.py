"""Which word of a ``pgrep`` or ``pkill`` command is the pattern it compares with processes.

The pattern is a regular expression matched against process names and command lines, so it
opens no file. The other words may: ``-F`` reads a file, and the value of ``-d`` is printed.
Only a command whose every word is accounted for has a pattern (GitHub #1181).
"""

from __future__ import annotations

import re
import signal
from collections.abc import Sequence
from typing import Final

PROCESS_SEARCH_HEADS: Final[frozenset[str]] = frozenset({"pgrep", "pkill"})

#: The options of procps-ng's pgrep(1), which pkill shares.
_SHORT_FLAGS: Final[frozenset[str]] = frozenset("alvwcfinoxLAeHm")
_SHORT_WITH_VALUE: Final[frozenset[str]] = frozenset("dgGOPstuUFrq")
_LONG_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--list-full",
        "--list-name",
        "--inverse",
        "--lightweight",
        "--count",
        "--full",
        "--ignore-case",
        "--newest",
        "--oldest",
        "--exact",
        "--logpidfile",
        "--ignore-ancestors",
        "--echo",
        "--require-handler",
        "--mrelease",
    }
)
_LONG_WITH_VALUE: Final[frozenset[str]] = frozenset(
    {
        "--delimiter",
        "--pgroup",
        "--group",
        "--older",
        "--parent",
        "--session",
        "--signal",
        "--terminal",
        "--euid",
        "--uid",
        "--pidfile",
        "--runstates",
        "--cgroup",
        "--ns",
        "--nslist",
        "--queue",
    }
)
_SIGNAL_PREFIX: Final = "SIG"
#: A signal given as an option of its own: ``-9``, ``-TERM``, ``-SIGTERM``.
_SIGNALS: Final[frozenset[str]] = frozenset(
    name for item in signal.Signals for name in (item.name, item.name.removeprefix(_SIGNAL_PREFIX))
)
_END_OF_OPTIONS: Final = "--"
_REDIRECTION: Final = re.compile(r"(?:\d*|&)(?:>>?|<)(?P<target>.*)")
#: What makes the value of an option word depend on the shell.
_COMPUTED: Final[frozenset[str]] = frozenset("'\"\\$`*?[{~")


def _option_length(word: str) -> int | None:
    """How many words the option ``word`` takes, itself included; None when it is not known."""
    if any(char in _COMPUTED for char in word.partition("=")[0]):
        return None
    if word.startswith("--"):
        name, equals, _value = word.partition("=")
        if name in _LONG_WITH_VALUE:
            return 1 if equals else 2
        return 1 if name in _LONG_FLAGS and not equals else None
    letters = word[1:]
    if letters.isdigit() or letters in _SIGNALS:
        return 1
    for position, letter in enumerate(letters, start=1):
        if letter in _SHORT_WITH_VALUE:
            return 1 if position < len(letters) else 2
        if letter not in _SHORT_FLAGS:
            return None
    return 1


def process_pattern_index(words: Sequence[str]) -> int | None:
    """The index of the pattern among the ``words`` behind ``pgrep`` or ``pkill``.

    Args:
        words: The words as written, quotes included.

    Returns:
        None when a word is not accounted for, or when there is not exactly one operand.
    """
    pattern: int | None = None
    options_ended = False
    index = 0
    while index < len(words):
        word = words[index]
        redirection = _REDIRECTION.fullmatch(word)
        if redirection is not None:
            index += 1 if redirection.group("target") else 2
            continue
        if not options_ended and word == _END_OF_OPTIONS:
            options_ended = True
        elif not options_ended and word.startswith("-") and word != "-":
            length = _option_length(word)
            if length is None:
                return None
            index += length
            continue
        elif pattern is not None or (word[:1] in _COMPUTED and word[:1] not in "'\""):
            return None
        else:
            pattern = index
        index += 1
    return pattern
