"""One keep rule for release lines: the decision's, applied by every automatic route.

``release/*`` is not a protected name by default. It is kept until the LIVE default holds
it by ancestry, and every wrapper defers to the decision, so a merged release line is
cleaned locally and on the remote, an unmerged one is kept on both, and no worktree is
detached for a branch the decision will then refuse.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    delete_if_merged,
    delete_remote_branches,
    release_kept_branch,
)

_ELSEWHERE = {1: Path("/")}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


class _Setup:
    """A clone with a bare origin and a pushed ``release/x`` carrying one commit."""

    def __init__(self, tmp_path: Path, *, merged: bool, checked_out: bool = False) -> None:
        self.origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.repo = tmp_path / "repo"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True)
        _git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text("untracked/\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "push", "-q", "-u", "origin", "main")
        self.worktree = tmp_path / "wt"
        _git(self.repo, "worktree", "add", "-q", "-b", "release/x", str(self.worktree))
        (self.worktree / "r.txt").write_text("r\n", encoding="utf-8")
        _git(self.worktree, "add", "r.txt")
        _git(self.worktree, "commit", "-q", "-m", "release work")
        _git(self.worktree, "push", "-q", "origin", "release/x")
        if merged:
            _git(self.worktree, "push", "-q", "origin", "release/x:main")
        _git(self.repo, "fetch", "-q", "origin")
        if not checked_out:
            _git(self.repo, "worktree", "remove", "--force", str(self.worktree))
        self.config = BranchesConfig()

    def local(self) -> str:
        return _git(self.repo, "branch", "--list", "release/x")

    def remote(self) -> str:
        return _git(self.origin, "branch", "--list", "release/x")


class TestTheDefaultNoLongerProtectsReleaseLines:
    def test_release_glob_is_not_a_protected_name(self) -> None:
        assert "release/*" not in BranchesConfig().protected_names


class TestMergedReleaseLineIsCleaned:
    def test_local_branch_is_deleted(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=True)
        report = delete_if_merged(s.repo, "release/x", config=s.config, default="main")
        assert report.deleted == ("release/x",)
        assert s.local() == ""

    def test_remote_branch_is_deleted(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=True)
        report = delete_remote_branches(s.repo, s.config, "main", ["release/x"])
        assert report.deleted_remote == ("origin/release/x",)
        assert s.remote() == ""


class TestUnmergedReleaseLineIsKept:
    def test_local_branch_is_kept(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=False)
        report = delete_if_merged(s.repo, "release/x", config=s.config, default="main")
        assert report.deleted == ()
        assert s.local() != ""

    def test_remote_branch_is_kept(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=False)
        report = delete_remote_branches(s.repo, s.config, "main", ["release/x"])
        assert report.deleted_remote == ()
        assert s.remote() != ""

    def test_checked_out_branch_is_never_detached(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=False, checked_out=True)
        note = release_kept_branch(
            s.repo,
            s.worktree,
            config=s.config,
            default="main",
            process_cwds=lambda: _ELSEWHERE,
        )
        assert note is None
        assert _git(s.worktree, "symbolic-ref", "-q", "HEAD") == "refs/heads/release/x"
        assert s.local() != ""


class TestMergedCheckedOutReleaseLine:
    def test_it_is_detached_and_deleted_in_one_step(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merged=True, checked_out=True)
        note = release_kept_branch(
            s.repo,
            s.worktree,
            config=s.config,
            default="main",
            process_cwds=lambda: _ELSEWHERE,
        )
        assert note is not None and "branch release/x deleted" in note
        assert s.local() == ""
