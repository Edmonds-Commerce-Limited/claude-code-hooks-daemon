"""Spellings of the words a Bash command builds from its own literal variables.

GitHub #484: ``x=<first part>; y=<rest>; cat $x$y`` reads a file no single word
of the command spells, because each assignment holds only part of the name.
:func:`assigned_variable_views` finds each word built from ``$NAME`` /
``${NAME}`` references to variables the command itself assigns a plain
literal, spells the word with those values, and returns a copy of the command
with the word replaced for each spelling the caller's ``keep`` test accepts.

Every literal assignment counts, wherever it sits: the reading never decides
which one bash would have used, so a name assigned twice yields a spelling per
value. ``NAME=value``, ``NAME+=value`` (appended to the name's latest value),
``printf -v NAME value`` (a value with no format directive) and the default
word of ``${NAME:-word}`` / ``${NAME:=word}`` are read. A value that is not
a plain literal (a substitution, a glob, whitespace) is not substituted: the
command is still judged as written.

Every word is first spelled with each name's latest value before it, as
straight-line bash would spell it; that spelling is linear and outside every
budget, so no padding can crowd it out. The other values are best-effort and
bounded, and the reading never fails. A word whose distinct names give at most
:data:`MAX_WORD_SPELLINGS` combinations is spelled in full; past that, each
reference and each adjacent pair of references is spelled on its own with the
literal text around it, which is polynomial in the values. At most
:data:`MAX_SPELLINGS` spellings are made per command. Reaching a bound only
stops spelling; it never denies, so a counter assigned many times is ordinary.
"""

import bisect
import itertools
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.shell_expansion import normalise_word

#: Combinations of values above which a word is spelled a reference or a pair at a time.
MAX_WORD_SPELLINGS: Final[int] = 16

#: Spellings made for one command; past it no further word is spelled.
MAX_SPELLINGS: Final[int] = 4096

_NAME: Final[str] = r"[A-Za-z_][A-Za-z0-9_]*"

#: A value substituted into the command: no quoting, expansion, glob or blank.
_PLAIN: Final[str] = r"[A-Za-z0-9._/~+@%,:=-]*"
_PLAIN_VALUE_RE: Final[re.Pattern[str]] = re.compile(_PLAIN)

#: ``NAME=`` or ``NAME+=`` at the start of a shell word.
_ASSIGNMENT_RE: Final[re.Pattern[str]] = re.compile(rf"(?:^|(?<=[\s;&|(\x60]))({_NAME})(\+?)=")

#: ``printf -v NAME `` at the start of a command; the value word follows.
_PRINTF_V_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:^|(?<=[\s;&|(\x60]))printf[ \t]+-v[ \t]*({_NAME})[ \t]+"
)

#: ``$NAME``, ``${NAME}`` or ``${NAME:-word}`` / ``${NAME:=word}`` with a plain word.
_REFERENCE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\$(?:\{{({_NAME})(?::?[-=]({_PLAIN}))?\}}|({_NAME}))"
)

#: What ends an unquoted shell word.
_WORD_END_CHARS: Final[frozenset[str]] = frozenset(" \t\n;&|()<>")

#: What a spelled word does not run across: a word end, a quote or another expansion.
_WORD_STOP_CHARS: Final[frozenset[str]] = _WORD_END_CHARS | frozenset("'\"\x60$")


@dataclass(frozen=True)
class _Reference:
    """One expansion bash would perform, with the values it may take."""

    start: int
    end: int
    name: str
    values: tuple[str, ...]
    latest: str | None


def _quoted_end(command: str, start: int, quote: str) -> int:
    """The index after the ``quote`` closing the span opened at ``start``, or the end."""
    i = start + 1
    while i < len(command):
        if command[i] == "\\" and quote != "'":
            i += 2
            continue
        if command[i] == quote:
            return i + 1
        i += 1
    return len(command)


def _ansi_c_end(command: str, start: int) -> int:
    """The index after the ``'`` closing the ``$'...'`` span at ``start``, or the end."""
    i = start + 2
    while i < len(command):
        if command[i] == "\\":
            i += 2
            continue
        if command[i] == "'":
            return i + 1
        i += 1
    return len(command)


def _value_end(command: str, start: int) -> int:
    """The end of the shell word whose value starts at ``start``."""
    i = start
    while i < len(command):
        ch = command[i]
        if ch in _WORD_END_CHARS:
            return i
        if ch == "\\":
            i += 2
        elif command.startswith("$'", i):
            i = _ansi_c_end(command, i)
        elif ch in "'\"":
            i = _quoted_end(command, i, ch)
        else:
            i += 1
    return len(command)


def _plain_value(command: str, start: int) -> str | None:
    """The literal value of the word starting at ``start``, or None when it is not plain."""
    value = normalise_word(command[start : _value_end(command, start)])
    return value if _PLAIN_VALUE_RE.fullmatch(value) is not None else None


@dataclass(frozen=True)
class _Assignments:
    """Every plain value each name is given, and the value it holds after each assignment."""

    values: dict[str, list[str]]
    positions: dict[str, list[int]]
    held: dict[str, list[str | None]]

    def latest_before(self, name: str, at: int) -> str | None:
        """The value ``name`` holds from its last assignment before ``at``, else None."""
        positions = self.positions.get(name, [])
        index = bisect.bisect_left(positions, at)
        return self.held[name][index - 1] if index else None


def _assigned_values(command: str) -> _Assignments:
    """Each name the command assigns, with its plain values and what it holds when."""
    values: dict[str, list[str]] = {}
    positions: dict[str, list[int]] = {}
    held: dict[str, list[str | None]] = {}
    latest: dict[str, str] = {}
    events: list[tuple[int, str, bool, str | None]] = []
    for match in _ASSIGNMENT_RE.finditer(command):
        appended = match.group(2) == "+"
        events.append((match.start(), match.group(1), appended, _plain_value(command, match.end())))
    for match in _PRINTF_V_RE.finditer(command):
        value = _plain_value(command, match.end())
        events.append(
            (match.start(), match.group(1), False, None if value is None or "%" in value else value)
        )
    for at, name, appended, value in sorted(events, key=lambda event: event[0]):
        positions.setdefault(name, []).append(at)
        if value is None:
            latest.pop(name, None)
            held.setdefault(name, []).append(None)
            continue
        if appended:
            value = latest.get(name, "") + value
        latest[name] = value
        held.setdefault(name, []).append(value)
        seen = values.setdefault(name, [])
        if value not in seen:
            seen.append(value)
    return _Assignments(values, positions, held)


def _references(command: str, assignments: _Assignments) -> list[_Reference]:
    """Each expansion bash would perform of a name with a known value, in order."""
    found: list[_Reference] = []
    in_double = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\":
            i += 2
            continue
        if not in_double and command.startswith("$'", i):
            i = _ansi_c_end(command, i)
            continue
        if not in_double and ch == "'":
            i = _quoted_end(command, i, ch)
            continue
        if ch == '"':
            in_double = not in_double
            i += 1
            continue
        reference = _REFERENCE_RE.match(command, i) if ch == "$" else None
        if reference is not None:
            name = reference.group(1) or reference.group(3)
            default = reference.group(2)
            options = list(assignments.values.get(name, []))
            if default is not None and default not in options:
                options.append(default)
            latest = assignments.latest_before(name, reference.start()) or default
            if options:
                found.append(
                    _Reference(reference.start(), reference.end(), name, tuple(options), latest)
                )
            i = reference.end()
            continue
        i += 1
    return found


def _words(command: str, references: list[_Reference]) -> list[tuple[int, int, list[_Reference]]]:
    """``(start, end, references)`` of each word the references build with literal text."""
    words: list[tuple[int, int, list[_Reference]]] = []
    for reference in references:
        if words and _is_literal_run(command, words[-1][2][-1].end, reference.start):
            words[-1][2].append(reference)
            continue
        words.append((reference.start, reference.end, [reference]))
    spans: list[tuple[int, int, list[_Reference]]] = []
    for _start, _end, refs in words:
        start = refs[0].start
        while start > 0 and command[start - 1] not in _WORD_STOP_CHARS:
            start -= 1
        end = refs[-1].end
        while end < len(command) and command[end] not in _WORD_STOP_CHARS:
            end += 1
        spans.append((start, end, refs))
    return spans


def _is_literal_run(command: str, start: int, end: int) -> bool:
    """True when ``command[start:end]`` is literal text inside one word."""
    return all(ch not in _WORD_STOP_CHARS for ch in command[start:end])


def _spell(
    command: str, start: int, end: int, refs: Sequence[_Reference], chosen: Sequence[str]
) -> str:
    """``command[start:end]`` with each of ``refs`` replaced by its chosen value."""
    parts: list[str] = []
    at = start
    for reference, value in zip(refs, chosen, strict=True):
        parts.append(command[at : reference.start])
        parts.append(value)
        at = reference.end
    parts.append(command[at:end])
    return "".join(parts)


def _full_spellings(
    command: str, start: int, end: int, refs: list[_Reference]
) -> Iterator[tuple[int, int, str]]:
    """Every spelling of the word, one value per distinct name."""
    names = sorted({reference.name for reference in refs})
    options = {reference.name: reference.values for reference in refs}
    for chosen in itertools.product(*(options[name] for name in names)):
        by_name = dict(zip(names, chosen, strict=True))
        yield start, end, _spell(command, start, end, refs, [by_name[r.name] for r in refs])


def _window_spellings(
    command: str, start: int, end: int, refs: list[_Reference]
) -> Iterator[tuple[int, int, str]]:
    """Each reference, then each adjacent pair, spelled with the literal text around it."""
    for size in (1, 2):
        for first in range(len(refs) - size + 1):
            window = refs[first : first + size]
            low = refs[first - 1].end if first > 0 else start
            high = refs[first + size].start if first + size < len(refs) else end
            for chosen in itertools.product(*(reference.values for reference in window)):
                yield low, high, _spell(command, low, high, window, chosen)


def _latest_spelling(command: str, start: int, end: int, refs: list[_Reference]) -> str:
    """The word as straight-line bash spells it: each reference holds its latest value.

    A reference with no plain value at that point is left as written.
    """
    chosen = [
        (
            reference.latest
            if reference.latest is not None
            else command[reference.start : reference.end]
        )
        for reference in refs
    ]
    return _spell(command, start, end, refs, chosen)


def _extra_spellings(
    command: str, words: list[tuple[int, int, list[_Reference]]]
) -> Iterator[tuple[int, int, str]]:
    """Best-effort spellings with the other values each name is given anywhere."""
    for start, end, refs in words:
        combinations = 1
        for name in {reference.name for reference in refs}:
            combinations *= len(next(r.values for r in refs if r.name == name))
        if combinations <= MAX_WORD_SPELLINGS:
            yield from _full_spellings(command, start, end, refs)
        else:
            yield from _window_spellings(command, start, end, refs)


def _keep_all(_spelling: str) -> bool:
    """The default test: every spelling is worth a view."""
    return True


def assigned_variable_views(command: str, keep: Callable[[str], bool] = _keep_all) -> list[str]:
    """Copies of ``command`` with one word spelled from its literally assigned variables.

    Every word is first spelled whole with each name's latest value before
    it, which is linear and outside any budget, so no padding crowds it out.
    The other values are then spelled best-effort, at most
    :data:`MAX_SPELLINGS` of them. ``keep`` is asked once per distinct
    spelling; only a spelling it accepts yields a view. Never raises for size.
    """
    if "$" not in command:
        return []
    words = _words(command, _references(command, _assigned_values(command)))
    verdicts: dict[str, bool] = {}
    views: dict[str, None] = {}

    def consider(start: int, end: int, spelling: str) -> None:
        if spelling not in verdicts:
            verdicts[spelling] = keep(spelling)
        if verdicts[spelling]:
            view = command[:start] + spelling + command[end:]
            views.setdefault(view, None)

    for start, end, refs in words:
        consider(start, end, _latest_spelling(command, start, end, refs))
    for count, (start, end, spelling) in enumerate(_extra_spellings(command, words)):
        if count >= MAX_SPELLINGS:
            break
        consider(start, end, spelling)
    return list(views)
