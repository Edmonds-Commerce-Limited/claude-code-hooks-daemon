"""What of a command an interpreter may be given as a program (GitHub #1160).

A rule for what a program does must not read text only: ``grep -n "glob('dem*')" python/`` holds
the same words and runs none of them. Every part of a command counts as program text except what
is known to be text:

- the words of a program that only searches or records text (``grep``, ``rg``, ``git``, ``gh``);
- the words of ``echo`` and ``printf``, unless something may run them: another program they are
  piped to, the words a substitution puts them in, or a file they are written to that the
  command uses;
- the body of a heredoc that only such readers get, on the same terms.

So a wrapper or an interpreter this module does not know stays judged. A substitution is a
command of its own, wherever it stands; what it prints is text where the words around it are
(``git commit -m "$(cat <<'E'``). The texts are given back as written, for a caller that
searches them. A command whose substitutions cannot be placed is given back whole.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, scan_heredocs
from claude_code_hooks_daemon.utils.request_memo import copy_list, request_memoised
from claude_code_hooks_daemon.utils.shell_segmentation import (
    DATA_SINKS,
    UnplaceableSubstitutionError,
    heredoc_consumers,
    iter_shell_words,
    segment_command_word,
    split_unquoted,
    substitution_inner_spans,
)

logger = logging.getLogger(__name__)

_STATEMENT_ENDS: Final = ("&&", "||", ";", "\n")
_PIPE: Final = ("|",)
#: Stands where a substitution was cut out, with its number: one word, and no file's name.
_CUT: Final = "\ue000{}\ue000"
_CUT_NUMBER: Final = re.compile("\ue000([0-9]{1,9})\ue000")

_SEARCHES_OR_RECORDS: Final = frozenset(
    {"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "git", "gh"}
)
#: The ways ``git`` runs a command it is given.
_GIT_RUNS: Final = re.compile(r"\b(?:bisect|foreach|filter-branch)\b|--exec|\balias\.")
_PRINTS: Final = frozenset({"echo", "printf"})
#: Commands that run neither their input nor a file they are given.
_RUNS_NOTHING: Final = (
    DATA_SINKS
    | _SEARCHES_OR_RECORDS
    | _PRINTS
    | {"ls", "rm", "chmod", "touch", "mkdir", "cd", "stat", "file", "black", "ruff", "mypy"}
)
_HANDED_ON: Final = ">("
#: The first stage of a pipeline that ends a group, whose earlier statements print into it too.
_GROUP_END: Final = re.compile(r"\A\s*(?:done|fi|esac)\b|[)}]\s*\Z")
_WRITTEN_FILE: Final = re.compile(r"(?:>>?|\btee(?:[ \t]+-a)?)[ \t]*(?P<file>[^\s;|&<>()]+)")
_PUNCTUATION: Final = "(){}'\""


@request_memoised(copy=copy_list)
def program_texts(command: str) -> list[str]:
    """Each text of ``command`` that is not known to be text alone."""
    texts = [command]
    try:
        texts = list(_Reader(command).texts())
    except UnplaceableSubstitutionError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a command whose substitutions cannot be placed is searched as a whole",
            level=logging.DEBUG,
        )
    return texts


def _names(word: str) -> set[str]:
    """The base name of ``word`` without its quotes, and that name without its ending."""
    base = word.strip(_PUNCTUATION).rsplit("/", 1)[-1].strip(_PUNCTUATION)
    return {base, base.rpartition(".")[0] or base} - {""}


def _read_as_text(stages: list[str]) -> bool:
    """Whether every one of the ``stages`` something is piped to only reads it."""
    return all(segment_command_word(stage) in _RUNS_NOTHING for stage in stages)


def _written_files(text: str) -> set[str]:
    return set().union(*(_names(match["file"]) for match in _WRITTEN_FILE.finditer(text)))


@dataclass
class _Open:
    """A command text being cut free of the substitutions in it: what is left up to ``index``."""

    index: int
    end: int
    pieces: list[str] = field(default_factory=list)


class _Reader:
    """The pipelines of one command, and which of its files and prints something may run."""

    def __init__(self, command: str) -> None:
        self._command = command
        self._heredocs = scan_heredocs(command).heredocs
        pieces: list[str] = []
        #: Where each heredoc's operator stands once the bodies are cut out.
        self._operators: list[int] = []
        index = cut = 0
        for heredoc in self._heredocs:
            self._operators.append(heredoc.operator.start - cut)
            if heredoc.body_start < index:
                continue
            pieces.append(command[index : heredoc.body_start])
            cut += heredoc.closer_end - heredoc.body_start
            index = heredoc.closer_end
        outer = "".join([*pieces, command[index:]])
        #: The substitutions, each after the one around it, numbered from 1; 0 is the command.
        self._inner = sorted(substitution_inner_spans(outer), key=lambda span: (span[0], -span[1]))
        #: Each pipeline as its stages, and the number of the text it stands in.
        self._pipelines = [
            (split_unquoted(statement, _PIPE), number)
            for number, text in enumerate(self._commands(outer))
            for statement in split_unquoted(text, _STATEMENT_ENDS)
        ]
        self._used: set[str] = set()
        #: Whether what a group or a redirection of the whole shell prints may be run.
        self._output_may_run = _HANDED_ON in outer
        for stages, _number in self._pipelines:
            if _GROUP_END.search(stages[0]) and not _read_as_text(stages[1:]):
                self._output_may_run = True
            for stage in stages:
                if segment_command_word(stage) in _RUNS_NOTHING:
                    continue
                for word in iter_shell_words(stage):
                    self._used |= _names(word or "")
        #: The numbers of the texts whose output nothing runs.
        self._prints_text = {0}
        for stages, number in self._pipelines:
            for stage in stages:
                if self._holds_text(stage, stages, number):
                    self._prints_text.update(int(cut[1]) for cut in _CUT_NUMBER.finditer(stage))

    def _commands(self, outer: str) -> Iterator[str]:
        """The command with its substitutions cut out, then each of them the same way."""
        whole = _Open(0, len(outer))
        read: list[_Open] = [whole]
        around: list[_Open] = [whole]
        for start, end in self._inner:
            while end > around[-1].end:
                around.pop()
            outside = around[-1]
            outside.pieces += [outer[outside.index : start], _CUT.format(len(read))]
            outside.index = end
            inside = _Open(start, end)
            read.append(inside)
            around.append(inside)
        for text in read:
            yield "".join([*text.pieces, outer[text.index : text.end]])

    def _holds_text(self, stage: str, stages: list[str], number: int) -> bool:
        """Whether the words of ``stage``, which stands in the text of that number, are only text."""
        head = segment_command_word(stage)
        if head in _SEARCHES_OR_RECORDS:
            return _GIT_RUNS.search(stage) is None
        return (
            head in _PRINTS
            and number in self._prints_text
            and not self._output_may_run
            and _read_as_text(stages[1:])
            and self._used.isdisjoint(_written_files(" | ".join(stages)))
        )

    def texts(self) -> Iterator[str]:
        for stages, number in self._pipelines:
            yield from (stage for stage in stages if not self._holds_text(stage, stages, number))
        if not self._heredocs:
            return
        consumers = heredoc_consumers(self._command, self._heredocs)
        for heredoc, operator, words in zip(
            self._heredocs, self._operators, consumers, strict=True
        ):
            if not self._is_text(heredoc, operator, words):
                yield self._command[heredoc.body_start : heredoc.closer_start]

    def _is_text(self, heredoc: Heredoc, operator: int, consumers: tuple[str | None, ...]) -> bool:
        """Whether only readers of text get the heredoc, and no file it is written to is used."""
        line_start = self._command.rfind("\n", 0, heredoc.operator.start) + 1
        opening = self._command[line_start : heredoc.body_start]
        return (
            all(word in _RUNS_NOTHING for word in consumers)
            and not self._output_may_run
            and self._number_at(operator) in self._prints_text
            and self._used.isdisjoint(_written_files(opening))
        )

    def _number_at(self, offset: int) -> int:
        """The number of the innermost text that holds ``offset``."""
        numbered = enumerate(self._inner, start=1)
        return max((n for n, (start, end) in numbered if start <= offset < end), default=0)
