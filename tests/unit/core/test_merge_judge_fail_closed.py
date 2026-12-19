"""``_MergeJudge._parent_saved`` fails closed on an unreadable or over-long parent history (#832).

The judge saves a merge only when each parent is held by a target or its whole unheld
history is saved. A history git cannot list is unread (None), and one longer than
``PATCH_COMPARISONS`` is never partly compared, so it is not saved. A scripted runner
answers each git call, so every branch is reached without building a long real chain.
"""

from __future__ import annotations

from dataclasses import dataclass

from claude_code_hooks_daemon.core.scratch_worktree_release import (
    PATCH_COMPARISONS,
    _MergeJudge,
)

_PARENT = "p" * 40
_TARGET = "refs/heads/main"


@dataclass
class _Done:
    returncode: int
    stdout: str = ""


class _Runner:
    """A scripted git: a parent no target holds, a chosen ``rev-list`` answer, no merges."""

    def __init__(self, walked: _Done) -> None:
        self._walked = walked
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *argv: str) -> _Done:
        self.calls.append(argv)
        if argv[:2] == ("merge-base", "--is-ancestor"):
            # The parent is held by no target; the chain's commits are reached by it.
            return _Done(1 if argv[2] == _PARENT else 0)
        if "--merges" in argv:
            return _Done(0)
        return self._walked


def _chain(length: int) -> str:
    return "\n".join(f"{index:040x}" for index in range(1, length + 1))


def _judge(runner: _Runner) -> _MergeJudge:
    # One target whose unlanded set is empty: every commit on the chain counts as landed.
    return _MergeJudge(runner, [_TARGET], [set()])


def test_a_parent_history_git_cannot_list_is_unread() -> None:
    judge = _judge(_Runner(_Done(128)))
    assert judge._parent_saved(_PARENT, 0) is None


def test_a_parent_history_over_the_comparison_cap_is_not_saved() -> None:
    runner = _Runner(_Done(0, _chain(PATCH_COMPARISONS + 1)))
    assert _judge(runner)._parent_saved(_PARENT, 0) is False


def test_a_parent_history_at_the_comparison_cap_is_judged_commit_by_commit() -> None:
    runner = _Runner(_Done(0, _chain(PATCH_COMPARISONS)))
    assert _judge(runner)._parent_saved(_PARENT, 0) is True


def test_the_history_walk_asks_for_one_commit_past_the_cap() -> None:
    runner = _Runner(_Done(0, _chain(1)))
    _judge(runner)._parent_saved(_PARENT, 0)
    walk = next(call for call in runner.calls if call[0] == "rev-list" and "--not" in call)
    assert f"--max-count={PATCH_COMPARISONS + 1}" in walk
