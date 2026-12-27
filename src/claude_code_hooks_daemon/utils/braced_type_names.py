"""Which type names with empty braces of a shell text are only printed (GitHub #1212).

``awk '{ print "pkg.Token{}" }' a.go > b.go`` and ``printf 'Token{}\\n' >> a.go`` write source code:
the name with its braces is a value of a type, and no program opens a file called that.
:func:`braced_names_blanked` takes such a name out of a text before the text is judged. The answer
relaxes a guard, so each place is one the reader knows in full:

* a string of the program an ``awk`` is given in single quotes, and a ``-v`` value for it. The
  program opens no file but one it names in a string right after ``>``, runs no command and
  changes no argument;
* a word of ``printf`` or ``echo`` that is one quoted text in which bash expands nothing.

Neither when the output goes on to another command, nor in a text where something gives the braces
or the printed words another meaning (``xargs``, ``find``, ``eval``, a function of that name).
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.operand_rereads import names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    resolve_shell_word,
    segment_command_word,
    shell_word_spans,
    split_unquoted_spans,
)

_BRACES: Final = "{}"
_BLANK: Final = "_"
_BRACED_NAME: Final = re.compile(r"(?<![\w.])[A-Za-z_][\w.]*\{\}")
_SEPARATORS: Final = ("&&", "||", ";", "|", "&", "\n")
_PIPE: Final = "|"
_EITHER: Final = "||"
_AWKS: Final = frozenset({"awk", "gawk", "mawk", "nawk"})
_PRINTERS: Final = frozenset({"printf", "echo"})
#: What takes ``{}`` for a place to fill in, runs a printed text, or renames these commands.
_CHANGES_THE_MEANING: Final = re.compile(
    r"(?<![\w-])(?:xargs|parallel|find|fd|eval|alias|coproc)(?![\w-])"
    r"|(?<![\w-])(?:[gmn]?awk|printf|echo)[ \t]*\([ \t]*\)|>\("
)
#: A pipe that takes what a whole group of commands prints.
_GROUP_IS_PIPED: Final = re.compile(r"(?:[})]|(?<![\w-])(?:done|fi|esac))[ \t]*\|(?!\|)")

_SINGLE_QUOTED: Final = re.compile(r"'[^']*'")
_ONE_LITERAL: Final = re.compile(r"'[^']*'|\"[^\"$`\\]*\"")
_SETS_A_VALUE: Final = re.compile(r"(?:-v)?[A-Za-z_]\w*=(?:'[^']*'|\"[^\"$`\\]*\")")
_VALUE_OPTION: Final = "-v"
_SEPARATOR_OPTION: Final = "-F"
_REDIRECTS: Final = ("<", ">")

_STRING: Final = re.compile(r"\"(?:[^\"\\\n]|\\[^\n])*\"")
_QUOTE: Final = '"'
#: What an awk program opens a file, runs a command or changes its arguments with, and a comment
#: or an ``@include``. Strings are out of the text by then.
_REACHES_OUT: Final = re.compile(
    r"\b(?:getline|system|ARGV|ARGC|ENVIRON|close)\b|(?<!\|)\|(?!\|)|[#@]"
)
#: ``>`` as a comparison with a number or with ``>=``.
_COMPARES: Final = re.compile(r">(?:=|[ \t]*-?[\d.]+(?![\w.\"]))")
_WRITES: Final = re.compile(r">>?[ \t]*")
_ENDS_A_STATEMENT: Final = re.compile(r"[ \t]*[;}\n']")


def braced_names_blanked(text: str) -> str:
    """``text`` with each braced type name that is only printed replaced, offsets kept."""
    if (
        _BRACES not in text
        or _CHANGES_THE_MEANING.search(text) is not None
        or _GROUP_IS_PIPED.search(text) is not None
        or names_earlier_text(text)
    ):
        return text
    out = list(text)
    for start, end in split_unquoted_spans(text, _SEPARATORS):
        segment = text[start:end]
        if _BRACES not in segment or _is_piped(text, end):
            continue
        command = segment_command_word(segment)
        if command in _AWKS:
            places = _awk_texts(segment)
        elif command in _PRINTERS:
            places = _printed_words(segment)
        else:
            continue
        for first, last in places:
            for name in _BRACED_NAME.finditer(segment[first:last]):
                at = start + first + name.start()
                out[at : at + len(name.group())] = _BLANK * len(name.group())
    return "".join(out)


def _is_piped(text: str, end: int) -> bool:
    return text.startswith(_PIPE, end) and not text.startswith(_EITHER, end)


def _printed_words(segment: str) -> list[tuple[int, int]]:
    """Each word of a ``printf`` or ``echo`` that is one literal text; none with ``printf -v``."""
    spans = shell_word_spans(segment)
    if any(segment.startswith(_VALUE_OPTION, start) for start, _ in spans):
        return []
    return [
        (start, end)
        for number, (start, end) in enumerate(spans)
        if _ONE_LITERAL.fullmatch(segment, start, end)
        and (number == 0 or not segment[slice(*spans[number - 1])].endswith(_REDIRECTS))
    ]


def _awk_texts(segment: str) -> list[tuple[int, int]]:
    """The ``-v`` values and the strings of an ``awk`` command; none if one could be a file."""
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    at = next(
        (
            number
            for number, word in enumerate(words)
            if (resolve_shell_word(word) or "").rpartition("/")[2] in _AWKS
        ),
        len(words),
    )
    places: list[tuple[int, int]] = []
    at += 1
    while at < len(words) and words[at].startswith("-"):
        if words[at] in (_VALUE_OPTION, _SEPARATOR_OPTION):
            at += 1
            if at == len(words):
                return []
            is_value = words[at - 1] == _VALUE_OPTION
        elif words[at].startswith((_VALUE_OPTION, _SEPARATOR_OPTION)):
            is_value = words[at].startswith(_VALUE_OPTION)
        else:
            return []
        if is_value and _SETS_A_VALUE.fullmatch(words[at]):
            places.append(spans[at])
        at += 1
    if at >= len(words) or _SINGLE_QUOTED.fullmatch(words[at]) is None:
        return []
    strings = _strings_of(words[at])
    if strings is None:
        return []
    start = spans[at][0]
    return places + [(start + first, start + last) for first, last in strings]


def _strings_of(program: str) -> list[tuple[int, int]] | None:
    """The strings of an awk program, or None if it may open a file that a value names."""
    strings = [found.span() for found in _STRING.finditer(program)]
    pieces: list[str] = []
    index = 0
    for start, end in strings:
        pieces += [program[index:start], _QUOTE * (end - start)]
        index = end
    code = "".join([*pieces, program[index:]])
    outside = _STRING.sub("", program)
    if _QUOTE in outside or _REACHES_OUT.search(code) is not None:
        return None
    ends = dict(strings)
    code = _COMPARES.sub(lambda found: " " * len(found.group()), code)
    for write in _WRITES.finditer(code):
        opens = write.end()
        closes = ends.get(opens)
        if closes is None or _BRACES in program[opens:closes]:
            return None
        if _ENDS_A_STATEMENT.match(code, closes) is None:
            return None
    return strings
