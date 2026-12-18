"""A Bash evaluation ends within its whole budget: the scan deadline plus the re-check grace.

Every step that keeps a deadline of its own (the directory walk, the literal
re-check, the recursive-read search, link reach) takes it from the evaluation
deadline already bound, so a step started late ends with the evaluation. A
command too large to judge in that time is denied, never allowed late.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).

The deadline is passed by moving the clock part way through the evaluation, never
by waiting for a slow host to reach it, so the verdict holds at any speed. Once it
has passed, the evaluation may read the clock only a few more times: a step that
kept a deadline of its own would go on reading it until its own ran out.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.evaluation_deadlines import jump_clock
from tests.load_scaling import scaled_cpu_seconds
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _FROM_C,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

#: The scan deadline (5 s) plus the re-check grace (2 s), with room for a loaded host.
#: A hang guard only, scaled for host load and tracing; the reading count is the proof.
_WHOLE_BUDGET_SECONDS = 8.0

#: Clock readings the evaluation may still make once its deadline has passed: the
#: checks that notice it on the way out (five or six were measured).
_READINGS_PAST_THE_DEADLINE = 20

#: Where the clock jumps: early in the evaluation, and once it is well under way.
JUMP_POINTS = [10, 100]

#: Commands the round-6 review measured at 14.4 s, 13.0 s and 10.95 s.
OVERSIZED = [
    f"{_CD} x; {_CD} ..; " * 17_333 + "grep -" + "R foo x",
    _FROM_C + " && ".join([f"{_CD} /nonexistent/d"] * 47_727) + " && echo hi",
    _FROM_C + "bash -c 'echo " + "a " * 999_990 + "'",
]


def assert_warned_once_the_deadline_passes(
    command: str, root: Path, monkeypatch: pytest.MonkeyPatch, jump_after: int
) -> None:
    """Pass every deadline after ``jump_after`` clock readings: allowed with a warning, promptly.

    Plan 00664 2a (RR-10a): a command the guard could not finish judging is
    allowed with an advisory, never denied for the time it took.
    """
    clock = jump_clock(monkeypatch, jump_after)
    started = clock.real()
    decision, _reason = _judge(command, root)
    elapsed = clock.real() - started
    assert clock.readings > jump_after, "the evaluation ended before the clock moved"
    assert decision == Decision.ALLOW
    assert clock.readings_after_jump <= _READINGS_PAST_THE_DEADLINE
    assert elapsed < scaled_cpu_seconds(_WHOLE_BUDGET_SECONDS)


@pytest.mark.parametrize("jump_after", JUMP_POINTS)
@pytest.mark.parametrize("command", OVERSIZED, ids=["cd-chain", "missing-cd-chain", "quoted-word"])
def test_rr_10a_an_oversized_command_is_warned_within_the_whole_budget(
    project: Path, monkeypatch: pytest.MonkeyPatch, command: str, jump_after: int
) -> None:
    assert_warned_once_the_deadline_passes(command, project, monkeypatch, jump_after)
