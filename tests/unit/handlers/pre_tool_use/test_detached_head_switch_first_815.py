"""A commit behind a switch to a local branch is made on that branch (GitHub #815)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.handlers.pre_tool_use.detached_head_commit_guard import (
    DetachedHeadCommitGuardHandler,
)


def _git(repo: Path, *args: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.test")
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, timeout=Timeout.GIT_WORKTREE)


@pytest.fixture
def detached(tmp_path: Path) -> Path:
    """A repository on a detached HEAD, with the branch ``main``."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    _git(tmp_path, "checkout", "-q", "--detach")
    return tmp_path


def _refused(repo: Path, command: str) -> bool:
    return DetachedHeadCommitGuardHandler().matches(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}
    )


@pytest.mark.parametrize(
    "command",
    [
        "git switch main && git merge --ff-only origin/main",
        "git switch -q main && git merge --ff-only origin/main",
        "git checkout main && git merge --ff-only origin/main",
        "git checkout main && git add f && git commit -m x",
        "git checkout main && git checkout HEAD -- f && git commit -m x",
        "git switch -c new && git checkout main -- f && git commit -m x",
        "git checkout -b new && git checkout -- f g && git commit -m x",
    ],
)
def test_a_commit_on_the_branch_switched_to_is_allowed(detached: Path, command: str) -> None:
    assert not _refused(detached, command)


@pytest.mark.parametrize(
    "command",
    [
        "git merge --ff-only origin/main",
        "git switch main; git merge --ff-only origin/main",
        "git switch nosuch && git merge --ff-only origin/main",
        "git switch --detach main && git commit -m x",
        "git checkout main~0 && git commit -m x",
        "git checkout -- main && git commit -m x",
        "git -C other switch main && git commit -m x",
        "git switch main && git switch --detach main && git commit -m x",
        "git switch -c new && git checkout --detach && git commit -m x",
        "git switch -c new && git checkout main~0 -- && git commit -m x",
        "git switch -c new && git switch --detach -- main && git commit -m x",
    ],
)
def test_a_commit_that_may_be_made_on_a_detached_head_stays_refused(
    detached: Path, command: str
) -> None:
    assert _refused(detached, command)
