"""The scratch sweep releases a detached worktree it can lose nothing of (N880).

Sweep: the row verdict and reasons. Apply: the entry is archived first, its loose files
included, and only then are the registrations of the archived worktrees pruned.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore
from claude_code_hooks_daemon.core.scratch_archive_apply import (
    OUTCOME_ARCHIVED,
    ApplyFacts,
    ApplyResult,
    ApplySettings,
    apply_sweep,
)
from claude_code_hooks_daemon.core.scratch_archive_pack import find_gnu_tar
from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, LivenessInputs
from claude_code_hooks_daemon.core.scratch_repos import build_project_git
from claude_code_hooks_daemon.core.scratch_sweep import SweepReport, run_sweep
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.core.scratch_worktree_release import WorktreeRelease
from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git

_DAY = 86400.0
_RETENTION = {"DISPOSABLE": 12.0, "UNCERTAIN": 168.0}
_CLOCK = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _now() -> float:
    # ctime cannot be set, so the injected clock sits well past the real ctimes.
    return time.time() + 3 * _DAY


def _sweep(gp: GitProject, now: float) -> SweepReport:
    config = ScratchConfig()
    return run_sweep(
        resolve_sweep_root(
            gp.tree.root,
            project_root=gp.project,
            config=config,
            reference_roots=("untracked/repos",),
        ),
        config=config,
        now=now,
        budget=WalkBudget(seconds=60, max_inodes=10_000),
        inputs=LivenessInputs(
            cwds={1: Path("/elsewhere")},
            background=BackgroundRecords((), ""),
            min_age_minutes=30,
            now=now,
        ),
        project_root=gp.project,
        project_git=build_project_git(gp.project, remote="origin", default_branch="main"),
    )


def _age(gp: GitProject, now: float) -> None:
    for path in gp.tree.root.iterdir():
        gp.tree.set_tree_mtime(path.name, now - 2 * _DAY)


def _detached(gp: GitProject, rel: str) -> Path:
    target = gp.tree.root / rel
    git(gp.project, "worktree", "add", "-q", "--detach", str(target))
    return target


def _listed(gp: GitProject) -> str:
    return git(gp.project, "worktree", "list", "--porcelain")


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    return build_git_project(tmp_path)


class TestSweepRow:
    def test_an_old_clean_detached_worktree_is_actionable_and_says_it_is_released(
        self, gp: GitProject
    ) -> None:
        _detached(gp, "wt")
        now = _now()
        _age(gp, now)
        (row,) = _sweep(gp, now).rows
        assert row.verdict.value == "UNCERTAIN"
        assert row.releasable_worktrees == ("wt",)
        assert any("archived first" in reason and "worktree" in reason for reason in row.reasons)

    def test_a_young_detached_worktree_is_still_held_by_its_ttl(self, gp: GitProject) -> None:
        _detached(gp, "wt")
        (row,) = _sweep(gp, _now() - 3 * _DAY).rows
        assert row.verdict.value == "LIVE"

    def test_a_detached_worktree_on_an_unheld_commit_stays_protected_with_the_fix(
        self, gp: GitProject
    ) -> None:
        commit_file(_detached(gp, "wt"), "work.txt", "unpushed\n", "unheld")
        now = _now()
        _age(gp, now)
        (row,) = _sweep(gp, now).rows
        assert row.verdict.value == "PROTECTED"
        assert row.releasable_worktrees == ()
        assert "git branch" in " ".join(row.reasons)

    def test_a_worktree_with_a_branch_stays_protected_and_names_branch_sweep(
        self, gp: GitProject
    ) -> None:
        gp.worktree("wt", "wt-branch")
        now = _now()
        _age(gp, now)
        (row,) = _sweep(gp, now).rows
        assert row.verdict.value == "PROTECTED"
        assert "branch-sweep" in " ".join(row.reasons)


class _Released:
    """Counts what the apply step asks to release; ``real`` runs the project's own steps."""

    def __init__(self, gp: GitProject, *, real: bool, fail_mark: bool = False) -> None:
        self.calls = 0
        self.marked: list[Path] = []
        self._gp = gp
        self._real = real
        self._fail_mark = fail_mark
        self._real_release = WorktreeRelease(gp.project)
        self.listed_when_called = ""

    def mark(self, worktree: Path) -> None:
        if self._fail_mark:
            raise OSError("marker not writable")
        assert worktree.exists(), "the worktree is marked while its tree still exists"
        self.marked.append(worktree)
        if self._real:
            self._real_release.mark(worktree)

    def prune(self) -> str:
        self.calls += 1
        self.listed_when_called = _listed(self._gp)
        return self._real_release.prune() if self._real else "noted"


def _apply(gp: GitProject, now: float, released: _Released) -> ApplyResult:
    store_root = gp.project / "untracked" / "scratch-archive"
    facts = ApplyFacts(
        classify=lambda: _sweep(gp, now),
        entry_live=lambda name: False,
        referenced=lambda name: False,
    )
    settings = ApplySettings(
        root=gp.tree.root,
        original_prefix="untracked/scratch",
        checkout=str(gp.project),
        tar=find_gnu_tar(),
        max_inodes=100_000,
        retention_hours=_RETENTION,
        clock=lambda: _CLOCK,
        release_worktrees=released,
    )
    with ArchiveStore.open(store_root) as store, store.lock():
        return apply_sweep(store, facts, settings)


class TestApply:
    def test_the_loose_files_are_archived_then_the_registration_is_pruned(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, "wt")
        (target / "untracked").mkdir()
        (target / "untracked" / "measurements.txt").write_text("keep me\n")
        now = _now()
        _age(gp, now)
        released = _Released(gp, real=True)
        result = _apply(gp, now, released)
        (outcome,) = result.entries
        assert outcome.outcome == OUTCOME_ARCHIVED
        assert outcome.archive_id
        assert not target.exists()
        assert released.calls == 1
        assert str(target) not in _listed(gp)
        assert any("pruned" in note for note in result.notes)

    def test_the_prune_runs_after_the_tree_is_gone_never_before(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        now = _now()
        _age(gp, now)
        released = _Released(gp, real=False)
        _apply(gp, now, released)
        assert released.calls == 1
        # Still listed (as prunable) when asked: the apply step removed the tree, not git.
        assert str(target) in released.listed_when_called
        assert not target.exists()

    def test_an_entry_whose_worktree_cannot_be_marked_is_not_archived(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        now = _now()
        _age(gp, now)
        released = _Released(gp, real=False, fail_mark=True)
        result = _apply(gp, now, released)
        (outcome,) = result.entries
        assert outcome.outcome == "refused"
        assert "not marked" in outcome.reason
        assert target.exists()
        assert released.calls == 0

    def test_nothing_is_released_for_an_entry_that_was_not_archived(self, gp: GitProject) -> None:
        gp.worktree("wt", "wt-branch")
        now = _now()
        _age(gp, now)
        released = _Released(gp, real=False)
        result = _apply(gp, now, released)
        assert [outcome.outcome for outcome in result.entries] == ["not-actionable"]
        assert released.calls == 0

    def test_it_is_asked_once_for_several_archived_worktrees(self, gp: GitProject) -> None:
        _detached(gp, "a")
        _detached(gp, "b")
        now = _now()
        _age(gp, now)
        released = _Released(gp, real=False)
        result = _apply(gp, now, released)
        assert [outcome.outcome for outcome in result.entries] == [OUTCOME_ARCHIVED] * 2
        assert released.calls == 1
