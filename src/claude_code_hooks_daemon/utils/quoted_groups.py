"""Quoted values that hold an extended-glob group whose text is computed (GitHub #1133).

``P="(x)?($y)"`` builds a regular expression. Bash expands no pathname inside quotes, and an
unquoted ``$P`` later in the text does expand it, so a value is reported only when no such use
exists. What the group may hold is filled in where the text shows it. The answers let a caller
warn where it would refuse, so anything not read here is simply not reported. The caller
has ruled out a second shell in the text, which would expand quoted text again.
"""

from __future__ import annotations

import itertools
import re
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.expanded_variable_values import expanded_glob_words
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.operand_rereads import names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

#: ``name='text'`` or ``name="text"`` as a whole command.
_ASSIGNMENT: Final = re.compile(
    r"(?:^|(?<=[\n;]))[ \t]*(?P<name>[A-Za-z_][A-Za-z0-9_]*)="
    r"(?:'(?P<single>[^']*)'|\"(?P<double>(?:[^\"\\]|\\.)*)\")(?=[ \t]*(?:[\n;]|$))",
    re.DOTALL,
)
_OPENER: Final = re.compile(r"[?*+@!]\(")
_COMPUTED: Final = re.compile(r"[$`]")
_VARIABLE: Final = re.compile(
    r"\$(?:(?P<plain>[A-Za-z_][A-Za-z0-9_]*)|\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\})"
)
#: More fillings than this are not written out: the text then counts as not known.
_MOST_FILLINGS: Final = 32
#: Written before a use: the value reader reports only words a variable gives a glob to.
_ASKED: Final = "*"
_ASKING: Final = f"\n_asked__='{_ASKED}'\n: $_asked__"


class QuotedGroup(NamedTuple):
    """The text of a value: ``text[start:end]``, assigned to ``name``."""

    name: str
    start: int
    end: int


def quoted_groups(text: str, *, computed: bool = True) -> list[QuotedGroup]:
    """Each quoted value with a group that nothing expands: a computed one, or any."""
    if _OPENER.search(text) is None or names_earlier_text(text):
        return []
    scan = scan_heredocs(text)
    if scan.stopped_at is not None:
        return []
    bodies = [(heredoc.body_start, heredoc.closer_end) for heredoc in scan.heredocs]
    masked = mask_quoted(text, keep_double=False)
    candidates: list[QuotedGroup] = []
    for found in _ASSIGNMENT.finditer(text):
        name, at = found.group("name"), found.start("name")
        group = "single" if found.group("single") is not None else "double"
        value = found.group(group)
        if _OPENER.search(value) is None or (computed and _COMPUTED.search(value) is None):
            continue
        if not masked.startswith(name + "=", at) or any(a <= at < b for a, b in bodies):
            continue
        candidates.append(QuotedGroup(name, *found.span(group)))
    # The reader reports no value whose only opener is `+(`, `@(` or `!(`.
    asked = text
    for each in reversed(candidates):
        asked = asked[: each.start] + _ASKED + asked[each.start :]
    expanded = set(expanded_glob_words(asked)) if candidates else set()
    groups: list[QuotedGroup] = []
    for each in candidates:
        used = set(expanded_glob_words(f"{asked}\n: ${each.name}"))
        if used and used.isdisjoint(expanded):
            groups.append(each)
    return groups


def _values_of(name: str, text: str) -> list[str] | None:
    """Every value ``text`` shows for ``name``; None when one is not known."""
    asked = set(expanded_glob_words(f"{text}{_ASKING}${{{name}}}"))
    values = sorted(asked.difference(expanded_glob_words(text)))
    if not values or any(_COMPUTED.search(value) is not None for value in values):
        return None
    return [value.removeprefix(_ASKED) for value in values]


def with_known_values(word: str, text: str) -> list[str] | None:
    """``word`` with every variable written as its value; None when any part is not known."""
    if _COMPUTED.search(_VARIABLE.sub("", word)) is not None:
        return None
    # The literal text and the values in the order written.
    parts: list[list[str]] = []
    count, at = 1, 0
    for found in _VARIABLE.finditer(word):
        values = _values_of(found.group("plain") or found.group("braced"), text)
        if values is None:
            return None
        count *= len(values)
        if count > _MOST_FILLINGS:
            return None
        parts += [[word[at : found.start()]], values]
        at = found.end()
    parts.append([word[at:]])
    return ["".join(chosen) for chosen in itertools.product(*parts)]


def letters_around(word: str) -> str:
    """``word`` with each group as ``*``, or nothing when no letter stands beside the groups."""
    out: list[str] = []
    index = 0
    while index < len(word):
        if _OPENER.match(word, index) is None:
            out.append(word[index])
            index += 1
            continue
        depth = 0
        for end in range(index + 1, len(word)):
            depth += {"(": 1, ")": -1}.get(word[end], 0)
            if depth == 0:
                break
        else:
            return word
        out.append("*")
        index = end + 1
    around = "".join(out)
    return around if around.strip("*?") else ""
