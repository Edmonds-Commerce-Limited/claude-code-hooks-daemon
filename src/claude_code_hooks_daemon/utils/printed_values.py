"""Which quoted values of a shell text are only printed or compared as strings (GitHub #842).

``greeting="* OK ready"`` names no file while the text only prints it. The same value given to
``eval``, to another command, or to an unquoted word is a command or a pathname. The answer
relaxes a guard, so the reader is closed by construction: a value is reported only when the
text assigns it in the one plain form the reader knows, and when every other place its name
appears in, comments and quoted text included, is a use the reader knows to be harmless. Text
that could reach a variable without naming it, or give ``echo`` another meaning, reports
nothing at all.

The caller must not ask about a part of a file: a use it cannot see may be harmful. It has
also ruled out a second shell in the text.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.operand_rereads import OperandRereads, names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    mask_quoted,
    substitution_inner_spans,
)

#: ``name='text'`` or ``name="text"`` as a whole command. Only a name with a small letter: one in
#: capitals may be in the environment already, and then every program the text starts sees it.
_ASSIGNMENT: Final = re.compile(
    r"(?:^|(?<=[\n;]))[ \t]*(?P<name>_*[A-Za-z][A-Za-z0-9_]*)="
    r"(?:'(?P<single>[^']*)'|\"(?P<double>[^\"$`\\]*)\")(?=[ \t]*(?:[\n;]|$))"
)
_NAME: Final = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]*")
_GLOB_CHARACTERS: Final = frozenset("*?[")

#: What reaches a variable without naming it, exports every one, sends all output away, reads
#: another file as part of this one, or may change what ``echo`` is.
_UNSEEN: Final = re.compile(
    r"\$\{!"
    r"|(?<![A-Za-z0-9_-])(?:declare|typeset|compgen|allexport|exec|source|alias|function|enable)\b"
    r"|(?:^|[\s;&|({'\"\\])\.['\"]?[ \t]"
    r"|\bset[ \t]+(?=[-+'\"$\\])"
    r"(?!-[b-zB-Z]+(?:[ \t]+(?:pipefail|errexit|nounset))?[ \t]*(?:[\n;&|]|$))"
    r"|\A#![^\n]*[ \t][+-][A-Za-z]*a"
    r"|(?:\becho|\bprintf|\[)[ \t]*\([ \t]*\)"
)
#: Stands for text that is not shown: ``compgen`` can list every variable.
_MORE_FOLLOWS: Final = "\ncompgen -v\n"
_TO_STDERR: Final = re.compile(r">&2|2>&1")
_COMMAND_ENDS: Final = re.compile(r"[\n;&|(){}`]")
_RESERVED: Final = re.compile(r"[ \t]*(?:(?:if|then|else|elif|while|until|do|!|time)[ \t]+)*")
_LINE_END: Final = re.compile(r"(?<!\\)\n|;")
_COMPOUND_END: Final = re.compile(r"(?:(?:^|(?<=[\s;&]))(?:done|fi|esac|\})(?![^\s;&|<>)])|\))")

_WORD: Final = (
    r"(?:'[^']*'|\"(?:[^\"$`\\]|\\.|\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\}|[0-9#?]))*\""
    r"|[A-Za-z0-9_%./:=,+@^-])+"
)
#: ``echo`` and ``printf`` with words that expand to themselves; ``printf -v`` assigns.
_PRINT: Final = re.compile(
    rf"(?:echo|printf(?![ \t]+['\"]*-))(?:[ \t]+(?:{_WORD}|>&2))*[ \t]*", re.DOTALL
)
_COMPARE: Final = rf"(?:-[nz][ \t]+{_WORD}|{_WORD}[ \t]+(?:==?|!=)[ \t]+{_WORD})"
_TEST: Final = re.compile(
    rf"(?:\[\[[ \t]+{_COMPARE}[ \t]+\]\]|\[[ \t]+{_COMPARE}[ \t]+\])[ \t]*", re.DOTALL
)
#: A longer command is not read: its uses are then not known to be harmless.
_LONGEST_COMMAND: Final = 4_000


def _writes_a_compound(masked: str) -> bool:
    """Whether a loop, an ``if``, a ``case``, a group or a subshell writes to a file."""
    for line in _LINE_END.split(_TO_STDERR.sub("    ", masked)):
        last = line.rfind(">")
        if last > 0 and _COMPOUND_END.search(line, 0, last) is not None:
            return True
    return False


class _Uses:
    """Says of each command of one text whether it only prints or compares its words."""

    def __init__(self, text: str, masked: str) -> None:
        self._text = text
        self._masked = _TO_STDERR.sub(lambda found: " " * len(found.group()), masked)
        self._whole = (0, len(text))
        self._rereads = OperandRereads(text, substitution_inner_spans(text))
        self._writes_a_compound = _writes_a_compound(masked)
        self._command = (-1, -1)
        self._harmless = False

    def is_harmless(self, at: int) -> bool:
        """Whether the use at ``at`` stands in a command that keeps it a string."""
        start, end = self._command
        if not start <= at < end:
            end_found = _COMMAND_ENDS.search(self._masked, at)
            end = end_found.start() if end_found is not None else len(self._text)
            start = max(self._masked.rfind(char, 0, at) for char in "\n;&|(){}`") + 1
            self._command = (start, end)
            self._harmless = end - start <= _LONGEST_COMMAND and self._judge(start, end)
        return self._harmless

    def _judge(self, start: int, end: int) -> bool:
        reserved = _RESERVED.match(self._text, start, end)
        begin = reserved.end() if reserved is not None else start
        if _TEST.fullmatch(self._text, begin, end) is not None:
            return True
        if _PRINT.fullmatch(self._text, begin, end) is None:
            return False
        piped = self._masked.startswith("|", end) and not self._masked.startswith("||", end)
        return (
            not piped
            and not self._writes_a_compound
            and self._rereads.never_reread(begin, self._whole, prints=True)
        )


def marked_as_a_part(text: str) -> str:
    """``text`` with a last line that makes :func:`printed_value_spans` report nothing.

    For a part of a file: the rest of the file may use a value in another way.
    """
    return text + _MORE_FOLLOWS


def printed_value_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of the text of each value that ``text`` only prints or compares.

    Only values with a glob character are looked at. Text the reader cannot place has none.
    """
    if _UNSEEN.search(text) is not None or names_earlier_text(text):
        return []
    scan = scan_heredocs(text)
    if scan.stopped_at is not None:
        return []
    shown = list(text)
    for heredoc in scan.heredocs:
        start, end = heredoc.body_start, heredoc.closer_end
        shown[start:end] = " " * (end - start)
    masked = mask_quoted("".join(shown), keep_double=False)

    values: dict[str, list[tuple[int, int]]] = {}
    assigned: set[int] = set()
    for found in _ASSIGNMENT.finditer(text):
        name = found.group("name")
        if name.upper() == name or not masked.startswith(name + "=", found.start("name")):
            continue
        group = "single" if found.group("single") is not None else "double"
        values.setdefault(name, []).append(found.span(group))
        assigned.add(found.start("name"))
    wanted = {
        name
        for name, spans in values.items()
        if any(not _GLOB_CHARACTERS.isdisjoint(text[start:end]) for start, end in spans)
    }
    if not wanted:
        return []

    try:
        uses = _Uses("".join(shown), masked)
    except UnplaceableSubstitutionError:
        return []
    used: set[str] = set()
    for mention in _NAME.finditer(text):
        name, at = mention.group(), mention.start()
        if name not in wanted or at in assigned:
            continue
        if text[at - 1 : at] in ("$", "{") and uses.is_harmless(at):
            used.add(name)
        else:
            wanted.discard(name)
    return sorted(span for name in wanted & used for span in values[name])
