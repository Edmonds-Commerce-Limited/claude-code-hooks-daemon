"""A bracket beside a backslash matches what bash would match, not every name (GitHub #842)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = project

_FIRST, _REST = _PROTECTED[0], _PROTECTED[1:]

#: Lines of a Python program on a quoted heredoc: each names no file.
_PROGRAM_LINES = {
    "two-slices-and-a-newline": "s=s[:a]+'x\\n'+s[b:]",
    "one-slice-and-a-newline": "s[:a]+'a \\n'",
    "an-assignment": "x='J \\n'+s[b:]",
    "a-join": "print('\\n'.join(rows[1:]))",
}

#: Words bash expands to the protected file, the backslash being an escape.
_REAL_GLOBS = {
    "escape-after-the-bracket": f"[{_FIRST}]\\{_REST}",
    "escape-in-the-bracket": f"[\\{_FIRST}]{_REST}",
    "escape-before-a-star": f"\\{_FIRST}[{_REST[0]}]*",
}


@pytest.fixture
def top_level(project: Path) -> Path:
    """The project with a protected file, and a link to it, at the top of the working directory.

    The link is what the refusal needs once the index of protected files is built.
    """
    (project / _PROTECTED).write_bytes(b"DUMMY\n")
    (project / "lnk").symlink_to(project / _PROTECTED)
    link_index.reset_link_indexes()
    index_project(project, SecretFileGuardHandler()._patterns())
    return project


@pytest.mark.parametrize("name", _PROGRAM_LINES)
def test_a_program_line_is_not_refused(top_level: Path, name: str) -> None:
    decision, said = _said(f"python3 - <<'E'\n{_PROGRAM_LINES[name]}\nE", top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("name", _PROGRAM_LINES)
def test_the_protected_name_in_the_same_program_is_refused(top_level: Path, name: str) -> None:
    body = f"{_PROGRAM_LINES[name]}\nprint(open('{_PROTECTED}').read())"
    decision, said = _said(f"python3 - <<'E'\n{body}\nE", top_level)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize("name", _REAL_GLOBS)
def test_a_glob_that_reaches_the_file_is_refused(top_level: Path, name: str) -> None:
    decision, said = _said(f"cat {_REAL_GLOBS[name]}", top_level)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize(
    ("pattern", "name", "matches"),
    [
        ("s[:a]+a \\n", "other", False),
        ("[ab]c\\d", "acd", True),
        ("[ab]c\\d", "ac\\d", True),
        ("[ab]c\\d", "xcd", False),
        # An escaped member, and an escaped `]` that moves the end of the bracket.
        ("[\\a]b", "ab", True),
        ("[a\\]b]c", "]c", True),
        ("[a\\]b]c", "ab]c", True),
        ("[a\\]b]c", "ad", False),
        # An escaped opener is a literal in one reading and a bracket in the other.
        ("\\[ab]c", "[ab]c", True),
        ("\\[ab]c", "\\ac", True),
        ("\\[ab]c", "[ab]d", False),
        # No bracket closes: every `[` is a literal.
        ("a[\\b", "a[b", True),
        ("a[\\b", "ab", False),
    ],
)
def test_the_reading_covers_both_meanings_of_the_backslash(
    pattern: str, name: str, matches: bool
) -> None:
    regex = f"(?s:{sfm._shell_glob_regex(pattern)})"
    assert (re.fullmatch(regex, name) is not None) is matches
