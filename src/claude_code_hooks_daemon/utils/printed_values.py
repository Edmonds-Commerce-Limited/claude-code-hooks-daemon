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
from bisect import bisect_right
from typing import Final

from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.operand_rereads import OperandRereads, names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    mask_quoted,
    substitution_inner_spans,
)

#: ``name='text'``, ``name=$'text'`` or ``name="text"`` as a whole command. Only a name with a
#: small letter: one in capitals may be in the environment already, and then every program the
#: text starts sees it.
_ASSIGNMENT: Final = re.compile(
    r"(?:^|(?<=[\n;])|(?<=&&))[ \t]*(?P<name>_*[A-Za-z][A-Za-z0-9_]*)="
    r"(?:'(?P<single>[^']*)'|\$'(?P<ansi>(?:[^'\\]|\\[\s\S])*)'"
    r"|\"(?P<double>[^\"$`\\]*\$?)\")(?=[ \t]*(?:[\n;]|&&|$))"
)
#: An interpreter line for a shell that may not know ``$'...'``: there ``\'`` closes the string.
_PLAIN_SHELL: Final = re.compile(r"\A#![^\n]*[/ \t](?:sh|dash|ash|busybox)\b")
_NAME: Final = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]*")
#: What stands in front of the name of a long option.
_LONG_OPTION: Final = re.compile(r"[ \t]--")
_GLOB_CHARACTERS: Final = frozenset("*?[")

#: What reaches a variable without naming it, exports every one, sends all output away, reads
#: another file as part of this one, or may change what ``echo`` is.
_UNSEEN: Final = re.compile(
    r"\$\{!"
    r"|(?<![A-Za-z0-9_-])(?:declare|typeset|compgen|allexport|exec|source|alias|function|enable"
    r"|expand_aliases|BASH_ALIASES)\b"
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

#: One quoted or bare word. A name ends only at its last letter: a text that does not match
#: would otherwise be tried with every shorter name (GitHub #1198).
_WORD: Final = (
    r"(?:'[^']*'|\"(?:[^\"$`\\]|\\.|\$(?:[A-Za-z_][A-Za-z0-9_]*(?![A-Za-z0-9_])"
    r"|\{[A-Za-z_][A-Za-z0-9_]*\}|[0-9#?]))*\""
    r"|[A-Za-z0-9_%./:=,+@^-])+"
)
#: A format written out in one piece that is no option: ``printf -v`` assigns.
_FORMAT: Final = (
    r"(?:'(?!-)[^']+'|\"(?!-)(?:[^\"$`\\]|\\.)+\"|[A-Za-z0-9_%./:=,+@^][A-Za-z0-9_%./:=,+@^-]*)"
    r"(?!\S)"
)
#: ``echo`` and ``printf`` with words that expand to themselves.
_PRINT: Final = re.compile(
    rf"(?:echo|printf[ \t]+{_FORMAT})(?:[ \t]+(?:{_WORD}|>&2))*[ \t]*", re.DOTALL
)
_LIST_OPENS: Final = re.compile(r"=\(")
_COMPARE: Final = rf"(?:-[nz][ \t]+{_WORD}|{_WORD}[ \t]+(?:==?|!=)[ \t]+{_WORD})"
_TEST: Final = re.compile(
    rf"(?:\[\[[ \t]+{_COMPARE}[ \t]+\]\]|\[[ \t]+{_COMPARE}[ \t]+\])[ \t]*", re.DOTALL
)
#: ``go test`` whose only words that may expand are test name patterns, which it compares with
#: the names of tests. What follows ``-args`` goes to the test binary, so it is not read.
_GO_PATTERN_OPTION: Final = r"--?(?:test\.)?(?:run|skip|bench|list)"
_GO_TEST: Final = re.compile(
    rf"(?:timeout[ \t]+[0-9]+[smh]?[ \t]+)?go[ \t]+test(?:[ \t]+(?:{_GO_PATTERN_OPTION}(?:=|[ \t]+){_WORD}"
    rf"|(?!{_GO_PATTERN_OPTION}[=\s]|--?args\b)[A-Za-z0-9_%./:=,+@^-]+|2>&1))*[ \t]*",
    re.DOTALL,
)
#: A word of a command that holds no variable.
_PLAIN: Final = r"(?:'[^']*'|\"[^\"$`\\]*\"|2>&1|2>/dev/null|[A-Za-z0-9_%./:=,+@^#-]+)(?!\S)"


def _options(text_option: str) -> str:
    """Words of a command of which only the value of ``text_option`` may hold a variable."""
    return (
        rf"(?:[ \t]+(?:{text_option}(?:=|[ \t]+){_WORD}(?!\S)"
        rf"|(?!{text_option}(?:[=\s]|$)){_PLAIN}))*[ \t]*"
    )


#: ``git commit`` and the ``gh`` commands that publish a text, which they take as written.
_MESSAGE: Final = re.compile(
    rf"git(?:[ \t]+-C[ \t]+{_WORD})?[ \t]+commit{_options('(?:-[aqs]*m|--message)')}"
    r"|gh[ \t]+(?:(?:issue|pr)[ \t]+(?:create|comment|edit|review)|release[ \t]+(?:create|edit))"
    rf"{_options('(?:-[btnR]|--(?:body|title|notes|repo))')}"
)
#: What reads its input as text and gives no part of it to another program.
_TEXT_READER: Final = re.compile(rf"(?:wc|grep|head|tail|cut|tr)(?:[ \t]+{_PLAIN})*[ \t]*")
#: One of these names may not be the program it seems to be.
_OTHER_PROGRAMS: Final = re.compile(
    r"\bPATH\b|\bhash\b|\b(?:git|gh|wc|grep|head|tail|cut|tr)[ \t]*\([ \t]*\)"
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


def _lists(masked: str) -> list[tuple[int, int]]:
    """``(start, end)`` of the items of each ``name=(...)``; one not read simply runs to the end."""
    lists: list[tuple[int, int]] = []
    end = 0
    for opens in _LIST_OPENS.finditer(masked):
        if opens.start() < end:
            continue
        closes = masked.find(")", opens.end())
        # A comment or an inner parenthesis may hold a `)` that closes no list.
        plain = closes >= 0 and not any(
            masked.find(char, opens.end(), closes) >= 0 for char in "#("
        )
        end = closes if plain else len(masked)
        lists.append((opens.end(), end))
    return lists


class _Uses:
    """Says of each command of one text whether it only prints or compares its words."""

    def __init__(self, text: str, masked: str) -> None:
        self._text = text
        self._masked = _TO_STDERR.sub(lambda found: " " * len(found.group()), masked)
        self._whole = (0, len(text))
        #: Every offset that ends a command, with one before the text and one after it.
        self._ends = [
            -1,
            *(found.start() for found in _COMMAND_ENDS.finditer(self._masked)),
            len(text),
        ]
        self._rereads = OperandRereads(text, substitution_inner_spans(text))
        self._writes_a_compound = _writes_a_compound(masked)
        self._usual_programs = _OTHER_PROGRAMS.search(text) is None
        self._command = (-1, -1)
        self._harmless = False

    def is_harmless(self, at: int) -> bool:
        """Whether the use at ``at`` stands in a command that keeps it a string."""
        start, end = self._command
        if not start <= at < end:
            check_evaluation_deadline()
            following = bisect_right(self._ends, at)
            end = self._ends[following]
            start = self._ends[following - 1] + 1
            self._command = (start, end)
            self._harmless = end - start <= _LONGEST_COMMAND and self._judge(start, end)
        return self._harmless

    def _judge(self, start: int, end: int) -> bool:
        reserved = _RESERVED.match(self._text, start, end)
        begin = reserved.end() if reserved is not None else start
        if _TEST.fullmatch(self._text, begin, end) is not None:
            return True
        if _GO_TEST.fullmatch(self._text, begin, end) is not None:
            return self._rereads.never_reread(begin, self._whole, prints=False)
        if _PRINT.fullmatch(self._text, begin, end) is None and not self._sends(begin, end):
            return False
        return (
            self._stays_text_when_piped(end)
            and not self._writes_a_compound
            and self._rereads.never_reread(begin, self._whole, prints=True)
        )

    def _sends(self, begin: int, end: int) -> bool:
        """Whether the command is one that takes its words as a message (GitHub #1107)."""
        return self._usual_programs and (_MESSAGE.fullmatch(self._text[begin:end]) is not None)

    def _stays_text_when_piped(self, end: int) -> bool:
        """Whether every command the output is piped on to reads it as text."""
        while self._masked.startswith("|", end) and not self._masked.startswith("||", end):
            start, end = end + 1, self._ends[bisect_right(self._ends, end)]
            reader = self._text[start:end].lstrip(" \t")
            if end - start > _LONGEST_COMMAND or not self._usual_programs:
                return False
            if _TEXT_READER.fullmatch(reader) is None and _MESSAGE.fullmatch(reader) is None:
                return False
        return True


def marked_as_a_part(text: str) -> str:
    """``text`` with a last line that makes :func:`printed_value_spans` report nothing.

    For a part of a file: the rest of the file may use a value in another way.
    """
    return text + _MORE_FOLLOWS


def printed_value_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of the text of each value that ``text`` only prints or compares.

    Only values with a glob character are looked at. Text the reader cannot place has none.
    """
    return sorted((start, end) for _, start, end in _printed_values(text))


def values_put_to_use(before: str, after: str) -> str:
    """The assignments whose value is only printed in ``before`` and used otherwise in ``after``.

    ``before`` and ``after`` are a file around an edit. A value that was let pass as printed text
    is judged again once an edit takes that reading away, wherever the edit is. A line added to
    the file by a Bash command is a known limit.
    """
    was = {(name, _quoted(before, start, end)) for name, start, end in _printed_values(before)}
    if not was:
        return ""
    still = {(name, _quoted(after, start, end)) for name, start, end in _printed_values(after)}
    return "".join(
        f"{name}={quoted}\n" for name, quoted in sorted(was - still) if f"{name}={quoted}" in after
    )


def _quoted(text: str, start: int, end: int) -> str:
    """The value at ``start`` to ``end`` with its quotes, and the ``$`` of ``$'...'``."""
    return text[start - 1 - text.endswith("$'", 0, start) : end + 1]


def _printed_values(text: str) -> list[tuple[str, int, int]]:
    """``(name, start, end)`` of each value that ``text`` only prints or compares."""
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
    lists = _lists(masked)
    list_starts = [start for start, _ in lists]
    for found in _ASSIGNMENT.finditer(text):
        name, at = found.group("name"), found.start("name")
        if name.upper() == name or not masked.startswith(name + "=", at):
            continue
        if text.endswith("\\\n", 0, found.start()):
            continue  # an argument of the command on the line before
        if "'" in (found.group("ansi") or "") and _PLAIN_SHELL.match(text) is not None:
            continue
        within = bisect_right(list_starts, at) - 1
        if within >= 0 and at < lists[within][1]:
            continue  # an item of a list
        values.setdefault(name, []).append(found.span(found.lastgroup or "double"))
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
        if _LONG_OPTION.fullmatch(text, max(at - 3, 0), at) is not None:
            continue  # `--body` names no variable, whatever the variable beside it is called
        if text[at - 1 : at] in ("$", "{") and uses.is_harmless(at):
            used.add(name)
        else:
            wanted.discard(name)
    return [(name, start, end) for name in wanted & used for start, end in values[name]]
