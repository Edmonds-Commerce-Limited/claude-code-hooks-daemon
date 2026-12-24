"""Which quoted parts of a shell script are only compared with text, so name no file (GitHub #737).

``grep -q 'err.*token' "$out"`` searches for its pattern and ``[[ $out == *"token"* ]]`` matches a
string: neither opens a file called that. :func:`text_blanked` takes such text out of a script
before the script is judged. The answer relaxes a guard, so each form is one the reader places in
full:

* the pattern of a ``grep``, ``egrep`` or ``fgrep`` command, quoted as one word in which bash
  expands nothing, where every option is known and what grep prints goes to no pipe. A ``grep``
  in a substitution is not looked at: its output is used again;
* a word after ``==`` or ``!=`` inside ``[[ ]]`` that begins or ends with an unquoted ``*``. A
  whole name (``[[ $file == name ]]``) picks a file out, so it stays judged.

:func:`unrunnable_text_spans` answers a smaller question: which quoted texts cannot be a command
some program runs, so that a ``*`` in one is no glob.

Known limit: a loop that tests each file's name with such a pattern and then reads the file
through its variable is not refused for the pattern.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from claude_code_hooks_daemon.utils.grep_option_grammar import grammar_for, parse_arguments
from claude_code_hooks_daemon.utils.operand_rereads import names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    resolve_shell_word,
    segment_command_word,
    shell_word_spans,
    split_unquoted_spans,
)
from claude_code_hooks_daemon.utils.string_pattern_spans import string_pattern_spans

_GREP: Final = "grep"
_SEARCHES: Final = frozenset({_GREP, "egrep", "fgrep"})
_SEPARATORS: Final = ("&&", "||", ";", "|", "&", "\n")
_PIPE: Final = "|"
_EITHER: Final = "||"
_PATTERN_OPTIONS: Final = frozenset({"-e", "--regexp"})
#: One quoted word bash passes on as it is written.
_LITERAL_WORD: Final = re.compile(r"'[^']*'|\"(?:[^\"$`\\]|\\[^\n])*\"")
#: What blanked text is replaced with; offsets and line numbers are kept.
_BLANK: Final = "_"
_COMPARISONS: Final = ("==", "!=")
_STAR: Final = "*"
#: What bash still computes inside double quotes.
_COMPUTED: Final = re.compile(r"[$`]")
#: Its first word names no command: the text begins with a pipe, or the word ends with a colon.
_NO_COMMAND: Final = re.compile(r"[ \t]*(?:\|(?!\|)|[A-Za-z_][\w.-]*:[ \t])")
#: What could begin another command further on.
_NEXT_COMMAND: Final = re.compile(r"[;&\n`]|\$\(|\|[ \t|&]|[<>]\(")


def text_blanked(script: str) -> str:
    """``script`` with the text it only compares replaced, each character by one stand-in."""
    if names_earlier_text(script):
        return script
    out = list(script)
    for start, end in (*_searched_for(script), *_matched(script)):
        out[start:end] = [char if char == "\n" else _BLANK for char in script[start:end]]
    return "".join(out)


def _searched_for(script: str) -> list[tuple[int, int]]:
    """The pattern of each plain ``grep`` command."""
    if _GREP not in script:
        return []
    found: list[tuple[int, int]] = []
    for start, end in split_unquoted_spans(script, _SEPARATORS):
        segment = script[start:end]
        piped_on = script.startswith(_PIPE, end) and not script.startswith(_EITHER, end)
        if piped_on or _GREP not in segment or segment_command_word(segment) not in _SEARCHES:
            continue
        found += [
            (start + first, start + last)
            for first, last in _patterns(segment)
            if _LITERAL_WORD.fullmatch(segment, first, last)
        ]
    return found


def _patterns(segment: str) -> list[tuple[int, int]]:
    """The words of ``segment`` its ``grep`` takes as a pattern; none when an option is unknown."""
    words = shell_word_spans(segment)
    texts = [resolve_shell_word(segment[first:last]) for first, last in words]
    after = next(
        (at for at, text in enumerate(texts, 1) if text and text.rsplit("/", 1)[-1] in _SEARCHES),
        len(texts),
    )
    # A word bash computes may be any option, so nothing after one is a pattern for certain.
    known = next((at for at, text in enumerate(texts) if text is None), len(texts))
    arguments = [text or _BLANK for text in texts[after:]]
    parsed = parse_arguments(grammar_for(_GREP), arguments)
    if parsed.uncertain:
        return []
    if parsed.pattern_supplied:
        chosen = [
            at
            for at in range(1, len(arguments))
            if arguments[at - 1] in _PATTERN_OPTIONS and at not in parsed.operands
        ]
    else:
        chosen = parsed.operands[:1]
    return [words[after + at] for at in chosen if after + at < known]


def _matched(script: str) -> list[tuple[int, int]]:
    """Each word a ``[[ ]]`` looks for somewhere inside a string."""
    return [
        (start, end)
        for start, end in string_pattern_spans(script)
        if script.startswith(_STAR, start) or script[start:end].endswith((f'"{_STAR}', f"'{_STAR}"))
        if script[max(0, start - _LONGEST_GAP) : start].rstrip(" \t").endswith(_COMPARISONS)
    ]


#: How far before a word its operator is looked for.
_LONGEST_GAP: Final = 20


def unrunnable_text_spans(command: str, quoted: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """The inside of each quoted text of ``command`` that no shell could run as a command.

    ``quoted`` are the offsets of the opening and closing quote of each.
    """
    return [
        (opened + 1, closed)
        for opened, closed in quoted
        if _is_unrunnable(command[opened + 1 : closed], double=command[opened] == '"')
    ]


def _is_unrunnable(text: str, *, double: bool) -> bool:
    opening = _NO_COMMAND.match(text)
    if opening is None or (double and _COMPUTED.search(text) is not None):
        return False
    return _NEXT_COMMAND.search(text, opening.end()) is None
