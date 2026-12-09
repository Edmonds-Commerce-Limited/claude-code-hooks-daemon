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

Every word is first spelled with each name's latest value, as straight-line
bash would spell it, and then once per reference and value with the other
references at their latest values. That is linear in the assignments and
outside every budget, so no padding can crowd it out, and a value bash would
not have kept (a dead branch, an uncalled function, a loop) is still tried. A
prefix assignment (``NAME=value cmd``) or one inside a subshell does not
change the shell's own name afterwards, so it never becomes the latest value,
though it is still tried as a value. The other values are best-effort and
bounded, and the reading never fails. A word whose distinct names give at most
:data:`MAX_WORD_SPELLINGS` combinations is spelled in full; past that, each
reference and each adjacent pair of references is spelled on its own with the
literal text around it, which is polynomial in the values. At most
:data:`MAX_SPELLINGS` spellings are made per command. Reaching a bound only
stops spelling; it never denies, so a counter assigned many times is ordinary.

Residual risk: a value that comes from ``read``, a substitution or any other
runtime input is undecidable here, and so is which branch bash takes. The
guard catches accidents and casual evasion, not a determined adversary.
"""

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


#: Characters that end a simple command, so a word after them is not its argument.
_COMMAND_END_CHARS: Final[frozenset[str]] = frozenset(";&|\n()")


@dataclass(frozen=True)
class _Assignment:
    """One assignment: where it is, the plain value it gives, and where that value lapses."""

    at: int
    name: str
    value: str | None
    scope_end: int


class _Visible:
    """The value each name holds at a point, swept forward through the command.

    A value is visible from its assignment up to its ``scope_end``: the end of
    the subshell it was made in, or the end of the command. Subshells nest, so
    each name keeps a stack whose top is the value visible now.
    """

    def __init__(self) -> None:
        self._stacks: dict[str, list[tuple[int, str | None]]] = {}

    def _stack(self, name: str, at: int) -> list[tuple[int, str | None]]:
        stack = self._stacks.setdefault(name, [])
        while stack and stack[-1][0] <= at:
            stack.pop()
        return stack

    def get(self, name: str, at: int) -> tuple[bool, str | None]:
        """``(assigned, value)``: whether an assignment is visible at ``at``, and its value."""
        stack = self._stack(name, at)
        return (True, stack[-1][1]) if stack else (False, None)

    def set(self, name: str, at: int, scope_end: int, value: str | None) -> None:
        """Make ``value`` visible from ``at`` until ``scope_end``."""
        stack = self._stack(name, at)
        if stack and stack[-1][0] == scope_end:
            stack.pop()
        stack.append((scope_end, value))


def _subshell_scopes(command: str, positions: list[int]) -> dict[int, int]:
    """The end of the innermost subshell holding each position, for those inside one.

    ``( … )``, ``$( … )`` and ``<( … )`` run in a subshell, so an assignment
    inside one is not seen after it. ``(( … ))`` is arithmetic, not a subshell.
    """
    opened: list[int | None] = []
    holders: dict[int, list[int]] = {}
    scopes: dict[int, int] = {}
    pending = iter(sorted(positions))
    upcoming = next(pending, None)
    in_double = False
    i = 0
    while i < len(command):
        while upcoming is not None and upcoming <= i:
            innermost = next((o for o in reversed(opened) if o is not None), None)
            if innermost is not None:
                holders.setdefault(innermost, []).append(upcoming)
            upcoming = next(pending, None)
        ch = command[i]
        if ch == "\\":
            i += 2
        elif not in_double and command.startswith("$'", i):
            i = _ansi_c_end(command, i)
        elif not in_double and ch == "'":
            i = _quoted_end(command, i, ch)
        elif ch == '"':
            in_double = not in_double
            i += 1
        elif ch == "(" and command.startswith("((", i):
            opened.extend((None, None))
            i += 2
        elif ch == "(" and (not in_double or command[i - 1 : i] == "$"):
            opened.append(i)
            i += 1
        elif ch == ")" and opened and not in_double:
            closed = opened.pop()
            for held in holders.pop(closed, []) if closed is not None else []:
                scopes[held] = i
            i += 1
        else:
            i += 1
    for unclosed in holders.values():
        for held in unclosed:
            scopes.setdefault(held, len(command))
    return scopes


def _is_prefix(command: str, value_end: int) -> bool:
    """True when the assignment ending at ``value_end`` only prefixes a command.

    In ``NAME=value cmd`` the value is given to ``cmd`` alone; the shell's
    own ``NAME`` is unchanged afterwards.
    """
    i = value_end
    while True:
        while i < len(command) and command[i] in " \t":
            i += 1
        if i >= len(command) or command[i] in _COMMAND_END_CHARS:
            return False
        following = _ASSIGNMENT_RE.match(command, i)
        if following is None:
            return True
        i = _value_end(command, following.end())


@dataclass(frozen=True)
class _Assignments:
    """Every plain value each name is given, and the assignments in command order."""

    values: dict[str, list[str]]
    events: list[_Assignment]
    final: dict[str, str | None]


def _assigned_values(command: str) -> _Assignments:
    """Each name the command assigns, with its plain values and where each is visible."""
    raw: list[tuple[int, str, bool, str | None, bool]] = []
    for match in _ASSIGNMENT_RE.finditer(command):
        value_end = _value_end(command, match.end())
        raw.append(
            (
                match.start(),
                match.group(1),
                match.group(2) == "+",
                _plain_value(command, match.end()),
                _is_prefix(command, value_end),
            )
        )
    for match in _PRINTF_V_RE.finditer(command):
        value = _plain_value(command, match.end())
        raw.append(
            (
                match.start(),
                match.group(1),
                False,
                None if value is None or "%" in value else value,
                False,
            )
        )
    raw.sort(key=lambda event: event[0])
    scopes = _subshell_scopes(command, [event[0] for event in raw])
    outside = len(command) + 1
    visible = _Visible()
    values: dict[str, list[str]] = {}
    events: list[_Assignment] = []
    final: dict[str, str | None] = {}
    for at, name, appended, value, prefix in raw:
        scope_end = at if prefix else scopes.get(at, outside)
        if value is not None and appended:
            assigned, held = visible.get(name, at)
            value = None if assigned and held is None else (held or "") + value
        if not prefix:
            visible.set(name, at, scope_end, value)
        if scope_end == outside:
            final[name] = value
        events.append(_Assignment(at, name, value, scope_end))
        if value is not None:
            seen = values.setdefault(name, [])
            if value not in seen:
                seen.append(value)
    return _Assignments(values, events, final)


def _references(command: str, assignments: _Assignments) -> list[_Reference]:
    """Each expansion bash would perform of a name with a known value, in order.

    A reference's latest value is the one visible where it stands; one that no
    assignment precedes takes the name's final value, as a loop's next pass would.
    """
    found: list[_Reference] = []
    visible = _Visible()
    pending = iter(assignments.events)
    upcoming = next(pending, None)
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
            while upcoming is not None and upcoming.at < reference.start():
                if upcoming.scope_end > upcoming.at:
                    visible.set(upcoming.name, upcoming.at, upcoming.scope_end, upcoming.value)
                upcoming = next(pending, None)
            name = reference.group(1) or reference.group(3)
            default = reference.group(2)
            options = list(assignments.values.get(name, []))
            if default is not None and default not in options:
                options.append(default)
            assigned, latest = visible.get(name, reference.start())
            if not assigned:
                latest = assignments.final.get(name)
            if options:
                found.append(
                    _Reference(
                        reference.start(), reference.end(), name, tuple(options), latest or default
                    )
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


def _baseline_spellings(
    command: str, words: list[tuple[int, int, list[_Reference]]]
) -> Iterator[tuple[int, int, str]]:
    """Each word with every name at its latest value, then one reference at a time varied.

    A reference with no plain latest value is left as written. Varying one
    reference while the others hold their latest values catches a value bash
    would not have kept (a dead branch, an uncalled function) without
    combining values, so the work is linear in the assignments a word reads.
    Words with the same text and the same values are spelled once.
    """
    spelled: set[tuple[str, tuple[tuple[tuple[str, ...], str | None], ...]]] = set()
    for start, end, refs in words:
        key = (command[start:end], tuple((r.values, r.latest) for r in refs))
        if key in spelled:
            continue
        spelled.add(key)
        latest = [r.latest if r.latest is not None else command[r.start : r.end] for r in refs]
        yield start, end, _spell(command, start, end, refs, latest)
        for index, reference in enumerate(refs):
            for value in reference.values:
                chosen = [*latest[:index], value, *latest[index + 1 :]]
                yield start, end, _spell(command, start, end, refs, chosen)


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

    Every word is first spelled whole with each name's latest value, then
    with each reference taking each of its values in turn; that is linear and
    outside any budget, so no padding crowds it out.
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

    for start, end, spelling in _baseline_spellings(command, words):
        consider(start, end, spelling)
    for count, (start, end, spelling) in enumerate(_extra_spellings(command, words)):
        if count >= MAX_SPELLINGS:
            break
        consider(start, end, spelling)
    return list(views)
