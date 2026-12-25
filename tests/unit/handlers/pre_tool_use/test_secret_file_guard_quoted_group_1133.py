"""A quoted group whose text is not known warns; it is refused where it may be a name (GitHub #1133).

`P="(x)?($y)"` builds a regular expression. Bash expands no pathname inside quotes, yet the group
was read as an extended glob that stands for any name, so every script with such a line was
refused in a project with one protected file. The value is filled in where the command shows it,
and an unquoted use of the variable is judged like the group typed there.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_text_is_no_glob_1132 import (
    _wrote,
    top_level,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import link_index

__all__ = ["project", "top_level"]

_STEM = _PROTECTED[:-1]
_LAST = _PROTECTED[-1]

_UNKNOWN = [
    'P="(x)?($y)"',
    'P="a?($(date))b"; echo "$P"',
    "P='a?($(f))b'",
    'P="(x)?($y)"\ngrep -E "$P" notes.txt',
    'P="(x)?($y)"\n[[ $z =~ $P ]] && echo yes',
]
_REFUSED = {
    # 1. What the command shows is filled in and judged.
    "a known value": f'y={_PROTECTED}; P="?($y)"; echo "$P"',
    "a known value beside letters": f'y={_LAST}; P="{_STEM}@($y)"; echo "$P"',
    # 2. Quotes at the assignment do not protect a later unquoted use.
    "an unquoted use": 'P="?($y)*"; cat $P',
    "an unquoted use in braces": 'P="?($y)*"\ncp ${P} out/',
    "through a second variable": 'P="?($y)*"; Q=$P; cat $Q',
    # The other openers hold no glob character of their own.
    "a plus group": 'P="+(a)$y"; cat $P',
    "an at group": 'P="@(a|$y)"; cat $P',
    "a not group": 'P="!(a|$y)"; cat $P',
    "a plus group through a second variable": 'P="+(a)$y"; Q=$P; cat $Q',
    # 3. The letters around the group already fit a protected name.
    "letters that fit": f'P="{_STEM}?($y)"',
    "letters that fit with the group empty": f'P="{_PROTECTED}?($y)"',
    # A protected name written out in the value, or as one choice of the group.
    "a name beside the group": f'P="{_PROTECTED} ?($y)"',
    "a name after the group": f'P="?($y) {_PROTECTED}"; echo "$P"',
    "a name as a choice": f'P="@({_PROTECTED}|$y)"',
    "a name as the last choice": f'P="@($y|{_PROTECTED})"; echo "$P"',
    "a name in another group": f'P="?($y)?({_PROTECTED})"',
    "a name in a substitution": f'P="?($(cat {_PROTECTED}))"',
    # A shell that reads the text again expands it.
    "a second shell": "P='cat ?($y)*'; bash -c \"$P\"",
    "eval": "P='cat ?($y)*'; eval \"$P\"",
    "the operand itself": "shopt -s extglob\ncat ?($y)*",
}


@pytest.mark.parametrize(
    "command",
    [
        'P="(x)?($y)"; grep -E "$P" notes.txt',
        'P="(x)?($y)"\n[[ $z =~ $P ]] && echo yes',
        'P="^(a|b)?(${U}[0-9]+)$"; echo ok',
        f'P="{_PROTECTED}?($y)"; grep -E "$P" notes.txt',
    ],
)
def test_what_reaches_no_file_stays_silent(project: Path, command: str) -> None:
    """The protected file lies in a subfolder only, so the group names nothing here."""
    decision, said = _said(command, project)
    assert (decision, said) == (Decision.ALLOW, "")


@pytest.mark.parametrize("command", _UNKNOWN)
def test_an_unknown_group_in_a_value_warns_in_a_command(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.ALLOW, said
    assert "a group in a quoted value" in said
    assert "change of directory" not in said
    assert "after a move" not in said


@pytest.mark.parametrize("command", _UNKNOWN)
def test_an_unknown_group_in_a_value_warns_in_a_script(top_level: Path, command: str) -> None:
    decision, said = _wrote(f"#!/bin/bash\n{command}\n", top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED.keys())
def test_what_may_be_a_protected_name_is_refused(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.DENY, said


def test_a_group_whose_text_is_known_and_harmless_is_silent(top_level: Path) -> None:
    decision, said = _said('y=foo; P="(x)?($y)"; echo "$P"', top_level)
    assert (decision, said) == (Decision.ALLOW, "")


@pytest.fixture
def one_letter_link(project: Path) -> Path:
    """A link to the protected file whose name a bare `?` matches."""
    (project / "l").symlink_to(project / "x" / "sub" / _PROTECTED)
    link_index.reset_link_indexes()
    link_index.prewarm(str(project))
    link_index.wait_for_link_index(60.0)
    return project


@pytest.mark.parametrize("command", _UNKNOWN)
def test_the_opener_of_a_group_is_no_word_of_its_own(one_letter_link: Path, command: str) -> None:
    decision, said = _said(command, one_letter_link)
    assert decision is Decision.ALLOW, said


def test_a_known_group_beside_the_link_is_silent(one_letter_link: Path) -> None:
    decision, said = _said('P="(x)?(b)"; grep -E "$P" c/clean.txt', one_letter_link)
    assert (decision, said) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    "command",
    [
        "cat ?",
        'P="(x)?($y)"; cat ?',
        'P="(x)?($y)"; cat $P',
        'P="(x)?(b)"; cat $P',
        'P="(x)?(l)"; cat ?(l)',
        "P='(x)?(b)'; bash -c \"cat $P\"",
    ],
)
def test_the_same_opener_outside_the_quotes_is_judged(one_letter_link: Path, command: str) -> None:
    decision, said = _said(command, one_letter_link)
    assert decision is Decision.DENY, said
