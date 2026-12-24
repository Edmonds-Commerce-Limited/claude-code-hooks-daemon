"""Whether what a command prints is handed to another command (GitHub #1129).

``echo 'a*'`` names no file while its text is only shown. Inside ``{ ...; } | while read x``, or
in a function called as ``cat $(f)``, the text comes back as a word that bash expands. This module
finds the groups, loops, branches and functions around a command and answers for those; the caller
looks at the command's own pipe, at redirections and at substitutions.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

_Span = tuple[int, int]

_TOKEN: Final = re.compile(
    r"(?P<redirection>&>>?|[<>]&|>\||<>|>>|<<<|<<-?|[<>])"
    r"|(?P<operator>\n|;;&|;;|;&|&&|\|\||\|&|[;&|()])"
    r"|(?P<word>[^\s;&|()<>]+)"
)
_PIPES: Final = frozenset({"|", "|&"})
#: A line end after one of these does not end the command.
_GOES_ON_BELOW: Final = _PIPES | {"&&", "||"}
_OPENERS: Final = frozenset({"{", "(", "if", "while", "until", "for", "select", "case"})
_CLOSERS: Final[dict[str, frozenset[str]]] = {
    "}": frozenset({"{"}),
    "fi": frozenset({"if"}),
    "esac": frozenset({"case"}),
    "done": frozenset({"while", "until", "for", "select"}),
}
#: Openers whose next word is not a command.
_NAMES_FIRST: Final = frozenset({"for", "select", "case"})
_BEFORE_COMMAND: Final = frozenset({"then", "else", "elif", "do", "!", "time"})
_FUNCTION: Final = "function"
_COPROCESS: Final = "coproc"
_FUNCTION_NAME: Final = re.compile(r"[^\s;&|()<>$'\"`]+")


@dataclass
class _Compound:
    """A group, loop, branch or function body; the first one is the whole text."""

    opener: str
    #: Its output, or that of one around it in the same function, is handed on.
    handed_on: bool
    #: The function whose body it is in.
    function: str | None
    parent: int


class PrintedOutput:
    """Answers for the commands of one text, whose substitutions hold ``regions``."""

    def __init__(self, text: str, regions: Sequence[_Span], filters: Collection[str]) -> None:
        self._filters = filters
        outer = self._outermost(regions)
        self._tokens = self._read(self._without(text, outer))
        self._handed_on = self._hand_ons()
        self._compounds = [_Compound("", False, None, 0)]
        #: From each offset in ``_bounds`` on, the innermost compound is the one in ``_owners``.
        self._bounds = [0]
        self._owners = [0]
        self._functions: set[str] = set()
        #: Token index of each word that is no function's definition, with its compound.
        self._words: list[tuple[int, int]] = []
        self._find_compounds()
        self._inherit()
        self._reused = self._reused_functions(text, outer)

    def is_reused(self, at: int) -> bool:
        """Whether what the command at ``at`` prints reaches a command outside its compound."""
        compound = self._compounds[self._owners[bisect_right(self._bounds, at) - 1]]
        return compound.handed_on or compound.function in self._reused

    @staticmethod
    def _outermost(regions: Sequence[_Span]) -> list[_Span]:
        found: list[_Span] = []
        for start, end in sorted(regions, key=lambda span: (span[0], -span[1])):
            if not found or start >= found[-1][1]:
                found.append((start, end))
        return found

    @staticmethod
    def _without(text: str, regions: Sequence[_Span]) -> str:
        """``text`` with quoted text blanked and each substitution made one plain word."""
        shown = list(mask_quoted(text, keep_double=False))
        for start, end in regions:
            begin = (
                start - 2 if text[max(start - 2, 0) : start] in ("$(", "<(", ">(") else start - 1
            )
            begin, stop = max(begin, 0), min(end + 1, len(text))
            shown[begin:stop] = "x" * (stop - begin)
        return "".join(shown)

    @staticmethod
    def _read(masked: str) -> list[tuple[str, str, int]]:
        """``(kind, text, offset)`` of each token; a line end inside a pipeline is left out."""
        tokens: list[tuple[str, str, int]] = []
        for found in _TOKEN.finditer(masked):
            text = found.group()
            if text == "\n" and tokens and tokens[-1][1] in _GOES_ON_BELOW:
                continue
            tokens.append((str(found.lastgroup), text, found.start()))
        return tokens

    def _hand_ons(self) -> list[bool]:
        """For each token whether the pipeline it stands in leads on to more than a filter."""
        answers = [False] * (len(self._tokens) + 1)
        for index in range(len(self._tokens) - 1, -1, -1):
            kind, text, _ = self._tokens[index]
            if text in _PIPES:
                head = self._tokens[index + 1] if index + 1 < len(self._tokens) else None
                answers[index] = (
                    head is None
                    or head[0] != "word"
                    or head[1] not in self._filters
                    or answers[index + 1]
                )
            elif kind != "operator":
                answers[index] = answers[index + 1]
        return answers

    def _find_compounds(self) -> None:
        tokens = self._tokens
        open_now = [0]
        at_command = True
        function: str | None = None
        coprocess = False
        index = 0

        def enter(opener: str, at: int) -> None:
            nonlocal function, coprocess
            self._compounds.append(_Compound(opener, coprocess, function, open_now[-1]))
            open_now.append(len(self._compounds) - 1)
            self._bounds.append(at)
            self._owners.append(open_now[-1])
            function, coprocess = None, False

        def leave(openers: frozenset[str], end: int, after: int) -> None:
            closes = len(open_now) > 1 and self._compounds[open_now[-1]].opener in openers
            # The end of a compound that is not seen open closes something begun before the text.
            compound = open_now.pop() if closes else open_now[-1]
            self._compounds[compound].handed_on |= self._handed_on[after]
            self._bounds.append(end)
            self._owners.append(open_now[-1])

        while index < len(tokens):
            check_evaluation_deadline()
            kind, text, at = tokens[index]
            index += 1
            if kind == "redirection":
                index += index < len(tokens) and tokens[index][0] == "word"
                continue
            if kind == "operator":
                if text == "(":
                    enter("(", at)
                elif text == ")":
                    if self._compounds[open_now[-1]].opener == "(":
                        leave(frozenset({"("}), at, index)
                elif text != "\n":
                    function, coprocess = None, False
                at_command = True
                continue
            if at_command and text in _OPENERS:
                enter(text, at)
                at_command = text not in _NAMES_FIRST
                continue
            if at_command and text in _CLOSERS:
                leave(_CLOSERS[text], at, index)
                at_command = False
                continue
            if at_command and text in _BEFORE_COMMAND:
                continue
            if at_command and text == _COPROCESS:
                coprocess = True
                continue
            marks = [token[1] for token in tokens[index : index + 2]] == ["(", ")"]
            keyword = index > 1 and tokens[index - 2][1] == _FUNCTION
            if at_command and text == _FUNCTION and not marks:
                continue
            if at_command and (marks or keyword) and _FUNCTION_NAME.fullmatch(text) is not None:
                function = text
                self._functions.add(text)
                index += 2 if marks else 0
                continue
            self._words.append((index - 1, open_now[-1]))
            # `coproc NAME {`: the group may still follow.
            at_command = at_command and coprocess and tokens[index - 2][1] == _COPROCESS

    def _inherit(self) -> None:
        """Give each compound what holds for the one around it, up to the function's own body."""
        for compound in self._compounds[1:]:
            if compound.function is None:
                around = self._compounds[compound.parent]
                compound.function = around.function
                compound.handed_on |= around.handed_on

    def _reused_functions(self, text: str, regions: Sequence[_Span]) -> set[str]:
        """The functions whose output a command gets, called directly or by another function."""
        if not self._functions:
            return set()
        reused: set[str] = set()
        for start, end in regions:
            reused |= self._functions.intersection(_FUNCTION_NAME.findall(text[start:end]))
        called_in: dict[str, set[str]] = {}
        for index, at in self._words:
            name = self._tokens[index][1]
            if name not in self._functions:
                continue
            compound = self._compounds[at]
            if self._handed_on[index] or compound.handed_on:
                reused.add(name)
            elif compound.function is not None:
                called_in.setdefault(compound.function, set()).add(name)
        pending = list(reused)
        while pending:
            check_evaluation_deadline()
            for name in called_in.get(pending.pop(), ()):
                if name not in reused:
                    reused.add(name)
                    pending.append(name)
        return reused
