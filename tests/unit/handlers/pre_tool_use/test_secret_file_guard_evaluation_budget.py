"""A Bash evaluation ends within its whole budget: the scan deadline plus the re-check grace.

Every step that keeps a deadline of its own (the directory walk, the literal
re-check, the recursive-read search, link reach) takes it from the evaluation
deadline already bound, so a step started late ends with the evaluation. A
command too large to judge in that time is denied, never allowed late.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _FROM_C,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

#: The scan deadline (5 s) plus the re-check grace (2 s), with room for a loaded host.
_WHOLE_BUDGET_SECONDS = 8.0

#: Commands the round-6 review measured at 14.4 s, 13.0 s and 10.95 s.
OVERSIZED = [
    f"{_CD} x; {_CD} ..; " * 17_333 + "grep -" + "R foo x",
    _FROM_C + " && ".join([f"{_CD} /nonexistent/d"] * 47_727) + " && echo hi",
    _FROM_C + "bash -c 'echo " + "a " * 999_990 + "'",
]


@pytest.mark.parametrize("command", OVERSIZED, ids=["cd-chain", "missing-cd-chain", "quoted-word"])
def test_an_oversized_command_is_denied_within_the_whole_budget(
    project: Path, command: str
) -> None:
    started = time.monotonic()
    decision, _reason = _judge(command, project)
    elapsed = time.monotonic() - started
    assert decision == Decision.DENY
    assert elapsed < _WHOLE_BUDGET_SECONDS
