"""``$PWD`` after a move that can be followed is the folder the move lands in."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_uncertain_read_roots import (
    _CD,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

#: Each reads ``x/sub``, which holds the protected file or the link to it.
_REACHES_THE_PROTECTED_FILE = [
    f"{_CD} a/dl && grep -R foo $PWD/..",
    f"{_CD} a && grep -R foo $PWD/../x/*/",
    f"{_CD} a && grep -R foo $PWD/../x",
    f"{_CD} x && grep -R foo $PWD/sub",
    f"{_CD} x && grep -R foo $PWD",
    f"bash -c '{_CD} x; grep -R foo $PWD/sub'",
]

#: Each reads only folders with nothing protected in them.
_READS_NOTHING_PROTECTED = [
    f"{_CD} c && grep -R foo $PWD",
    f"{_CD} a && grep -R foo $PWD/../c",
    f"{_CD} x && grep -R foo $PWD/y",
]


@pytest.mark.parametrize("command", _REACHES_THE_PROTECTED_FILE)
def test_a_followed_pwd_that_reaches_it_is_refused(project: Path, command: str) -> None:
    decision, reason = _judge(command, project)
    assert decision is Decision.DENY, reason
    assert "could not" not in reason, reason


@pytest.mark.parametrize("command", _READS_NOTHING_PROTECTED)
def test_a_followed_pwd_that_does_not_is_allowed(project: Path, command: str) -> None:
    decision, reason = _judge(command, project)
    assert decision is Decision.ALLOW
    assert reason == ""
