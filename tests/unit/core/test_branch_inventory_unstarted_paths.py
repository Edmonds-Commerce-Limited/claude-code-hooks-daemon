"""The paths around the just-created rule: rebases, no reflog, lines, budget, the remote.

Real repositories throughout; see ``test_branch_inventory_unstarted`` for the base rule.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep
from claude_code_hooks_daemon.core.branch_inventory import (
    BUDGET_REASON,
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)
from tests.support.git_fixtures import age_branch_reflog
from tests.unit.core.test_branch_inventory_unstarted import (
    _branches,
    _commit,
    _git,
    _reflog,
)

_CONFIG = BranchesConfig(default="main", unstarted_grace_hours=24)
_HOUR = 3600


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _commit(path, "base")
    return path


def _tree(repo: Path) -> Path:
    return repo.parent / "wt"


def _old_main_tip(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Advance main by an empty commit dated years ago (a quiet weekend, and then some)."""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00Z")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "old tip")
    monkeypatch.delenv("GIT_COMMITTER_DATE")


def _worktree_without_reflog(repo: Path, name: str) -> None:
    _git(
        repo,
        "-c",
        "core.logAllRefUpdates=false",
        "worktree",
        "add",
        "-q",
        "-b",
        name,
        str(_tree(repo)),
        "main",
    )
    assert not _reflog(repo, name).exists()


class TestRebasedEmptyBranch:
    def test_an_empty_branch_rebased_onto_a_newer_main_is_still_open(self, repo: Path) -> None:
        _git(repo, "worktree", "add", "-q", "-b", "fresh", str(_tree(repo)), "main")
        _commit(repo, "advance")
        _git(_tree(repo), "rebase", "-q", "main")
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert clean_sweep(repo, _CONFIG, dry_run=False).deleted == ()
        assert _tree(repo).exists()


class TestNoReflog:
    def test_a_worktree_branch_without_a_reflog_is_aged_by_its_worktree(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_main_tip(repo, monkeypatch)
        _worktree_without_reflog(repo, "fresh")
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert clean_sweep(repo, _CONFIG, dry_run=False).deleted == ()

    def test_an_old_worktree_without_a_reflog_is_merged(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_main_tip(repo, monkeypatch)
        _worktree_without_reflog(repo, "stale")
        admin = Path(_git(repo, "rev-parse", "--absolute-git-dir")) / "worktrees"
        then = time.time() - 48 * _HOUR
        for gitdir in admin.glob("*/gitdir"):
            os.utime(gitdir, (then, then))
        assert build_inventory(repo, _CONFIG).records["stale"].state == BranchState.MERGED_DEFAULT


class TestIntegrationLine:
    def test_a_branch_created_at_a_line_tip_is_open(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "-b", "release/1.0")
        _commit(repo, "line-work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "branch", "fresh", "release/1.0")
        config = BranchesConfig(default="main", integration_lines=["release/*"])
        record = build_inventory(repo, config).records["fresh"]
        assert record.state not in {BranchState.MERGED_LINE, BranchState.MERGED_DEFAULT}
        assert pool_of(record.state) == Pool.OPEN
        age_branch_reflog(repo, "fresh")
        assert build_inventory(repo, config).records["fresh"].state == BranchState.MERGED_LINE


class TestUnreadableOrSpent:
    def test_an_unreadable_reflog_keeps_the_branch_without_calling_it_just_created(
        self, repo: Path
    ) -> None:
        _git(repo, "branch", "odd")
        path = _reflog(repo, "odd")
        path.unlink()
        path.mkdir()
        record = build_inventory(repo, _CONFIG).records["odd"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert record.reason is not None
        assert "just created" not in record.reason

    def test_the_reftable_path_reads_through_git(self, repo: Path) -> None:
        (repo / ".git" / "reftable").mkdir()
        _git(repo, "branch", "fresh")
        _git(repo, "branch", "stale")
        age_branch_reflog(repo, "stale")
        records = build_inventory(repo, _CONFIG).records
        assert records["fresh"].state != BranchState.MERGED_DEFAULT
        assert records["stale"].state == BranchState.MERGED_DEFAULT

    def test_a_spent_budget_on_the_git_path_is_unclassified_with_the_budget_reason(
        self, repo: Path
    ) -> None:
        (repo / ".git" / "reftable").mkdir()
        _git(repo, "branch", "fresh")
        config = _CONFIG.model_copy(
            update={"sweep": _CONFIG.sweep.model_copy(update={"budget_ms": 0})}
        )
        record = build_inventory(repo, config).records["fresh"]
        assert record.state == BranchState.UNCLASSIFIED
        assert record.reason == BUDGET_REASON


class TestRemoteHalf:
    def test_a_pushed_new_branch_is_not_deleted_on_the_remote(self, repo: Path) -> None:
        bare = repo.parent / "remote.git"
        _git(repo.parent, "init", "-q", "--bare", "-b", "main", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "remote", "set-head", "origin", "main")
        _git(repo, "branch", "fresh")
        _git(repo, "push", "-q", "origin", "fresh")
        report = clean_sweep(repo, _CONFIG, dry_run=False, remote=True)
        assert report.deleted == ()
        assert report.deleted_remote == ()
        assert "fresh" in _git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
        assert "fresh" in _branches(repo)
