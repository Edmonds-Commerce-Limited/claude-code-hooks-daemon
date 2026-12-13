"""``branch-park`` never publishes a branch that was never published (Plan 00665, M2)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_park import park_branch
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _has_ref(repo: Path, ref: str) -> bool:
    found = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return found.returncode == 0


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone with origin and a second bare remote ``other``; ``main`` is on origin."""
    for name in ("origin.git", "other.git"):
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / name)],
            check=True,
            timeout=git_setup_timeout(),
        )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "Tess")
    _git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(root, "remote", "add", "other", str(tmp_path / "other.git"))
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "origin", "main")
    return root


def _local_branch(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name)
    (repo / f"{name}.txt").write_text("x")
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name)
    _git(repo, "checkout", "-q", "main")


def _published(repo: Path, name: str, remote: str) -> None:
    _local_branch(repo, name)
    _git(repo, "push", "-q", remote, name)


def _on_remote(repo: Path, remote: str, name: str) -> bool:
    return _has_ref(repo.parent / f"{remote}.git", f"refs/heads/{name}")


class TestUnpublishedBranch:
    def test_park_pushes_nothing_and_says_why(self, repo: Path) -> None:
        _local_branch(repo, "work")
        result = park_branch(repo, "work", reason="waiting", remote="origin")
        assert result.pushed is False and result.local_only is True
        assert result.push_error is None and result.retry_command is None
        assert result.note is not None and "no origin/work remote-tracking ref" in result.note
        assert not _on_remote(repo, "origin", "work")
        assert "Parked-Reason: waiting" in _git(repo, "log", "-1", "--format=%B", "work")

    def test_clear_pushes_nothing_and_says_why(self, repo: Path) -> None:
        _local_branch(repo, "work")
        park_branch(repo, "work", reason="waiting", remote="origin")
        result = park_branch(repo, "work", reason=None, remote="origin", clear=True)
        assert result.pushed is False and result.note is not None
        assert not _on_remote(repo, "origin", "work")
        assert "Unparked:" in _git(repo, "log", "-1", "--format=%B", "work")


class TestPushRemoteResolution:
    def test_a_push_remote_that_is_not_configured_receives_nothing(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        tip = _git(repo, "rev-parse", "origin/work")
        _git(repo, "config", "branch.work.pushremote", "no-public-push")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is False and result.local_only is True
        assert result.note is not None and "no-public-push" in result.note
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == tip
        assert _git(repo, "rev-parse", "work") == result.sha != tip

    def test_the_branch_push_remote_wins_over_the_configured_remote(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        _git(repo, "push", "-q", "other", "work")
        origin_tip = _git(repo, "rev-parse", "origin/work")
        _git(repo, "config", "branch.work.pushRemote", "other")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is True
        assert _git(repo.parent / "other.git", "rev-parse", "refs/heads/work") == result.sha
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == origin_tip

    def test_push_default_applies_when_the_branch_has_no_push_remote(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        _git(repo, "push", "-q", "other", "work")
        origin_tip = _git(repo, "rev-parse", "origin/work")
        _git(repo, "config", "remote.pushDefault", "other")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is True
        assert _git(repo.parent / "other.git", "rev-parse", "refs/heads/work") == result.sha
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == origin_tip

    def test_a_configured_push_remote_the_branch_never_reached_receives_nothing(
        self, repo: Path
    ) -> None:
        _published(repo, "work", "origin")
        _git(repo, "config", "branch.work.pushRemote", "other")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is False and result.note is not None
        assert not _on_remote(repo, "other", "work")

    def test_a_published_branch_still_pushes_to_the_configured_remote(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is True and result.note is None
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == result.sha


class TestRemoteOnlyBranch:
    def test_obeys_a_push_remote_that_is_not_configured(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        old = _git(repo, "rev-parse", "origin/work")
        _git(repo, "branch", "-D", "work")
        _git(repo, "config", "branch.work.pushRemote", "no-public-push")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is False and result.local_only is True
        assert result.note is not None and "no-public-push" in result.note
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == old
        assert _git(repo, "rev-parse", "refs/heads/work") == result.sha
        assert "Parked-Reason: r" in _git(repo, "log", "-1", "--format=%B", "work")

    def test_pushes_to_its_own_push_remote_where_it_is_published(self, repo: Path) -> None:
        _published(repo, "work", "origin")
        _git(repo, "push", "-q", "other", "work")
        _git(repo, "fetch", "-q", "other")
        origin_tip = _git(repo, "rev-parse", "origin/work")
        _git(repo, "branch", "-D", "work")
        _git(repo, "config", "branch.work.pushRemote", "other")
        result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is True
        assert _git(repo.parent / "other.git", "rev-parse", "refs/heads/work") == result.sha
        assert _git(repo, "rev-parse", "other/work") == result.sha
        assert _git(repo.parent / "origin.git", "rev-parse", "refs/heads/work") == origin_tip
