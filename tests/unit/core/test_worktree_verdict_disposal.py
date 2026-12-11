"""The verdict on a worktree whose blockers are disposable leftovers (Plan 00657)."""

from __future__ import annotations

from collections.abc import Sequence

from claude_code_hooks_daemon.core.worktree_verdict import (
    KeepReason,
    VerdictKind,
    WorktreeFacts,
    judge_worktree,
)

_BLOCKERS = ("untracked/", ".claude/reports/")


def _facts(
    *,
    disposable: bool,
    scratch_only: bool = False,
    unstarted: str | None = None,
) -> WorktreeFacts:
    def disposable_fn(_found: Sequence[str]) -> bool:
        return disposable

    return WorktreeFacts(
        name="wt",
        problems=(),
        problems_text="",
        blockers=lambda: _BLOCKERS,
        scratch_only=lambda: scratch_only,
        describe_blockers=lambda found: ", ".join(found),
        unstarted=lambda: unstarted,
        unpushed=lambda: False,
        disposable=disposable_fn,
    )


def test_disposable_leftovers_make_the_worktree_removable_with_disposal_first() -> None:
    verdict = judge_worktree(_facts(disposable=True))
    assert verdict.kind is VerdictKind.REMOVE
    assert verdict.dispose_first is True
    assert verdict.scratch_first is False


def test_disposal_wins_over_the_archiving_route_for_scratch_only() -> None:
    verdict = judge_worktree(_facts(disposable=True, scratch_only=True))
    assert verdict.dispose_first is True
    assert verdict.scratch_first is False


def test_leftovers_that_are_not_disposable_still_keep_the_worktree() -> None:
    verdict = judge_worktree(_facts(disposable=False))
    assert verdict.kind is VerdictKind.KEEP
    assert verdict.keep is KeepReason.DIRTY
    assert verdict.dispose_first is False


def test_an_unstarted_branch_is_never_disposed() -> None:
    verdict = judge_worktree(_facts(disposable=True, unstarted="no commit ahead"))
    assert verdict.kind is VerdictKind.KEEP
    assert verdict.keep is KeepReason.YOUNG
