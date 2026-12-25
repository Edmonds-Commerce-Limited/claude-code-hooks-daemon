"""The words of a command that say which files a search leaves out (GitHub #842).

``grep --exclude=NAME``, ``rg -g '!NAME'``, git's ``':!NAME'`` and ``find -not -name NAME`` name a
file in order not to read it. :func:`without_search_exclusions` masks such a word in place. What the
search still reaches is judged elsewhere (``recursive_search``), on the command as written.

Only a plain ``find`` expression counts: with ``-o``, a comma or a group beside a negated test, an
action may run for the very files the test names.
"""

from collections.abc import Iterator
from typing import Final

from claude_code_hooks_daemon.utils.command_evasion import git_subcommand_index
from claude_code_hooks_daemon.utils.operand_rereads import names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    segment_command_word,
    shell_word_spans,
    split_unquoted_spans,
)

_SEPARATORS: Final = ("&&", "||", ";", "|", "&", "\n")
_MASK: Final = "x"
_QUOTES: Final = "'\""
#: The shell computes a word holding one of these.
_COMPUTED: Final = frozenset("$`{<>")
_GREP: Final = frozenset({"grep", "egrep", "fgrep"})
_GREP_OPTIONS: Final = ("--exclude", "--exclude-dir")
_RG: Final = "rg"
_RG_LONG_OPTIONS: Final = ("--glob", "--iglob")
_RG_SHORT_OPTION: Final = "-g"
_RG_NEGATION: Final = "!"
_GIT: Final = "git"
_GIT_PATHSPECS: Final = (":!", ":^", ":(exclude)")
_FIND: Final = "find"
_FIND_NOT: Final = frozenset({"-not", "!", "\\!"})
_FIND_NAMES: Final = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename"})
_FIND_OR: Final = frozenset({"-o", "-or"})
_FIND_COMMA: Final = ","
_FIND_RUNS: Final = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_PRUNE: Final = "-prune"
_GROUPS: Final = "()"
_MARKERS: Final = ("--exclude", "!", ":^", ":(exclude)", "-not", _FIND_PRUNE)

_Span = tuple[int, int]


def without_search_exclusions(command: str) -> str:
    """``command`` with each word that only names what a search leaves out masked, offsets kept."""
    if not any(marker in command for marker in _MARKERS) or names_earlier_text(command):
        return command
    out = list(command)
    for start, end in split_unquoted_spans(command, _SEPARATORS):
        segment = command[start:end]
        for first, last in _exclusions(segment):
            if _COMPUTED.isdisjoint(segment[first:last]):
                out[start + first : start + last] = _MASK * (last - first)
    return "".join(out)


def _exclusions(segment: str) -> Iterator[_Span]:
    head = segment_command_word(segment)
    if head not in _GREP and head not in (_RG, _GIT, _FIND):
        return
    spans = shell_word_spans(segment)
    words = [segment[first:last] for first, last in spans]
    if head == _FIND:
        yield from _find_exclusions(words, spans)
    elif head == _GIT:
        yield from _git_exclusions(words, spans)
    elif head == _RG:
        yield from _option_values(words, spans, _RG_LONG_OPTIONS, _RG_SHORT_OPTION, _RG_NEGATION)
    else:
        yield from _option_values(words, spans, _GREP_OPTIONS, None, "")


def _option_values(
    words: list[str],
    spans: list[_Span],
    long_options: tuple[str, ...],
    short_option: str | None,
    begins: str,
) -> Iterator[_Span]:
    """The value of each option named that begins with ``begins``.

    Without a ``short_option`` only an attached value counts. In ``grep -e --exclude NAME`` and
    ``grep -- --exclude NAME`` the next word is a file grep opens; a word that begins with rg's
    exclamation mark names no protected file in either place.
    """
    for index, (word, (first, last)) in enumerate(zip(words, spans, strict=True)):
        name, equals, value = word.partition("=")
        if equals and name in long_options:
            span = (first + len(name) + 1, last)
        elif short_option is None:
            continue
        elif word in long_options or word == short_option:
            if index + 1 == len(words):
                return
            value, span = words[index + 1], spans[index + 1]
        elif word.startswith(short_option):
            value, span = word[len(short_option) :], (first + len(short_option), last)
        else:
            continue
        if value.lstrip(_QUOTES).startswith(begins):
            yield span


def _git_exclusions(words: list[str], spans: list[_Span]) -> Iterator[_Span]:
    git = next((i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] == _GIT), None)
    subcommand = None if git is None else git_subcommand_index(words, git)
    if subcommand is None:
        return
    for word, span in zip(words[subcommand + 1 :], spans[subcommand + 1 :], strict=True):
        if word.lstrip(_QUOTES).startswith(_GIT_PATHSPECS):
            yield span


def _find_exclusions(words: list[str], spans: list[_Span]) -> Iterator[_Span]:
    if any(word.strip("\\'\"") and word.strip("\\'\"") in _GROUPS for word in words):
        return
    either = any(word in _FIND_OR or word == _FIND_COMMA for word in words)
    for index in range(1, len(words) - 1):
        if words[index] in _FIND_RUNS:
            return  # The words that follow are the program's own.
        if words[index] not in _FIND_NAMES:
            continue
        negated = words[index - 1] in _FIND_NOT
        if negated:
            left_out = not either and words[index - 2] not in _FIND_NOT
        else:
            left_out = (
                words[index + 2 : index + 3] == [_FIND_PRUNE]
                and (words[index + 3 : index + 4] or [""])[0] in _FIND_OR
            )
        if left_out:
            yield spans[index + 1]
