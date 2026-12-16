"""Each git call ``worktree_hold`` makes holds the worktree when it fails (N880)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_worktree_release import (
    LOCKED_HOLD,
    UNREADABLE_HOLD,
    WorktreeGit,
    _lock_present,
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
    "for-each-ref-remotes": (0, ""),
    "log": (0, f"{_SHA}\n"),
    "rev-list": (0, ""),
    "status": (0, ""),
    "ls-files": (0, ""),
    "cat-file": (0, ""),
}


def _key(args: tuple[str, ...]) -> str:
    if "--absolute-git-dir" in args:
        return "rev-parse-git-dir"
    if args[0] == "for-each-ref" and "refs/remotes/" in args:
        return "for-each-ref-remotes"
    return args[0]


def _runner(failing: str | None) -> WorktreeGit:
    def run(*args: str) -> GitResult:
        key = _key(args)
        code, out = _HEALTHY[key]
        if key == failing:
            code, out = _GIT_FAILED, ""
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")

    return run


def test_the_healthy_stub_is_releasable() -> None:
    assert worktree_hold(_runner(None), live_tracking={}) == ""


@pytest.mark.parametrize(
    ("failing", "what"),
    [
        ("symbolic-ref", "symbolic-ref HEAD"),
        ("rev-parse", "rev-parse HEAD"),
        ("rev-parse-git-dir", "rev-parse --absolute-git-dir"),
        ("for-each-ref-remotes", "for-each-ref refs/remotes/"),
        ("for-each-ref", "for-each-ref --contains"),
        ("log", "log -g HEAD"),
        ("rev-list", "rev-list of the HEAD reflog"),
        ("status", "status"),
        ("ls-files", "ls-files --stage"),
    ],
)
def test_a_failing_git_call_holds_the_worktree(failing: str, what: str) -> None:
    assert worktree_hold(_runner(failing), live_tracking={}) == UNREADABLE_HOLD.format(what=what)


def test_a_lock_state_that_cannot_be_read_holds_the_worktree() -> None:
    def unreadable(admin: Path) -> bool:
        raise PermissionError(admin)

    assert worktree_hold(_runner(None), unreadable, live_tracking={}) == UNREADABLE_HOLD.format(
        what="the worktree lock state"
    )


def test_a_locked_record_holds_the_worktree_through_the_seam() -> None:
    assert worktree_hold(_runner(None), lambda admin: True, live_tracking={}) == LOCKED_HOLD


def test_the_default_lock_reader_raises_on_a_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(self: Path) -> os.stat_result:
        raise PermissionError(self)

    monkeypatch.setattr(Path, "lstat", denied)
    with pytest.raises(PermissionError):
        _lock_present(tmp_path)


def test_the_default_lock_reader_reads_presence_and_absence(tmp_path: Path) -> None:
    assert _lock_present(tmp_path) is False
    (tmp_path / "locked").write_text("")
    assert _lock_present(tmp_path) is True


def test_a_long_reflog_is_checked_in_bounded_command_lines() -> None:
    shas = [f"{n:040x}" for n in range(1, 3001)]
    calls: list[tuple[str, ...]] = []

    def run(*args: str) -> GitResult:
        calls.append(args)
        if args[0] == "log":
            return subprocess.CompletedProcess(args, 0, stdout="\n".join(shas) + "\n", stderr="")
        code, out = _HEALTHY[_key(args)]
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")

    assert worktree_hold(run, live_tracking={}) == ""
    listed = [c for c in calls if c[0] == "rev-list"]
    assert len(listed) > 1
    assert max(len(c) for c in listed) < 600
    assert {s for c in listed for s in c if len(s) == 40} == set(shas)
