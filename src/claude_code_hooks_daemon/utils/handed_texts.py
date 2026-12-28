"""Which quoted texts of a shell script are only handed to a function of it (GitHub #1229).

``check 'a.*b'`` gives a text to a function the script writes out itself. Bash expands nothing
there, and what the function does with the text can reach a file only when one fits it.
:func:`handed_texts_blanked` takes such a text out of a script before the script is judged, when no
protected file fits it. The answer relaxes a guard, so each place is one the reader knows in full:

* the text stands whole in quotes, without a slash, a tilde or anything bash replaces;
* it is an argument of a call of a function that is written out once in the same script;
* nothing in the script changes the folder, except in brackets the call does not stand in.

Only a part of the text with a pattern letter in it is taken out; a name written in full stays.

The function may put something in front of the text or behind it, so a part fits when a name
holds what it matches. Known limits, which come with taking a text out at all: a protected
file that is made after the script was written is not seen, one made shortly before may be missed
until the caller's list of files is renewed, and what a function reads after it has rewritten its
text is not seen either. A text with a bracket behind one of ``?*+@!``
may be an extended pattern and stays, so some regular expressions do.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterator
from typing import Final

from claude_code_hooks_daemon.utils.assigned_variables import value_end

#: Whether a protected file may be named by a pattern without a slash.
Fits = Callable[[str], bool]

#: A blank, so that what stands on both sides does not become one name.
_BLANK: Final = " "
_LITERAL: Final = re.compile(r"'[^'/~$`\n]*'|\"[^\"/~$`\n]*\"")
_PATTERN: Final = re.compile(r"[*?\[]")
#: What a text is cut into when it is used without quotes, and when it is run.
_WORD: Final = re.compile(r"[^\s;|&<>]+")
_PART: Final = re.compile(r"[^\s;|&<>(){},=:\"']+")
_EXTENDED: Final = re.compile(r"[?*+@!]\(")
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
    r"|(?<![\w$./-])IFS\+?="
    r"(?!(?:[^\s;&|'\"]|'[^'\n]*'|\"[^\"\n]*\")*[ \t]+read(?![\w-]))"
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


def handed_texts_blanked(script: str, code: str, functions: Collection[str], fits: Fits) -> str:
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
    for start, end in _arguments(script, code, outside, functions):
        if _LITERAL.fullmatch(script, start, end) is None:
            continue
        text = script[start + 1 : end - 1]
        parts = [part for part in _PART.finditer(text) if _PATTERN.search(part.group())]
        words = {word for word in _WORD.findall(text) if _PATTERN.search(word)}
        words |= {part.group() for part in parts}
        asked |= words
        if len(asked) > MAX_WORDS:
            return script
        if _EXTENDED.search(text) is not None or any(
            _may_name_a_file(word, fits) for word in words
        ):
            continue
        for part in parts:
            at = start + 1 + part.start()
            out[at : at + len(part.group())] = _BLANK * len(part.group())
    return "".join(out)


def _may_name_a_file(word: str, fits: Fits) -> bool:
    return any(fits(f"*{form}*") for form in {word, word.replace(_BACKSLASH, "")})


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


__all__ = ["MAX_WORDS", "Fits", "handed_texts_blanked"]
