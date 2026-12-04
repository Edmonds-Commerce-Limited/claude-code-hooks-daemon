"""GitHub #405: a timed-out ``git status`` is not a path a worktree removal would lose.

A fake git run times out on the short limit and answers on the longer one (the
status is retried and the worktree is clean), or times out on both (the removal
is refused and the reason says the check TIMED OUT).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_cleanup, worktree_reaping, worktree_verdict
from claude_code_hooks_daemon.core.branch_cleanup import (
    blockers_line,
    split_check_failures,
    worktree_blocker_groups,
    worktree_blockers,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_worktree_status

_DONE = subprocess.CompletedProcess


class _FakeGit:
    """Records each call; ``status`` answers per the ``status_answers`` timeout rule."""

    def __init__(self, *, long_status_stdout: str | None) -> None:
        self.long_status_stdout = long_status_stdout
        self.status_timeouts: list[float] = []

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        argv = ["git", *args]
        if args[0] != "status":
            return _DONE(argv, 0, "", "")
        timeout = float(kwargs.get("timeout", Timeout.GIT_CONTEXT))
        self.status_timeouts.append(timeout)
        if timeout < Timeout.GIT_WORKTREE_STATUS_RETRY or self.long_status_stdout is None:
            return _DONE(argv, GIT_TIMED_OUT, "", "timed out")
        return _DONE(argv, 0, self.long_status_stdout, "")


def test_the_retry_limit_is_longer_than_the_short_one() -> None:
    assert Timeout.GIT_WORKTREE_STATUS_RETRY > Timeout.GIT_CONTEXT


def test_helper_retries_a_timeout_with_the_longer_limit(tmp_path: Path) -> None:
    git = _FakeGit(long_status_stdout="")
    result = run_worktree_status(git, tmp_path)
    assert result.returncode == 0
    assert git.status_timeouts == [Timeout.GIT_CONTEXT, Timeout.GIT_WORKTREE_STATUS_RETRY]


def test_helper_does_not_retry_a_plain_failure(tmp_path: Path) -> None:
    calls: list[float] = []

    def fail(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(float(kwargs["timeout"]))
        return _DONE(["git"], 128, "", "boom")

    assert run_worktree_status(fail, tmp_path).returncode == 128
    assert len(calls) == 1


def test_a_status_that_answers_on_the_retry_is_a_clean_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(branch_cleanup, "run_git", _FakeGit(long_status_stdout=""))
    assert worktree_blockers(tmp_path, ()) == ()


def test_a_dirty_path_found_on_the_retry_is_still_a_lost_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(branch_cleanup, "run_git", _FakeGit(long_status_stdout="?? notes.txt\n"))
    dirty, _ignored = worktree_blocker_groups(tmp_path, ())
    assert dirty == ("notes.txt",)


def test_a_status_that_times_out_twice_is_a_failure_not_a_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(branch_cleanup, "run_git", _FakeGit(long_status_stdout=None))
    blockers = worktree_blockers(tmp_path, ())
    paths, failures = split_check_failures(blockers)
    assert paths == ()
    assert len(failures) == 1
    assert "timed out after 60" in failures[0]
    assert f"git -C {tmp_path} status --porcelain" in failures[0]


def test_the_blockers_line_for_a_timeout_does_not_count_a_lost_path(tmp_path: Path) -> None:
    _paths, failures = split_check_failures(worktree_blockers_for_timeout(tmp_path))  # built below
    line = blockers_line(tmp_path, failures)
    assert "timed out" in line
    assert "path(s)" not in line


def test_the_blockers_line_counts_paths_apart_from_a_failure(tmp_path: Path) -> None:
    failure = branch_cleanup.status_timed_out_blocker(tmp_path, Timeout.GIT_WORKTREE_STATUS_RETRY)
    line = blockers_line(tmp_path, ("a.txt", failure))
    assert "holds 1 path(s)" in line
    assert "timed out" in line


def worktree_blockers_for_timeout(path: Path) -> tuple[str, ...]:
    """The blocker tuple a twice-timed-out status yields."""
    return (branch_cleanup.status_timed_out_blocker(path, Timeout.GIT_WORKTREE_STATUS_RETRY),)


def test_the_reaper_retries_a_timed_out_status(tmp_path: Path) -> None:
    git = _FakeGit(long_status_stdout="")
    status = run_worktree_status(git, tmp_path)
    assert worktree_reaping._work_paths(status, tmp_path, git) == ()


def test_the_reaper_names_a_status_that_timed_out_twice(tmp_path: Path) -> None:
    git = _FakeGit(long_status_stdout=None)
    status = run_worktree_status(git, tmp_path)
    (message,) = worktree_reaping._work_paths(status, tmp_path, git)
    assert "timed out" in message


def test_the_proof_read_retries_a_timed_out_status(tmp_path: Path) -> None:
    def git(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "rev-parse":
            return _DONE(["git"], 0, "abc123\n", "")
        return _FakeGit(long_status_stdout="")(cwd, *args, **kwargs)

    proof = worktree_verdict.read_proof(tmp_path, run_fn=git)
    assert proof is not None
    assert proof.changed == ()
