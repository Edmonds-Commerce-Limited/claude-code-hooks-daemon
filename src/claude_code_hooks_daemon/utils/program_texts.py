"""The program texts a command gives to an interpreter (GitHub #1160).

A rule for what a program does must read programs only: ``grep -n "glob('dem*')" python/`` holds
the same words and runs none of them. A text is a program where an interpreter gets it with its
program option (``python3 -c``, ``ruby -e``), on its input (a heredoc, ``<<<``, a pipe from
``echo``), or as a file the command writes from a heredoc and then runs. A text another shell
gets is read as a command of its own.

A text is given back as written, with what follows it in its statement, so a caller searches it
and does not parse it. A command whose substitutions cannot be placed is given back whole.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Iterator
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    heredoc_consumers,
    iter_shell_words,
    resolve_shell_word,
    segment_command_word,
    split_unquoted,
    substitution_inner_spans,
)

logger = logging.getLogger(__name__)

_STATEMENT_ENDS: Final = ("&&", "||", ";", "\n")
_PIPE: Final = ("|",)
#: How many shells deep a text is read (``ssh h "bash -c '…'"``).
_DEPTH: Final = 3

#: Each interpreter with the option that gives it a program.
_PROGRAM_OPTIONS: Final = (
    (re.compile(r"(?:python|pypy)[\d.]*"), re.compile(r"-[A-Za-z]*c")),
    (re.compile(r"(?:ruby|perl)[\d.]*"), re.compile(r"-[A-Za-z]*[eE]")),
    (re.compile(r"(?:node|nodejs|bun|deno)[\d.]*"), re.compile(r"eval$|--eval|--print|-[ep]+")),
    (re.compile(r"php[\d.]*"), re.compile(r"-r")),
)
_SHELLS: Final = re.compile(
    r"(?:a|ba|da|k|mk|z|fi)?sh|eval|watch|ssh|su|xargs|parallel|flock|script|tmux|screen"
)
_READS_TEXT: Final = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack", "git", "gh"})
_PRINTS_TEXT: Final = frozenset({"echo", "printf"})
_INPUT_STRING: Final = "<<<"
_WRITTEN_FILE: Final = re.compile(r"(?:>>?|\btee(?:[ \t]+-a)?)[ \t]*(?P<file>[^\s;|&<>()]+)")
_QUOTES: Final = str.maketrans("", "", "'\"")


def program_texts(command: str) -> list[str]:
    """Each text of ``command`` some interpreter runs as a program."""
    texts = [command]
    try:
        texts = list(dict.fromkeys(_programs(command, _DEPTH)))
    except UnplaceableSubstitutionError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a command whose substitutions cannot be placed is searched as a whole",
            level=logging.DEBUG,
        )
    return texts


def _base(word: str) -> str:
    return word.translate(_QUOTES).rsplit("/", 1)[-1]


def _program_option(name: str) -> re.Pattern[str] | None:
    """The program option of the interpreter ``name``, or ``None`` for another command."""
    for interpreter, option in _PROGRAM_OPTIONS:
        if interpreter.fullmatch(name):
            return option
    return None


def _programs(command: str, depth: int) -> Iterator[str]:
    if depth == 0:
        return
    heredocs = scan_heredocs(command).heredocs
    pieces: list[str] = []
    index = 0
    for heredoc in heredocs:
        pieces.append(command[index : heredoc.body_start])
        index = max(index, heredoc.closer_end)
    outer = "".join([*pieces, command[index:]])
    texts = [outer, *(outer[start:end] for start, end in substitution_inner_spans(outer))]
    pipelines = [
        split_unquoted(statement, _PIPE)
        for text in texts
        for statement in split_unquoted(text, _STATEMENT_ENDS)
    ]
    for stages in pipelines:
        yield from _in_pipeline(stages, depth)
    if not heredocs:
        return
    run_files = _run_files(pipelines)
    for heredoc, consumers in zip(heredocs, heredoc_consumers(command, heredocs), strict=True):
        line_start = command.rfind("\n", 0, heredoc.operator.start) + 1
        opening = command[line_start : heredoc.body_start]
        written = {_base(match["file"]) for match in _WRITTEN_FILE.finditer(opening)}
        names = [name for name in consumers if name is not None]
        body = command[heredoc.body_start : heredoc.closer_start]
        if any(_program_option(name) for name in names) or written & run_files:
            yield body
        if any(_SHELLS.fullmatch(name) for name in names) or written & run_files:
            yield from _programs(body, depth - 1)


def _in_pipeline(stages: list[str], depth: int) -> Iterator[str]:
    """The programs in one pipeline's own words."""
    printed: list[str] = []
    for stage in stages:
        head = segment_command_word(stage)
        if head in _READS_TEXT:
            continue
        if head in _PRINTS_TEXT:
            printed.append(stage)
            continue
        words = [word for word in iter_shell_words(stage) if word is not None]
        bases = [_base(word) for word in words]
        for position, name in enumerate(bases):
            option = _program_option(name)
            if option is not None:
                yield from printed
                given = _after_option(words[position + 1 :], option)
                if given:
                    yield given
                break
        if any(_SHELLS.fullmatch(name) for name in bases):
            given_to_print = (word for text in printed for word in iter_shell_words(text))
            for word in (*words, *given_to_print):
                inner = None if word is None else resolve_shell_word(word)
                if inner is not None and any(char.isspace() for char in inner):
                    yield from _programs(inner, depth - 1)


def _after_option(words: list[str], option: re.Pattern[str]) -> str:
    """The words from the program option or an input string on, or nothing."""
    for index, word in enumerate(words):
        if option.match(word) or word.startswith(_INPUT_STRING):
            return " ".join(words[index:])
    return ""


def _run_files(pipelines: Iterable[list[str]]) -> frozenset[str]:
    """The base name of each file an interpreter or a shell is given, or that is itself run."""
    found: set[str] = set()
    for stage in (stage for stages in pipelines for stage in stages):
        words = [_base(word) for word in iter_shell_words(stage) if word is not None]
        head = segment_command_word(stage)
        if head is not None:
            found.add(head)
        if head not in _READS_TEXT and any(
            _program_option(name) or _SHELLS.fullmatch(name) for name in words
        ):
            found.update(words)
    return frozenset(found)
