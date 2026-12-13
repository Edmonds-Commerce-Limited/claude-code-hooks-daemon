"""``facts_for_state`` hands the existing predicates to the one verdict (Plan 00646 Task 2.1)."""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Sequence
from pathlib import Path

from claude_code_hooks_daemon.core import agent_ownership
from claude_code_hooks_daemon.core.worktree_judging import facts_for_state, tip_on_a_remote
from claude_code_hooks_daemon.core.worktree_reaping import MINIMUM_AGE_SECONDS, WorktreeState
from claude_code_hooks_daemon.core.worktree_side import WorktreeSide
from claude_code_hooks_daemon.core.worktree_verdict import (
    KeepReason,
    VerdictKind,
    WorktreeVerdict,
    judge_worktree,
)

_NO_HOLDS = agent_ownership.RunningHolds(branches=frozenset(), worktrees=frozenset())


def _state(path: Path, *, ahead: int = 0) -> WorktreeState:
    return WorktreeState(
        name="wt",
        path=path,
        branch="wt",
        uncommitted_paths=(),
        commits_ahead_of_base=ahead,
        unlanded_patches=0,
        live_process_pids=(),
        age_seconds=MINIMUM_AGE_SECONDS + 1,
    )


def _no_blockers(_path: Path) -> Sequence[str]:
    return ()


def test_a_clean_unheld_worktree_is_removable() -> None:
    facts = facts_for_state(
        _state(Path("/repo/.claude/worktrees/wt")),
        holds=_NO_HOLDS,
        locked_paths=frozenset(),
        liveness_known=True,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    assert judge_worktree(facts).kind is VerdictKind.REMOVE


def _judged_at_side(side: WorktreeSide) -> WorktreeVerdict:
    state = dataclasses.replace(_state(Path("/repo/.claude/worktrees/wt")), side=side)
    return judge_worktree(
        facts_for_state(
            state,
            holds=_NO_HOLDS,
            locked_paths=frozenset(),
            liveness_known=True,
            blockers=_no_blockers,
            unstarted=lambda: None,
        )
    )


def test_a_worktree_the_other_side_made_is_foreign_side() -> None:
    for side in (WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE):
        verdict = _judged_at_side(side)
        assert verdict.kind is VerdictKind.HUMAN
        assert verdict.foreign_side


def test_a_worktree_whose_directory_is_gone_is_for_a_human_not_foreign_side() -> None:
    verdict = _judged_at_side(WorktreeSide.TRULY_GONE)
    assert verdict.kind is VerdictKind.HUMAN
    assert not verdict.foreign_side
    assert "its directory is gone" in verdict.detail


def test_an_unreadable_worktree_list_is_for_a_human() -> None:
    facts = facts_for_state(
        _state(Path("/repo/.claude/worktrees/wt")),
        holds=_NO_HOLDS,
        locked_paths=None,
        liveness_known=True,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    verdict = judge_worktree(facts)
    assert verdict.kind is VerdictKind.HUMAN
    assert "lock cannot be ruled out" in verdict.detail


def test_an_unreadable_work_queue_is_for_a_human() -> None:
    facts = facts_for_state(
        _state(Path("/repo/.claude/worktrees/wt")),
        holds=None,
        locked_paths=frozenset(),
        liveness_known=True,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    verdict = judge_worktree(facts)
    assert verdict.kind is VerdictKind.HUMAN
    assert "work queue" in verdict.detail


def test_an_unreadable_process_table_is_for_a_human() -> None:
    facts = facts_for_state(
        _state(Path("/repo/.claude/worktrees/wt")),
        holds=_NO_HOLDS,
        locked_paths=frozenset(),
        liveness_known=False,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    assert judge_worktree(facts).detail.startswith("liveness unknown")


def test_a_locked_worktree_is_kept_as_live() -> None:
    path = Path("/repo/.claude/worktrees/wt")
    facts = facts_for_state(
        _state(path),
        holds=_NO_HOLDS,
        locked_paths=frozenset({path}),
        liveness_known=True,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    verdict = judge_worktree(facts)
    assert verdict.keep is KeepReason.LIVE_PROCESS


def test_the_blockers_are_read_for_the_path_of_the_state() -> None:
    seen: list[Path] = []

    def blockers(path: Path) -> Sequence[str]:
        seen.append(path)
        return ("notes.md",)

    path = Path("/repo/.claude/worktrees/wt")
    facts = facts_for_state(
        _state(path),
        holds=_NO_HOLDS,
        locked_paths=frozenset(),
        liveness_known=True,
        blockers=blockers,
        unstarted=lambda: None,
    )
    verdict = judge_worktree(facts)
    assert verdict.keep is KeepReason.DIRTY
    assert seen == [path]
    assert "notes.md" in verdict.detail


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def test_commits_no_remote_holds_are_kept_as_unpushed(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.email", "t@example.com"),
        ("config", "user.name", "T"),
        ("commit", "-q", "--allow-empty", "-m", "base"),
        ("remote", "add", "origin", str(bare)),
        ("push", "-q", "origin", "main"),
        ("commit", "-q", "--allow-empty", "-m", "ahead"),
    ):
        _git(repo, *args)
    assert tip_on_a_remote(repo) is False
    facts = facts_for_state(
        _state(repo, ahead=1),
        holds=_NO_HOLDS,
        locked_paths=frozenset(),
        liveness_known=True,
        blockers=_no_blockers,
        unstarted=lambda: None,
    )
    assert judge_worktree(facts).keep is KeepReason.UNPUSHED
    _git(repo, "push", "-q", "origin", "main")
    assert tip_on_a_remote(repo) is True
    assert judge_worktree(facts).keep is KeepReason.UNMERGED
