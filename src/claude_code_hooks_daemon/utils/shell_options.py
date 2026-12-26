"""Where the options of a shell call (``bash -euo pipefail -c CODE``) hand it a command string.

One reader for every guard that looks into a ``-c`` body. A guard with a reader of its own
that stops at the value of ``-o`` misses the body behind the most common safe prelude.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

#: Long options that take the next word as their value.
_LONG_WITH_VALUE: Final[frozenset[str]] = frozenset({"--rcfile", "--init-file"})

#: Letters of a short cluster that each take one of the words after it as their value.
_LETTERS_WITH_VALUE: Final[frozenset[str]] = frozenset("oO")

#: Words that end the options.
_OPTIONS_END: Final[frozenset[str]] = frozenset({"-", "--"})

_LONG_PREFIX: Final[str] = "--"
_COMMAND_LETTER: Final[str] = "c"
_INPUT_LETTER: Final[str] = "s"
#: A script operand that is the shell's own input.
_INPUT_PATHS: Final[frozenset[str]] = frozenset({"/dev/stdin", "/proc/self/fd/0", "/dev/fd/0"})


def shell_code_position(words: Sequence[str | None]) -> int | None:
    """The index in ``words``, those after the shell's name, of the code it is handed.

    With ``c`` in any ``-`` or ``+`` cluster the code is the first word after ALL options, as bash reads
    it (``-c -x CODE``, ``-euoc pipefail CODE``). None for a script or stdin run, and where a
    word only the shell can resolve (None) stands before the ``c``.
    """
    position = 0
    takes_code = False
    while position < len(words):
        word = words[position]
        if word is None or not word.startswith(("-", "+")):
            break
        position += 1
        if word in _OPTIONS_END:
            break
        if word.startswith(_LONG_PREFIX):
            position += word in _LONG_WITH_VALUE
            continue
        takes_code = takes_code or _COMMAND_LETTER in word
        position += sum(letter in _LETTERS_WITH_VALUE for letter in word[1:])
    return position if takes_code and position < len(words) else None


def shell_runs_its_input(words: Sequence[str | None]) -> bool:
    """Whether a shell given ``words`` after its name runs the text it reads as input.

    It does with ``-s``, and without a command string or a script (``bash``, ``bash -x``,
    ``bash -``). False where a word only the shell can resolve (None) stands in the way.
    """
    if shell_code_position(words) is not None:
        return False
    position = 0
    while position < len(words):
        word = words[position]
        if word is None:
            return False
        if not word.startswith(("-", "+")):
            return word in _INPUT_PATHS
        position += 1
        if word in _OPTIONS_END:
            return position == len(words) or words[position] in _INPUT_PATHS
        if word.startswith(_LONG_PREFIX):
            position += word in _LONG_WITH_VALUE
            continue
        if word.startswith("-") and _INPUT_LETTER in word:
            return True
        position += sum(letter in _LETTERS_WITH_VALUE for letter in word[1:])
    return True
