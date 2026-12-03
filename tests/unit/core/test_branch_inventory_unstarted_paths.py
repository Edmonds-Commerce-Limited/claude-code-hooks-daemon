"""The paths around the just-created rule: rebases, no reflog, lines, budget, the remote.

Real repositories throughout; see ``test_branch_inventory_unstarted`` for the base rule.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_inventory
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


def _age_ref_file(repo: Path, name: str, hours: int = 48) -> None:
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    then = time.time() - hours * _HOUR
    os.utime(common / "refs" / "heads" / name, (then, then))


class TestNoReflogNoWorktree:
    def test_a_young_loose_ref_is_open_even_on_a_quiet_main(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_main_tip(repo, monkeypatch)
        _git(repo, "-c", "core.logAllRefUpdates=false", "branch", "fresh")
        assert not _reflog(repo, "fresh").exists()
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert clean_sweep(repo, _CONFIG, dry_run=False).deleted == ()

    def test_an_old_loose_ref_is_merged(self, repo: Path) -> None:
        _git(repo, "-c", "core.logAllRefUpdates=false", "branch", "stale")
        _age_ref_file(repo, "stale")
        assert build_inventory(repo, _CONFIG).records["stale"].state == BranchState.MERGED_DEFAULT

    def test_a_packed_ref_falls_back_to_the_tip_commit_date(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_main_tip(repo, monkeypatch)
        _git(repo, "-c", "core.logAllRefUpdates=false", "branch", "packed")
        _git(repo, "pack-refs", "--all")
        assert build_inventory(repo, _CONFIG).records["packed"].state == BranchState.MERGED_DEFAULT


class TestUnlabelledAndPullRebase:
    def test_an_old_merged_branch_with_unlabelled_reflog_entries_is_swept(
        self, repo: Path
    ) -> None:
        _git(repo, "branch", "old")
        tip = _git(repo, "rev-parse", "main")
        _git(repo, "update-ref", "refs/heads/old", tip)
        _git(repo, "update-ref", "refs/heads/old", tip)
        age_branch_reflog(repo, "old")
        assert build_inventory(repo, _CONFIG).records["old"].state == BranchState.MERGED_DEFAULT
        assert "old" in clean_sweep(repo, _CONFIG, dry_run=False).deleted

    def test_a_pull_rebase_of_an_empty_branch_onto_a_rewritten_upstream_stays_open(
        self, repo: Path
    ) -> None:
        bare = repo.parent / "remote.git"
        _git(repo.parent, "init", "-q", "--bare", "-b", "main", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "worktree", "add", "-q", "-b", "fresh", str(_tree(repo)), "origin/main")
        _git(repo, "commit", "-q", "--amend", "-m", "rewritten base")
        _git(repo, "push", "-q", "-f", "origin", "main")
        _git(_tree(repo), "pull", "-q", "--rebase")
        assert "(finish)" in _reflog(repo, "fresh").read_text(encoding="utf-8")
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.state != BranchState.MERGED_DEFAULT


def _spy_run_git(
    monkeypatch: pytest.MonkeyPatch, *, fail_reflog: bool
) -> list[tuple[str, ...]]:
    """Wrap the inventory's ``run_git``: record the batched reflog reads, optionally fail them."""
    real = branch_inventory.run_git
    reads: list[tuple[str, ...]] = []

    def run(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("log", "-g"):
            reads.append(args)
            if fail_reflog:
                return subprocess.CompletedProcess(args, 128, "", "fatal: boom")
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(branch_inventory, "run_git", run)
    return reads


class TestUnreadableOrSpent:
    def test_a_young_branch_with_an_unreadable_reflog_is_open_and_labelled(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _spy_run_git(monkeypatch, fail_reflog=True)
        _git(repo, "branch", "odd")
        record = build_inventory(repo, _CONFIG).records["odd"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert record.reason is not None
        assert "unreadable" in record.reason
        assert "just created" not in record.reason

    def test_an_old_branch_with_an_unreadable_reflog_is_merged_not_held_forever(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _spy_run_git(monkeypatch, fail_reflog=True)
        _git(repo, "branch", "odd")
        _age_ref_file(repo, "odd")
        assert build_inventory(repo, _CONFIG).records["odd"].state == BranchState.MERGED_DEFAULT

    def test_the_reflogs_are_read_with_one_git_call(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reads = _spy_run_git(monkeypatch, fail_reflog=False)
        for name in ("a", "b", "c"):
            _git(repo, "branch", name)
        build_inventory(repo, _CONFIG)
        assert len(reads) == 1

    def test_a_spent_budget_is_unclassified_with_the_budget_reason(self, repo: Path) -> None:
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
