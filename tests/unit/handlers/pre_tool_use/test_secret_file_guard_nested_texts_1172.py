"""A star behind substitutions nested in quotes is judged like one alone (GitHub #1172)."""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import _bash
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_JSON = '\'{"a":"b"}\''


def _nested(levels: int) -> str:
    text = f"c {_JSON}"
    for _ in range(levels):
        text = f'b "$({text})"'
    return text


@pytest.mark.parametrize("levels", [1, 2, 3, 5, 8])
def test_the_star_on_the_next_line_is_refused(project: Path, levels: int) -> None:
    assert _bash(project, f"{_nested(levels)}\ncat *") is Decision.DENY


@pytest.mark.parametrize("levels", [1, 3, 8])
def test_the_nesting_alone_is_allowed(project: Path, levels: int) -> None:
    assert _bash(project, _nested(levels)) is Decision.ALLOW
