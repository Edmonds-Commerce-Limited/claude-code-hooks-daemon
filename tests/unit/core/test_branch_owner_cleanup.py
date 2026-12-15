"""The owning seat's post-merge cleanup skips the worktree grace (Plan 00665 A1, A6c).

A merged, clean, not-live branch and its worktree go at once for the seat that merged
them. The periodic sweep of other sessions' work keeps the one-hour grace, and anything
unmerged, dirty, live or unreadable is kept.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_handover import handed_over, remove_handed_over
from claude_code_hooks_daemon.core.branch_hygiene_runner import (
    owner_cleanup_after_merge,
    sweep_handed_over,
)

_CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _idle(_branch: str, _worktree: Path | None) -> str | None:
    return None


def _live(_branch: str, _worktree: Path | None) -> str | None:
    return "an agent is working in it"


def _no_prs(_repo: Path) -> frozenset[str]:
    return frozenset()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _branch_with_worktree(repo: Path, tmp_path: Path, name: str) -> Path:
    """A pushed branch with one commit of its own, checked out in a linked worktree."""
    where = tmp_path / f"wt-{name}"
    _git(repo, "worktree", "add", "-q", "-b", name, str(where), "main")
    (where / f"{name}.txt").write_text(name, encoding="utf-8")
    _git(where, "add", f"{name}.txt")
    _git(where, "commit", "-q", "-m", name)
    _git(where, "push", "-q", "origin", name)
    return where


def _merge(repo: Path, name: str) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")


def _heads(repo: Path) -> str:
    return _git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")


def _remote_heads(repo: Path) -> str:
    return _git(repo, "ls-remote", "--heads", "origin")


class TestOwnerCleanup:
    def test_a_merged_clean_idle_branch_and_worktree_go_at_once(
        self, repo: Path, tmp_path: Path
    ) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")
        refs_before = set(_git(repo, "for-each-ref", "--format=%(refname)").splitlines())

        removal = owner_cleanup_after_merge(repo, _CONFIG, ["feat"], _no_prs, live_check=_idle)

        assert removal.local == ("feat",)
        assert removal.remote == ("origin/feat",)
        assert removal.worktrees == (where,)
        assert not where.exists()
        assert "feat" not in _heads(repo)
        assert "feat" not in _remote_heads(repo)
        assert "feat" not in _git(repo, "worktree", "list", "--porcelain")
        refs_after = set(_git(repo, "for-each-ref", "--format=%(refname)").splitlines())
        assert refs_after <= refs_before
        assert refs_before - refs_after >= {"refs/heads/feat"}

    def test_the_periodic_sweep_keeps_a_recently_used_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")

        removal = sweep_handed_over(repo, _CONFIG, _no_prs, live_check=_idle)

        assert removal.local == ()
        assert where.exists()
        assert any("grace" in line for line in removal.kept)

    def test_remove_handed_over_keeps_the_grace_by_default(
        self, repo: Path, tmp_path: Path
    ) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")
        found = handed_over(repo, _CONFIG, "main")
        removal = remove_handed_over(repo, _CONFIG, "main", found, live_check=_idle)
        assert removal.worktrees == ()
        assert where.exists()

    def test_an_unmerged_branch_is_kept(self, repo: Path, tmp_path: Path) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        removal = owner_cleanup_after_merge(repo, _CONFIG, ["feat"], _no_prs, live_check=_idle)
        assert removal.local == ()
        assert removal.remote == ()
        assert where.exists()
        assert "feat" in _heads(repo)
        assert "feat" in _remote_heads(repo)

    def test_a_dirty_worktree_is_kept(self, repo: Path, tmp_path: Path) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")
        (where / "dirty.txt").write_text("work", encoding="utf-8")
        removal = owner_cleanup_after_merge(repo, _CONFIG, ["feat"], _no_prs, live_check=_idle)
        assert removal.local == ()
        assert (where / "dirty.txt").exists()
        assert "feat" in _heads(repo)

    def test_a_live_branch_is_kept_whole(self, repo: Path, tmp_path: Path) -> None:
        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")
        removal = owner_cleanup_after_merge(repo, _CONFIG, ["feat"], _no_prs, live_check=_live)
        assert removal.local == ()
        assert removal.remote == ()
        assert where.exists()
        assert "feat" in _remote_heads(repo)
        assert any("working in it" in line for line in removal.kept)

    def test_a_branch_not_named_is_left_alone(self, repo: Path, tmp_path: Path) -> None:
        _branch_with_worktree(repo, tmp_path, "mine")
        other = _branch_with_worktree(repo, tmp_path, "theirs")
        _merge(repo, "mine")
        _merge(repo, "theirs")
        removal = owner_cleanup_after_merge(repo, _CONFIG, ["mine"], _no_prs, live_check=_idle)
        assert removal.local == ("mine",)
        assert other.exists()
        assert "theirs" in _heads(repo)

    def test_unreadable_pull_requests_keep_everything(self, repo: Path, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.github_issue_validity import GhError

        def unreadable(_repo: Path) -> frozenset[str]:
            raise GhError("gh is unavailable")

        where = _branch_with_worktree(repo, tmp_path, "feat")
        _merge(repo, "feat")
        removal = owner_cleanup_after_merge(repo, _CONFIG, ["feat"], unreadable, live_check=_idle)
        assert removal.local == ()
        assert where.exists()

    def test_nothing_to_clean_is_a_no_op(self, repo: Path) -> None:
        removal = owner_cleanup_after_merge(repo, _CONFIG, [], _no_prs, live_check=_idle)
        assert removal.local == () and removal.worktrees == ()


class TestForeignClonesAreNotPools:
    """A6c: a nested foreign clone is no pool member and the sweep never touches it."""

    def _foreign_clone(self, tmp_path: Path, where: Path) -> str:
        origin = tmp_path / f"origin-{where.name}"
        origin.mkdir()
        _git(origin, "init", "-q", "-b", "main")
        _git(origin, "config", "user.email", "t@example.com")
        _git(origin, "config", "user.name", "t")
        _git(origin, "commit", "-q", "--allow-empty", "-m", "root")
        for name in ("alpha", "beta"):
            _git(origin, "checkout", "-q", "-b", name, "main")
            _git(origin, "commit", "-q", "--allow-empty", "-m", name)
        _git(origin, "checkout", "-q", "main")
        where.parent.mkdir(parents=True, exist_ok=True)
        _git(tmp_path, "clone", "-q", str(origin), str(where))
        for name in ("alpha", "beta"):
            _git(where, "branch", name, f"origin/{name}")
        return _git(where, "for-each-ref", "--format=%(refname) %(objectname)")

    def test_pools_and_sweep_ignore_nested_clones(self, repo: Path, tmp_path: Path) -> None:
        _branch_with_worktree(repo, tmp_path, "open-work")
        before = read_pools(repo, _CONFIG).counts

        vendor = repo / "vendor" / "lib"
        harness = repo / ".claude" / "worktrees" / "agent-x"
        snapshots = {path: self._foreign_clone(tmp_path, path) for path in (vendor, harness)}

        after = read_pools(repo, _CONFIG)
        assert after.counts == before
        names = {work.name for works in after.groups.values() for work in works}
        assert not names & {"alpha", "beta"}

        main_refs = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
        sweep_handed_over(repo, _CONFIG, _no_prs, live_check=_idle)
        owner_cleanup_after_merge(repo, _CONFIG, ["alpha", "beta"], _no_prs, live_check=_idle)

        assert _git(repo, "for-each-ref", "--format=%(refname) %(objectname)") == main_refs
        for path, snapshot in snapshots.items():
            now = _git(path, "for-each-ref", "--format=%(refname) %(objectname)")
            assert now == snapshot
