"""The reaper's branch delete goes through the one delete decision, not a bare ``branch -d``."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.worktree_reaping import decided_branch_delete

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd``; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin with one commit pushed, and a branch at that commit."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    git(work, "checkout", "-B", "main")
    (work / "a.txt").write_text("a")
    git(work, "add", "a.txt")
    git(work, "commit", "-m", "a")
    git(work, "push", "-u", "origin", "main")
    git(work, "branch", "agent-aaa-111")
    return work


def _exists(repo: Path, name: str) -> bool:
    return bool(git(repo, "branch", "--list", name))


def test_a_ledgered_branch_with_no_commits_ahead_is_kept(clone: Path) -> None:
    add_active_wip(clone, "agent-aaa-111", "seat", "keep it")
    reason = decided_branch_delete(clone, "agent-aaa-111")
    assert reason is not None
    assert "active wip" in reason
    assert _exists(clone, "agent-aaa-111")


def test_an_unledgered_branch_with_no_commits_ahead_is_deleted(clone: Path) -> None:
    assert decided_branch_delete(clone, "agent-aaa-111") is None
    assert not _exists(clone, "agent-aaa-111")


def test_a_protected_name_is_kept(clone: Path) -> None:
    git(clone, "branch", "develop")
    reason = decided_branch_delete(clone, "develop")
    assert reason is not None
    assert _exists(clone, "develop")
