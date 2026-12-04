"""``reap_problems`` is the structured form of ``reap_refusal_reason`` (Plan 00646 Task 2.1)."""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    reap_problems,
    reap_refusal_reason,
)
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason


def _state(
    *,
    uncommitted: tuple[str, ...] = (),
    ahead: int = 0,
    unlanded: int = 0,
    pids: tuple[int, ...] = (),
    age: float | None = MINIMUM_AGE_SECONDS + 1,
) -> WorktreeState:
    return WorktreeState(
        name="wt",
        path=Path("/repo/.claude/worktrees/wt"),
        branch="wt",
        uncommitted_paths=uncommitted,
        commits_ahead_of_base=ahead,
        unlanded_patches=unlanded,
        live_process_pids=pids,
        age_seconds=age,
    )


def test_a_clean_old_state_has_no_problem() -> None:
    assert reap_problems(_state()) == ()
    assert reap_refusal_reason(_state()) is None


def test_each_axis_names_its_keep_reason() -> None:
    state = _state(uncommitted=("a.py",), ahead=2, unlanded=1, pids=(7,), age=3.0)
    reasons = [problem.reason for problem in reap_problems(state)]
    assert reasons == [
        KeepReason.DIRTY,
        KeepReason.UNMERGED,
        KeepReason.UNMERGED,
        KeepReason.LIVE_PROCESS,
        KeepReason.YOUNG,
    ]


def test_an_unknown_age_is_young() -> None:
    assert [p.reason for p in reap_problems(_state(age=None))] == [KeepReason.YOUNG]


def test_the_refusal_text_is_built_from_the_same_problems() -> None:
    state = _state(uncommitted=("a.py",), ahead=2)
    reason = reap_refusal_reason(state)
    assert reason is not None
    for problem in reap_problems(state):
        assert problem.text in reason
