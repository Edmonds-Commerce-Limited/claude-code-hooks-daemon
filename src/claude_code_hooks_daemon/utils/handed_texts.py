"""Which quoted texts of a shell script are only handed to a function of it (GitHub #1229).

``check 'a.*b'`` gives a text to a function the script writes out itself. Bash expands nothing
there, and what the function does with the text can reach a file only when one fits it.
:func:`handed_texts_blanked` takes such a text out of a script before the script is judged, when no
protected file fits it. The answer relaxes a guard, so each place is one the reader knows in full:

* the text stands whole in quotes, without a slash, a tilde or anything bash replaces;
* it is an argument of a call of a function that is written out once in the same script;
* nothing in the script changes the folder, except in brackets the call does not stand in;
* without its pattern letters no part of the text is a protected name, since the function may
  read in another place, where nobody here knows the files.

Only a part of the text with a pattern letter in it is taken out; a name written in full stays.

The function may put something in front of the text or behind it, so a part fits when a name
holds what it matches. Known limits, which come with taking a text out at all: a protected
file that is made after the script was written is not seen, one made shortly before may be missed
until the caller's list of files is renewed, and what a function reads after it has rewritten its
text, outside of the project or on another machine is not seen either. A text with a bracket
behind one of ``?*+@!`` may be an extended pattern and stays, so some regular expressions do.
"""

from __future__ import annotations

import re
import string
from collections.abc import Callable, Collection, Iterator
from functools import cache
from itertools import chain, product
from math import prod
from typing import Final

from claude_code_hooks_daemon.utils.assigned_variables import value_end

#: Whether a protected file may be named by a pattern without a slash.
Fits = Callable[[str], bool]
#: Whether a name is one of a protected file, whether that file is there or not.
IsProtected = Callable[[str], bool]

#: A blank, so that what stands on both sides does not become one name.
_BLANK: Final = " "
_LITERAL: Final = re.compile(r"'[^'/~$`\n]*'|\"[^\"/~$`\n]*\"")
_PATTERN: Final = re.compile(r"[*?\[]")
#: What a text is cut into when it is used without quotes, and when it is run.
_WORD: Final = re.compile(r"[^\s;|&<>]+")
_PART: Final = re.compile(r"[^\s;|&<>(){},=:\"']+")
_EXTENDED: Final = re.compile(r"[?*+@!]\(")
_PATTERN_LETTERS: Final = re.compile(r"[]*?\[\\]")
#: What a pattern letter may stand for in a name: nothing, or one letter.
_STANDS_FOR: Final = ("", "x")
_GROUP: Final = re.compile(r"\[[^\[\]]+\]")
_RANGE: Final = re.compile(r"(?P<first>.)-(?P<last>.)|.", re.DOTALL)
#: A group inside of a group, such as ``[:alpha:]``.
_CLASS: Final = re.compile(r"\[([:.=])[^\[\]]+\1\]")
_NAME_LETTERS: Final = frozenset(string.ascii_letters + string.digits + "._-")
#: A text that could stand for more names than this is not looked at: it stays.
MAX_NAMES: Final = 256
#: The same for all texts of a script: with more names than this the script is left as it is.
MAX_NAMES_IN_ALL: Final = 1024
#: A text with a longer word stays: a bracket that is never closed is looked for to the end of
#: its word, so many of them would cost the square of its length.
MAX_LETTERS: Final = 256
_BACKSLASH: Final = "\\"
_CASE: Final = re.compile(r"(?<![\w-])case(?![\w-])")
_ONLY_SETS_OPTIONS: Final = re.compile(
    r"(?<![\w$./-])set(?:[ \t]+[-+][A-Za-z]+(?:(?<=o)[ \t]+[a-z]+)?)+[ \t]*(?=[;&|)\n]|\Z)"
)
#: What changes the folder, how a pattern is read, or what a name stands for.
_CHANGES_THE_MEANING: Final = re.compile(
    r"(?<![\w$./-])(?:cd|pushd|popd|eval|source|set|shopt|alias)(?![\w./=-])"
    r"|(?:\A|[\s;&|({])\.\s"
    # In front of a read it holds for that read alone.
    # Only the first one of a word sets it, so each word is read once.
    r"|(?<![\w$./-])IFS\+?="
    r"(?:(?<=[^\s;&|(]IFS=)|(?<=[^\s;&|(]IFS\+=)"
    r"|(?!(?:[^\s;&|('\"]|'[^'\n]*'|\"[^\"\n]*\")*[ \t]+read(?![\w-])))"
)
#: The same for a command that needs a second word for it.
_CHANGES_WITH: Final = (
    (re.compile(r"(?<![\w$./-])trap[ \t]"), re.compile(r"\b(?:DEBUG|RETURN|ERR)\b")),
    (re.compile(r"(?<![\w$./-])read\b"), re.compile(r"\sIFS\b")),
)
_BETWEEN_COMMANDS: Final = re.compile(r"[;&|]|(?<!\\)\n")
#: More patterns than this in one script are not asked for: the script is judged as it stands.
MAX_WORDS: Final = 64
_BEFORE_A_CALL: Final = (
    r"(?:\A|(?<!\\)\n|[;&|({]|(?<![\w$./-])(?:if|then|elif|else|do|while|until|time)\s|!\s)"
)
_COMMAND_END: Final = re.compile(r"[;&|()<>#]|(?<!\\)\n")


def handed_texts_blanked(
    script: str, code: str, functions: Collection[str], fits: Fits, is_protected: IsProtected
) -> str:
    """``script`` with each such text replaced, offsets kept.

    ``code`` is ``script`` with quoted text and here-documents blanked, of the same length, and
    ``functions`` are the names it defines once and in full.
    """
    if not functions or len(code) != len(script) or _PATTERN.search(script) is None:
        return script
    outside = code if _CASE.search(code) is not None else _brackets_blanked(code)
    if _changes_the_meaning(_ONLY_SETS_OPTIONS.sub(_as_blanks, outside)):
        return script
    out = list(script)
    asked: set[str] = set()
    names = 0
    # A script may hand on the same text many times.
    fits, is_protected = cache(fits), cache(is_protected)
    for start, end in _arguments(script, code, outside, functions):
        if _LITERAL.fullmatch(script, start, end) is None:
            continue
        text = script[start + 1 : end - 1]
        parts = [part for part in _PART.finditer(text) if _PATTERN.search(part.group())]
        words = {word for word in _WORD.findall(text) if _PATTERN.search(word)}
        words |= {part.group() for part in parts}
        words |= {word for word in text.split() if _PATTERN.search(word)}
        names += sum(_how_many_names(word) for word in words - asked)
        asked |= words
        if len(asked) > MAX_WORDS or names > MAX_NAMES_IN_ALL:
            return script
        if (
            any(_how_many_names(word) == 0 for word in words)
            or _EXTENDED.search(text) is not None
            or _CLASS.search(text) is not None
            or any(_names_one_by_itself(word, is_protected) for word in words)
            or any(_may_name_a_file(word, fits) for word in words)
        ):
            continue
        for part in parts:
            at = start + 1 + part.start()
            out[at : at + len(part.group())] = _BLANK * len(part.group())
    return "".join(out)


def _may_name_a_file(word: str, fits: Fits) -> bool:
    return any(fits(f"*{form}*") for form in {word, word.replace(_BACKSLASH, "")})


def _how_many_names(word: str) -> int:
    """How many names are asked for a word; none for one that stays without being asked."""
    if len(word) > MAX_LETTERS:
        return 0
    groups = (len(_letters_of(found.group())) for found in _GROUP.finditer(word))
    names = prod(groups, start=len(_STANDS_FOR))
    return names if names <= MAX_NAMES else 0


def _names_one_by_itself(word: str, is_protected: IsProtected) -> bool:
    """Whether a protected name is left when something stands in for the pattern letters.

    A bracket group stands for each letter it holds, or for nothing.
    """
    groups = [_letters_of(found.group()) for found in _GROUP.finditer(word)]
    between = _GROUP.split(word)
    for chosen in product(*groups):
        filled = "".join(chain.from_iterable(zip(between, (*chosen, ""), strict=True)))
        if any(is_protected(_PATTERN_LETTERS.sub(letter, filled)) for letter in _STANDS_FOR):
            return True
    return False


def _letters_of(group: str) -> frozenset[str]:
    held = group[1:-1]
    is_negated = len(held) > 1 and held[0] in "!^"
    letters: set[str] = set()
    for found in _RANGE.finditer(held[1:] if is_negated else held):
        first, last = found.group("first", "last")
        if first is None:
            letters.add(found.group())
        else:
            letters.update(map(chr, range(ord(first), ord(last) + 1)[: MAX_NAMES + 1]))
    return (_NAME_LETTERS - letters if is_negated else frozenset(letters)) | {""}


def _changes_the_meaning(code: str) -> bool:
    if _CHANGES_THE_MEANING.search(code) is not None:
        return True
    for command in _BETWEEN_COMMANDS.split(code):
        for name, word in _CHANGES_WITH:
            found = name.search(command)
            if found is not None and word.search(command, found.end()) is not None:
                return True
    return False


def _as_blanks(found: re.Match[str]) -> str:
    return " " * len(found.group())


def _brackets_blanked(code: str) -> str:
    """``code`` without what stands in round brackets, which runs in a shell of its own.

    Not for a text with a ``case``, whose arms end in a bracket that nothing opened.
    """
    out = list(code)
    depth = 0
    for at, char in enumerate(code):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif depth > 0 and char != "\n":
            out[at] = " "
    return "".join(out)


def _arguments(
    script: str, code: str, outside: str, functions: Collection[str]
) -> Iterator[tuple[int, int]]:
    """Where each argument of a call of one of ``functions`` begins and ends."""
    names = "|".join(map(re.escape, sorted(functions)))
    calls = re.compile(rf"{_BEFORE_A_CALL}[ \t]*(?P<name>{names})(?=[ \t])(?![ \t]*\()")
    for call in calls.finditer(outside):
        at = call.end("name")
        found = _COMMAND_END.search(code, at)
        end = len(code) if found is None else found.start()
        while True:
            while at < end and code[at] in " \t\\\n":
                at += 1
            if at >= end:
                break
            behind = value_end(script, at)
            if behind <= at or behind > end:
                break
            yield at, behind
            at = behind


__all__ = [
    "MAX_LETTERS",
    "MAX_NAMES",
    "MAX_NAMES_IN_ALL",
    "MAX_WORDS",
    "Fits",
    "IsProtected",
    "handed_texts_blanked",
]
