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
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_worktree_status

_DONE = subprocess.CompletedProcess
_BOTH_TRIES = float(Timeout.GIT_CONTEXT + Timeout.GIT_WORKTREE_STATUS_RETRY)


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
    assert f"timed out after {_BOTH_TRIES:g} s" in failures[0]
    assert f"git -C {tmp_path} status --porcelain" in failures[0]


def test_the_blockers_line_counts_paths_apart_from_a_failure(tmp_path: Path) -> None:
    failure = branch_cleanup.check_timed_out_blocker(
        "status", tmp_path, Timeout.GIT_WORKTREE_STATUS_RETRY
    )
    line = blockers_line(tmp_path, ("a.txt", failure))
    assert "holds 1 path(s)" in line
    assert "timed out" in line


class _ListingTimesOut:
    """Status is clean; the ignored-file listing times out."""

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        argv = ["git", *args]
        if args[0] == "ls-files":
            return _DONE(argv, GIT_TIMED_OUT, "", "timed out")
        return _DONE(argv, 0, "", "")


def test_a_listing_that_times_out_is_a_failure_not_a_lost_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(branch_cleanup, "run_git", _ListingTimesOut())
    blockers = worktree_blockers(tmp_path, ())
    paths, failures = split_check_failures(blockers)
    assert paths == ()
    assert len(failures) == 1
    assert "ls-files timed out" in failures[0]
    line = blockers_line(tmp_path, blockers)
    assert "path(s)" not in line
    assert "timed out" in line


def test_a_listing_that_fails_for_another_reason_is_still_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        code = 128 if args[0] == "ls-files" else 0
        return _DONE(["git", *args], code, "", "boom")

    monkeypatch.setattr(branch_cleanup, "run_git", fails)
    (blocker,) = worktree_blockers(tmp_path, ())
    assert "git ls-files failed: boom" in blocker


def test_the_reaper_retries_a_timed_out_status(tmp_path: Path) -> None:
    git = _FakeGit(long_status_stdout="")
    status = run_worktree_status(git, tmp_path)
    assert worktree_reaping._work_paths(status, tmp_path, git, _BOTH_TRIES) == ()


def test_the_reaper_names_a_status_that_timed_out_twice(tmp_path: Path) -> None:
    git = _FakeGit(long_status_stdout=None)
    status = run_worktree_status(git, tmp_path)
    (message,) = worktree_reaping._work_paths(status, tmp_path, git, 7.0)
    assert "timed out after 7 s" in message


def test_the_proof_read_retries_a_timed_out_status(tmp_path: Path) -> None:
    def git(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "rev-parse":
            return _DONE(["git"], 0, "abc123\n", "")
        return _FakeGit(long_status_stdout="")(cwd, *args, **kwargs)

    proof = worktree_verdict.read_proof(tmp_path, run_fn=git)
    assert proof is not None
    assert proof.changed == ()


class _SlowGit:
    """Stands in for ``subprocess.run``: every status outlasts any limit it is given."""

    def __init__(self) -> None:
        self.limits: list[float] = []
        self.now = 1000.0

    def clock(self) -> float:
        return self.now

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "status" not in argv:
            return _DONE(argv, 0, "", "")
        self.limits.append(float(kwargs["timeout"]))
        # git ran for the whole limit it was given before subprocess killed it.
        self.now += float(kwargs["timeout"])
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])


def test_inside_a_deadline_the_status_and_its_retry_share_what_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = _SlowGit()
    monkeypatch.setattr(git_repo.subprocess, "run", slow)
    budget = Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET
    with git_repo.git_deadline(slow.clock() + budget, slow.clock):
        dirty, ignored = worktree_blocker_groups(tmp_path, ())
    assert ignored == ()
    # The retry gets what remains of the budget, never the full 60 s: the chain is cut at 20 s.
    assert slow.limits == [Timeout.GIT_CONTEXT, budget - Timeout.GIT_CONTEXT]
    (message,) = dirty
    assert f"timed out after {budget:g} s" in message
    assert "branch-sweep --clean --apply" in message
    assert "worktree-reap --reap" in message
    assert f"{Timeout.GIT_WORKTREE_STATUS_RETRY} s" in message


def test_the_judge_budget_leaves_the_chain_time_to_answer() -> None:
    assert Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET < Timeout.CHAIN_DEADLINE_DEFAULT
    assert Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET > Timeout.GIT_CONTEXT


def test_outside_a_hook_the_retry_keeps_its_full_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = _SlowGit()
    monkeypatch.setattr(git_repo.subprocess, "run", slow)
    dirty, _ignored = worktree_blocker_groups(tmp_path, ())
    assert slow.limits == [Timeout.GIT_CONTEXT, Timeout.GIT_WORKTREE_STATUS_RETRY]
    assert f"timed out after {_BOTH_TRIES:g} s" in dirty[0]


def test_nested_deadlines_keep_the_earlier_one() -> None:
    now = [100.0]

    def clock() -> float:
        return now[0]

    with git_repo.git_deadline(110.0, clock):
        with git_repo.git_deadline(150.0, clock):
            assert git_repo.git_seconds_allowed(60.0) == 10.0
        with git_repo.git_deadline(103.0, clock):
            assert git_repo.git_seconds_allowed(60.0) == 3.0


def test_the_allowance_is_cut_by_an_enclosing_deadline() -> None:
    now = [100.0]
    assert git_repo.worktree_status_seconds_allowed() == _BOTH_TRIES
    with git_repo.git_deadline(110.0, lambda: now[0]):
        assert git_repo.worktree_status_seconds_allowed() == 10.0
        now[0] = 120.0
        assert git_repo.worktree_status_seconds_allowed() == 0.0
