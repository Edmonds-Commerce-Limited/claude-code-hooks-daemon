"""Whether the text of a command's operand can come back as a word of the script (GitHub #1125).

A quoted operand of ``echo``, ``awk`` or ``grep`` reaches the program as written, so a glob in it
names no file. That holds only while nothing reads the text again: what ``echo`` prints inside
``{ ...; } | while read x`` is a word of the loop. The answer relaxes a guard, so the text is
"never read again" only in the places listed here and "maybe" everywhere else.

The caller has looked at the operand's own pipe and at redirections. This module looks at what
stands around the command: groups, functions, compound commands, substitutions.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from typing import Final

from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

_Span = tuple[int, int]

#: A word that holds the last argument or the text of an earlier command, or any variable.
_EARLIER_TEXT: Final = re.compile(
    r"\$(?:_(?![A-Za-z0-9_])|\{_(?![A-Za-z0-9_])|\{!|\{?BASH_COMMAND)"
)
#: A coprocess, or a function whose body may be anything: its output goes to whoever asks.
_NAMED_BODY: Final = re.compile(r"\b(?:function|coproc)\b")
_FUNCTION: Final = re.compile(r"\([ \t]*\)")
_GROUP_EDGE: Final = re.compile(r"(?:^|(?<=[\s;&|()]))(?:(\{)(?=\s)|\}(?=[\s;&|<>)]|$))")
#: Text one pipe cannot reach across.
_LINE_END: Final = re.compile(r"(?<!\\)\n|;")
_COMPOUND_END: Final = re.compile(r"(?:^|(?<=[\s;&]))(?:done|fi|esac|\})(?![^\s;&|<>)])")
_SUBSHELL_OPENS: Final = re.compile(r"(?:^|[\s;&|(!])\(")


def names_earlier_text(text: str) -> bool:
    """Whether ``text`` has a variable bash itself fills with an earlier command's words."""
    return _EARLIER_TEXT.search(text) is not None


#: ``echo`` or ``printf`` as a whole command, with plain words, quotes and variables only.
_PRINTS: Final = re.compile(
    r"(?:(?<=[;\n])|(?<=&&)|\A)[ \t]*(?:echo|printf)[ \t][\w \t$'\".,:%/\\-]*(?=[;\n]|&&|\Z)"
)
#: What may hand printed text on: a pipe, a file, a group, a substitution, a loop or a branch.
_HANDS_ON: Final = re.compile(r"[|<>(){}`]|\b(?:do|then|else|eval|coproc|exec)\b")


def reads_earlier_text(text: str) -> bool:
    """Whether a variable of :func:`names_earlier_text` stands where its text may be read.

    It does not when ``echo`` or ``printf`` only prints it and nothing in ``text`` could hand
    that output on.
    """
    if not names_earlier_text(text):
        return False
    return _HANDS_ON.search(text) is not None or names_earlier_text(_PRINTS.sub("", text))


def _pipes_a_compound_on(masked: str) -> bool:
    """Whether the output of a loop, an ``if``, a ``case``, a group or a subshell is piped on."""
    has_subshell = _SUBSHELL_OPENS.search(masked) is not None
    for line in _LINE_END.split(masked.replace("||", "  ")):
        pipe = line.rfind("|")
        if pipe > 0 and (
            _COMPOUND_END.search(line, 0, pipe) is not None
            or (has_subshell and line.find(")", 0, pipe) >= 0)
        ):
            return True
    return False


def _has_a_function_without_braces(masked: str) -> bool:
    if _NAMED_BODY.search(masked) is not None:
        return True
    return any(
        not masked[found.end() : found.end() + 200].lstrip().startswith("{")
        for found in _FUNCTION.finditer(masked)
    )


def _outermost_groups(masked: str) -> list[_Span]:
    """Each ``{ ...; }`` that stands in no other; an open one runs to the end."""
    spans: list[_Span] = []
    depth = begin = 0
    for edge in _GROUP_EDGE.finditer(masked):
        if edge.group(1):
            begin = begin if depth else edge.start()
            depth += 1
        elif depth:
            depth -= 1
            if not depth:
                spans.append((begin, edge.end()))
    if depth:
        spans.append((begin, len(masked)))
    return spans


class OperandRereads:
    """Answers for the operands of one text, whose substitutions hold ``regions``."""

    def __init__(self, text: str, regions: Sequence[_Span]) -> None:
        self._whole = (0, len(text))
        masked = mask_quoted(text, keep_double=False)
        self._output_may_be_reread = _has_a_function_without_braces(masked) or _pipes_a_compound_on(
            masked
        )
        self._groups = [] if self._output_may_be_reread else _outermost_groups(masked)
        self._group_starts = [begin for begin, _ in self._groups]
        #: From each offset in ``_bounds`` on, the innermost region is the one in ``_owners``.
        self._bounds: list[int] = [0]
        self._owners: list[_Span] = [self._whole]
        open_regions = [self._whole]
        for region in [*sorted(regions, key=lambda span: (span[0], -span[1])), None]:
            while len(open_regions) > 1 and (region is None or open_regions[-1][1] <= region[0]):
                self._bounds.append(open_regions.pop()[1])
                self._owners.append(open_regions[-1])
            if region is not None:
                open_regions.append(region)
                self._bounds.append(region[0])
                self._owners.append(region)

    def never_reread(self, at: int, region: _Span, *, prints: bool) -> bool:
        """Whether the operand at ``at`` of a command in ``region`` stays text for good.

        ``region`` is where the command stands: a substitution, or the whole text. ``prints``
        says that its program prints the operand.
        """
        if self._owners[bisect_right(self._bounds, at) - 1] != region:
            return False  # A word of an inner command, which is read on its own.
        if not prints:
            return True
        if region != self._whole or self._output_may_be_reread:
            return False
        group = bisect_right(self._group_starts, at) - 1
        return group < 0 or at >= self._groups[group][1]
