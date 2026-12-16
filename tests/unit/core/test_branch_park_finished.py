"""branch-park refuses a branch that is already finished work (issue 224).

Finished means the tip is an ancestor of the live remote default, or of the live
remote copy of a declared integration line. A park writes a marker commit that moves
the tip off the default, so on finished work it only makes the branch harder to delete.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_park import (
    BranchParkError,
    ParkResult,
    park_branch,
    read_park_record,
)
from tests.support.git_fixtures import git_setup_timeout

_REASON = "waiting on a review"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _remote_tip(repo: Path, name: str) -> str:
    return _git(repo, "ls-remote", "origin", f"refs/heads/{name}").split()[0]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
        check=True,
        timeout=git_setup_timeout(),
    )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _work_branch(root: Path, name: str) -> str:
    """Create ``name`` with one commit, push it, and return to main."""
    _git(root, "checkout", "-q", "-b", name, "main")
    (root / f"{name.replace('/', '_')}.txt").write_text("x")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"work on {name}")
    _git(root, "push", "-q", "-u", "origin", name)
    _git(root, "checkout", "-q", "main")
    return _git(root, "rev-parse", name)


def _merge_into(root: Path, target: str, name: str) -> None:
    """Merge ``name`` into ``target`` (creating ``target`` from main) and push it."""
    existing = _git(root, "branch", "--list", target)
    if existing:
        _git(root, "checkout", "-q", target)
    else:
        _git(root, "checkout", "-q", "-b", target, "main")
    _git(root, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(root, "push", "-q", "-u", "origin", target)
    _git(root, "checkout", "-q", "main")


def _park(root: Path, name: str, branches: BranchesConfig, *, clear: bool = False) -> ParkResult:
    return park_branch(
        root,
        name,
        reason=None if clear else _REASON,
        remote="origin",
        clear=clear,
        branches=branches,
    )


class TestFinishedBranchIsRefused:
    def test_merged_into_the_default_refuses_and_writes_nothing(self, repo: Path) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        remote_before = _remote_tip(repo, "work")

        with pytest.raises(BranchParkError) as caught:
            _park(repo, "work", BranchesConfig())

        message = str(caught.value)
        assert "work" in message
        assert "main" in message
        assert "delete-branch work" in message
        assert "worktree-reap" in message
        assert _git(repo, "rev-parse", "work") == tip
        assert _remote_tip(repo, "work") == remote_before == tip
        assert read_park_record(repo, "work") is None

    def test_merged_into_a_pushed_declared_line_only_refuses(self, repo: Path) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "integ/one", "work")

        with pytest.raises(BranchParkError) as caught:
            _park(repo, "work", BranchesConfig(integration_lines=["integ/*"]))

        assert "integ/one" in str(caught.value)
        assert _git(repo, "rev-parse", "work") == tip
        assert _remote_tip(repo, "work") == tip

    def test_remote_only_merged_branch_refuses(self, repo: Path) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        _git(repo, "branch", "-q", "-D", "work")

        with pytest.raises(BranchParkError):
            _park(repo, "work", BranchesConfig())

        assert _remote_tip(repo, "work") == tip


def _local_branch(root: Path, name: str) -> str:
    """Create ``name`` with one commit and never push it; return to main."""
    _git(root, "checkout", "-q", "-b", name, "main")
    (root / f"{name}.txt").write_text("x")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"work on {name}")
    _git(root, "checkout", "-q", "main")
    return _git(root, "rev-parse", name)


class TestNoLiveRemoteCopy:
    def test_merged_then_remote_branch_deleted_refuses_without_recreating_it(
        self, repo: Path
    ) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        _git(repo, "push", "-q", "origin", "--delete", "work")
        _git(repo, "fetch", "-q", "--prune", "origin")

        with pytest.raises(BranchParkError) as caught:
            _park(repo, "work", BranchesConfig())

        assert "delete-branch work" in str(caught.value)
        assert _git(repo, "rev-parse", "work") == tip
        assert _git(repo, "ls-remote", "origin", "refs/heads/work") == ""

    def test_never_pushed_with_tip_in_the_default_refuses(self, repo: Path) -> None:
        tip = _local_branch(repo, "work")
        _merge_into(repo, "main", "work")

        with pytest.raises(BranchParkError):
            _park(repo, "work", BranchesConfig())

        assert _git(repo, "rev-parse", "work") == tip
        assert _git(repo, "ls-remote", "origin", "refs/heads/work") == ""

    def test_stale_merged_tip_with_a_live_remote_copy_is_not_refused(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """A live remote copy with newer commits means the work is not finished: park."""
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        other = tmp_path / "other"
        _git(repo, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        _git(other, "config", "user.email", "o@example.com")
        _git(other, "config", "user.name", "Other")
        _git(other, "checkout", "-q", "work")
        (other / "more.txt").write_text("more")
        _git(other, "add", "-A")
        _git(other, "commit", "-q", "-m", "newer unmerged work")
        _git(other, "push", "-q", "origin", "work")

        result = _park(repo, "work", BranchesConfig())

        assert result.sha != tip
        assert read_park_record(repo, "work") is not None

    def test_never_pushed_unmerged_parks_as_today(self, repo: Path) -> None:
        tip = _local_branch(repo, "work")

        result = _park(repo, "work", BranchesConfig())

        assert result.sha != tip
        assert read_park_record(repo, "work") is not None

    def test_clear_of_a_merged_branch_with_no_remote_copy_writes_no_commit(
        self, repo: Path
    ) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        _git(repo, "push", "-q", "origin", "--delete", "work")
        _git(repo, "fetch", "-q", "--prune", "origin")

        result = _park(repo, "work", BranchesConfig(), clear=True)

        assert result.sha == tip
        assert result.finished_by is not None
        assert _git(repo, "rev-parse", "work") == tip


class TestCheckedOutRefusal:
    def test_a_checked_out_branch_is_pointed_at_reap_or_switching_away(self, repo: Path) -> None:
        _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        _git(repo, "checkout", "-q", "work")

        with pytest.raises(BranchParkError) as caught:
            _park(repo, "work", BranchesConfig())

        message = str(caught.value)
        assert "checked out" in message
        assert "switch away" in message
        assert "worktree-reap" in message


class TestUnfinishedBranchParksAsToday:
    def test_merged_into_an_undeclared_line_only_parks(self, repo: Path) -> None:
        tip = _work_branch(repo, "work")
        _merge_into(repo, "integ/one", "work")

        result = _park(repo, "work", BranchesConfig())

        assert result.sha != tip
        assert result.pushed is True
        assert _remote_tip(repo, "work") == result.sha

    def test_unmerged_parks(self, repo: Path) -> None:
        tip = _work_branch(repo, "work")

        result = _park(repo, "work", BranchesConfig())

        assert result.sha != tip
        assert result.pushed is True
        assert read_park_record(repo, "work") is not None

    def test_unreadable_remote_parks_because_a_pause_loses_nothing(self, repo: Path) -> None:
        """Doubt about the merge state must not block a park."""
        tip = _work_branch(repo, "work")
        _merge_into(repo, "main", "work")
        _git(repo, "remote", "set-url", "origin", str(repo.parent / "gone.git"))

        result = park_branch(
            repo,
            "work",
            reason=_REASON,
            remote="origin",
            push=False,
            branches=BranchesConfig(),
        )

        assert result.sha != tip
        assert read_park_record(repo, "work") is not None


class TestClearOnFinishedBranch:
    def test_clear_writes_no_marker_commit_and_drops_the_record(self, repo: Path) -> None:
        _work_branch(repo, "work")
        parked = _park(repo, "work", BranchesConfig())
        _merge_into(repo, "main", "work")
        assert read_park_record(repo, "work") is not None

        result = _park(repo, "work", BranchesConfig(), clear=True)

        assert result.sha == parked.sha
        assert _git(repo, "rev-parse", "work") == parked.sha
        assert _remote_tip(repo, "work") == parked.sha
        assert read_park_record(repo, "work") is None
        assert result.finished_by == "main"
        assert result.pushed is False
