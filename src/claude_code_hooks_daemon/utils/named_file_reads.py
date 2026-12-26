"""One command segment read for the words that can name a file it reads.

A guard that keeps a file's content out of a session judges a command by the FILE IT
NAMES, not by its verb: a list of reading verbs is always one reader short. This module
answers, for one segment (one command of a pipeline or a list), which of its words are
read as files:

* every word, unless the real verb past its wrappers is on :data:`NO_CONTENT_VERBS` (it
  names a file without reading it) and its stdout goes nowhere a shell could run or read;
* never the target of an output redirect (a write);
* always the source of an input redirect (``<``, ``<>``), whatever the verb;
* never here-string or heredoc text, which is data unless the receiver executes it;
* never a shell body the caller judges as commands of its own (``judged_bodies``).

A segment whose words cannot be told apart (a substitution hides where one ends) is
returned as written, with no exemption: the caller judges all of it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.git_pathspec import is_exclusion
from claude_code_hooks_daemon.utils.shell_segmentation import (
    DATA_SINKS,
    iter_shell_words,
    resolve_shell_word,
)
from claude_code_hooks_daemon.utils.simple_commands import (
    TRANSPARENT_WRAPPERS,
    SimpleCommand,
    git_subcommand,
    simple_commands,
)

#: Verbs that name a file without printing its content. ``mv`` and ``git mv`` are absent: a
#: rename defeats a guard keyed on the name. A pipe, a substitution or a shell downstream
#: can still turn the NAME into a read (``echo FILE | xargs cat``), which is why the
#: exemption also needs a stdout that goes nowhere (``read_segment``'s ``output_escapes``)
#: or into programs that only filter text (:func:`only_filters_text`).
NO_CONTENT_VERBS: Final[frozenset[str]] = frozenset(
    {
        *("ls", "stat", "readlink", "test", "[", "[[", "echo", "printf"),
        *("mkdir", "touch", "rm", "rmdir", "cd"),
    }
)
#: Programs that treat their stdin as text: none opens or runs what a line of it names.
_TEXT_FILTERS: Final[frozenset[str]] = frozenset(
    {"cat", "cut", "egrep", "fgrep", "grep", "head", "nl", "rev", "sort", "tac", "tail", "tr"}
    | {"uniq", "wc"}
)
#: ``--files0-from`` reads the files stdin names, ``--compress-program`` runs a program;
#: GNU takes any shortened spelling of either.
_FILTER_OPTIONS_BEYOND_TEXT: Final[re.Pattern[str]] = re.compile(
    r"--(?:f(?:$|=|il)|fi(?:$|=)|co(?:$|=|m))"
)
_SUBSTITUTION_OPENERS: Final[tuple[str, ...]] = ("$(", "`", "<(", ">(")
#: ``git`` subcommands that name a path without printing it.
_NO_CONTENT_GIT_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"add", "rm"})
_GIT: Final[str] = "git"
_GIT_ADD: Final[str] = "add"
#: ``git add`` options that show hunks or open the file in an editor.
_INTERACTIVE_ADD_LONG: Final[frozenset[str]] = frozenset({"--patch", "--interactive", "--edit"})
_INTERACTIVE_ADD_SHORT: Final[frozenset[str]] = frozenset("pie")
#: Receivers that read a here-string as text; any other receiver may run it.
_TEXT_READERS: Final[frozenset[str]] = DATA_SINKS | frozenset({"read", "mapfile", "readarray"})
_PROCESS_SUBSTITUTION_OPENERS: Final[tuple[str, ...]] = ("<(", ">(")
_JOIN: Final[str] = " "
_OPTIONS_END: Final[str] = "--"

_FD: Final[str] = r"(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\})?"
_REDIRECT: Final[re.Pattern[str]] = re.compile(
    rf"^{_FD}(?P<op><<<|<<-?|<>|<&|<|>>|>\||>&|&>>|&>|>)"
)
_HERE_STRING: Final[str] = "<<<"
_INPUT_OPERATORS: Final[frozenset[str]] = frozenset({"<", "<>"})
_GLOB_CHARACTERS: Final[frozenset[str]] = frozenset("*?[")


@dataclass(frozen=True)
class Redirections:
    """The words of one segment, split by what each does.

    Attributes:
        command_words: Words that are not part of a redirection, as written.
        inputs: Targets of input redirects (``<``, ``<>``), as written: files that are read.
        here_strings: Words of here-strings (``<<<``), as written.
    """

    command_words: tuple[str, ...]
    inputs: tuple[str, ...]
    here_strings: tuple[str, ...]


@dataclass(frozen=True)
class SegmentReading:
    """What one segment reads by name.

    Attributes:
        judged: The text to look for file names in, as written ("" when it names none).
        spelled: ``judged`` with quotes and backslashes removed, where that is exact.
        interactive_add: The segment is ``git add -p``/``-i``/``-e``, which shows content.
        stdin_code: Here-string words a receiver that may run them is handed.
    """

    judged: str
    spelled: str
    interactive_add: bool = False
    stdin_code: tuple[str, ...] = ()


def split_redirections(words: Sequence[str]) -> Redirections:
    """``words`` split into command words, input sources and here-strings.

    Output targets, descriptor duplications (``2>&1``, ``<&3``) and heredoc delimiters name
    no file that is read, so they are dropped. A quoted operator is a plain word.
    """
    command: list[str] = []
    inputs: list[str] = []
    here_strings: list[str] = []
    iterator = iter(words)
    for word in iterator:
        match = _REDIRECT.match(word)
        if match is None:
            command.append(word)
            continue
        target = word[match.end() :] or next(iterator, "")
        operator = match.group("op")
        if operator == _HERE_STRING:
            here_strings.append(target)
        elif operator in _INPUT_OPERATORS:
            inputs.append(target)
    return Redirections(tuple(command), tuple(inputs), tuple(here_strings))


def read_segment(
    segment: str, *, output_escapes: bool, judged_bodies: Sequence[str] = ()
) -> SegmentReading:
    """What ``segment`` reads by name.

    Args:
        segment: One command of a pipeline or list, as written.
        output_escapes: The segment's stdout goes to a pipe, a command or process
            substitution, or a group that does: an allowlisted verb then still hands the NAME
            on (``echo FILE | xargs cat``), so it is judged like any other.
        judged_bodies: The shell code the segment runs (``bash -c CODE``) that the caller reads
            as commands of its own. A word that is exactly one of them names no file here; a
            word whose value is not certain stays judged.
    """
    words = list(iter_shell_words(segment))
    if None in words or any(opener in segment for opener in _PROCESS_SUBSTITUTION_OPENERS):
        return SegmentReading(judged=segment, spelled=segment)
    parts = split_redirections([word for word in words if word is not None])
    commands = simple_commands(_JOIN.join(parts.command_words), known_verbs=frozenset())
    exempt = len(commands) == 1 and not output_escapes and _names_without_reading(commands[0])
    command_words = _without_bodies(parts.command_words, judged_bodies)
    if len(commands) == 1 and commands[0].verb == _GIT:
        command_words = _without_exclusions(command_words)
    named = parts.inputs if exempt or not commands else (*command_words, *parts.inputs)
    stdin_code = parts.here_strings if commands and _may_run_stdin(commands) else ()
    return SegmentReading(
        judged=_JOIN.join(named),
        spelled=_JOIN.join(_spelling(word) for word in named),
        interactive_add=any(_is_interactive_add(command) for command in commands),
        stdin_code=stdin_code,
    )


def only_filters_text(segment: str) -> bool:
    """Whether ``segment``, a stage behind a pipe, does no more than filter its stdin as text.

    Its first word must be the program itself: a wrapper, a group, a loop or a variable in
    that place may do anything with the lines. Files named in its own words are the caller's
    to judge, as in any segment.
    """
    if any(opener in segment for opener in _SUBSTITUTION_OPENERS):
        return False
    words = list(iter_shell_words(segment))
    if not words or None in words:
        return False
    spelled = [_spelling(word) for word in words if word is not None]
    return spelled[0] in _TEXT_FILTERS and not any(
        _FILTER_OPTIONS_BEYOND_TEXT.match(word) for word in spelled[1:]
    )


def _without_bodies(words: tuple[str, ...], bodies: Sequence[str]) -> tuple[str, ...]:
    """``words`` without the word that spells each of ``bodies``, taken once per body."""
    left = list(bodies)
    kept: list[str] = []
    for word in words:
        value = resolve_shell_word(word) if left else None
        if value is not None and value in left:
            left.remove(value)
        else:
            kept.append(word)
    return tuple(kept)


_GREP: Final[str] = "grep"
_PATTERN_FILE_OPTION: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z]*f|--fi")


def _without_exclusions(words: tuple[str, ...]) -> tuple[str, ...]:
    """A git command's ``words`` less the pathspecs that leave files out.

    They stand behind ``--``. ``git grep`` takes them without it as well, unless an option
    reads its patterns from a file: that word names the file.
    """
    if _OPTIONS_END in words:
        end = words.index(_OPTIONS_END) + 1
    elif _GREP in words and not any(_PATTERN_FILE_OPTION.match(word) for word in words):
        end = words.index(_GREP) + 1
    else:
        return words
    named = (word for word in words[end:] if not is_exclusion(resolve_shell_word(word) or word))
    return (*words[:end], *named)


def _names_without_reading(command: SimpleCommand) -> bool:
    """Whether the real verb of ``command`` only names the files it is given."""
    if command.verb in TRANSPARENT_WRAPPERS:
        return False
    if command.verb == _GIT:
        return git_subcommand(command) in _NO_CONTENT_GIT_SUBCOMMANDS
    return command.verb in NO_CONTENT_VERBS


def _may_run_stdin(commands: list[SimpleCommand]) -> bool:
    return any(command.verb not in _TEXT_READERS for command in commands)


def _is_interactive_add(command: SimpleCommand) -> bool:
    """``git add`` with ``-p``/``--patch``, ``-i``/``--interactive`` or ``-e``/``--edit``."""
    if command.verb != _GIT or git_subcommand(command) != _GIT_ADD:
        return False
    after_add = command.operands[command.operands.index(_GIT_ADD) + 1 :]
    for operand in after_add:
        if operand == _OPTIONS_END:
            return False
        if operand in _INTERACTIVE_ADD_LONG:
            return True
        if operand.startswith("-") and not operand.startswith("--"):
            if _INTERACTIVE_ADD_SHORT.intersection(operand[1:]):
                return True
    return False


def _spelling(word: str) -> str:
    """``word`` after quote and backslash removal, or as written where that is not exact.

    A word that is a glob once unquoted stays as written, so a quoted ``'*'`` is not read
    as a pattern.
    """
    resolved = resolve_shell_word(word)
    if resolved is None or _GLOB_CHARACTERS.intersection(resolved):
        return word
    return resolved
