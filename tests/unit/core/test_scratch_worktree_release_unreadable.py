"""Each git call ``worktree_hold`` makes holds the worktree when it fails (N880)."""

from __future__ import annotations

import subprocess

import pytest

from claude_code_hooks_daemon.core.scratch_worktree_release import (
    UNREADABLE_HOLD,
    WorktreeGit,
    worktree_hold,
)
from claude_code_hooks_daemon.utils.git_repo import GitResult

_SHA = "a" * 40
_GIT_FAILED = 128

#: What a healthy detached, held, clean worktree answers, by git subcommand.
_HEALTHY: dict[str, tuple[int, str]] = {
    "symbolic-ref": (1, ""),
    "rev-parse": (0, f"{_SHA}\n"),
    "rev-parse-git-dir": (0, "/nonexistent-admin-dir\n"),
    "for-each-ref": (0, "refs/heads/main\n"),
    "log": (0, f"{_SHA}\n"),
    "rev-list": (0, ""),
    "status": (0, ""),
    "ls-files": (0, ""),
}


def _runner(failing: str | None) -> WorktreeGit:
    def run(*args: str) -> GitResult:
        key = "rev-parse-git-dir" if "--absolute-git-dir" in args else args[0]
        code, out = _HEALTHY[key]
        if key == failing:
            code, out = _GIT_FAILED, ""
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")

    return run


def test_the_healthy_stub_is_releasable() -> None:
    assert worktree_hold(_runner(None)) == ""


@pytest.mark.parametrize(
    ("failing", "what"),
    [
        ("symbolic-ref", "symbolic-ref HEAD"),
        ("rev-parse", "rev-parse HEAD"),
        ("rev-parse-git-dir", "rev-parse --absolute-git-dir"),
        ("for-each-ref", "for-each-ref --contains"),
        ("log", "log -g HEAD"),
        ("rev-list", "rev-list of the HEAD reflog"),
        ("status", "status"),
        ("ls-files", "ls-files --stage"),
    ],
)
def test_a_failing_git_call_holds_the_worktree(failing: str, what: str) -> None:
    assert worktree_hold(_runner(failing)) == UNREADABLE_HOLD.format(what=what)
