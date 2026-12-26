"""A `git diff` the daemon runs leaves no index lock behind (GitHub #1100).

A working-tree `git diff` refreshes the index, under its lock, even with
`GIT_OPTIONAL_LOCKS=0`. A git killed while it holds the lock leaves it in the repository.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_git
from tests.load_scaling import scaled_seconds


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository whose files are touched since the last commit, and unchanged."""
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("a", "b"):
        (root / name).write_text("x\n")
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    for args in (("init", "-q"), ("add", "."), (*identity, "commit", "-qm", "x")):
        subprocess.run(["git", "-C", str(root), *args], check=True, timeout=Timeout.GIT_WORKTREE)
    for name in ("a", "b"):
        os.utime(root / name, (1_000_000_000, 1_000_000_000))
    return root


def _index_stamp(repo: Path) -> tuple[int, int]:
    index = (repo / ".git" / "index").stat()
    return index.st_ino, index.st_mtime_ns


@pytest.fixture
def slow_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `git` that holds a lock until it is asked to end; returns the lock's path."""
    lock = tmp_path / "index.lock"
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "git"
    program.write_text(
        "#!/usr/bin/env python3\n"
        "import os, pathlib, signal, sys, time\n"
        # The fence around the real repository asks where a writing git would write.
        f"if 'rev-parse' in sys.argv:\n    os.execv({shutil.which('git')!r}, sys.argv)\n"
        f"lock = pathlib.Path({str(lock)!r})\n"
        "signal.signal(signal.SIGTERM, lambda *_: (lock.unlink(), sys.exit(143)))\n"
        "lock.touch()\n"
        "time.sleep(60)\n"
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return lock


def test_a_quiet_diff_writes_no_index_and_answers_unchanged(repo: Path) -> None:
    before = _index_stamp(repo)
    assert run_git(repo, "diff", "--quiet", "HEAD").returncode == 0
    assert _index_stamp(repo) == before


def test_a_quiet_diff_still_sees_a_change(repo: Path) -> None:
    (repo / "a").write_text("y\n")
    assert run_git(repo, "diff", "--quiet", "HEAD").returncode == 1


def test_a_listing_names_no_file_whose_time_alone_changed(repo: Path) -> None:
    (repo / "a").write_text("y\n")
    assert run_git(repo, "diff", "--name-only").stdout.split() == ["a"]


def test_a_diff_that_ran_out_of_time_removes_its_lock(tmp_path: Path, slow_git: Path) -> None:
    result = run_git(tmp_path, "diff", "--name-only", timeout=Timeout.PROCESS_KILL_WAIT)
    assert result.returncode == GIT_TIMED_OUT
    assert not slow_git.exists()


@pytest.mark.parametrize(
    "args",
    [
        ("update-ref", "--no-deref", "-d", "refs/heads/x", "0" * 40),
        ("symbolic-ref", "--delete", "refs/remotes/origin/HEAD"),
        ("config", "--remove-section", "branch.x"),
        ("worktree", "remove", "x"),
        ("fetch", "origin"),
        ("push", "origin", ":refs/heads/x"),
        ("notes", "add", "-m", "x"),
        ("switch", "x"),
        ("a-command-nobody-listed",),
    ],
    ids=lambda args: args[0],
)
def test_a_git_that_may_write_removes_its_lock_when_time_runs_out(
    tmp_path: Path, slow_git: Path, args: tuple[str, ...]
) -> None:
    result = run_git(tmp_path, *args, timeout=Timeout.PROCESS_KILL_WAIT)
    assert result.returncode == GIT_TIMED_OUT
    assert not slow_git.exists()


@pytest.mark.parametrize(
    ("args", "may_write"),
    [
        (("status", "--porcelain"), False),
        (("remote",), False),
        (("remote", "get-url", "origin"), False),
        (("remote", "remove", "origin"), True),
        (("remote", "prune", "origin"), True),
        (("remote", "update"), True),
        (("remote", "add", "get-url", "u"), True),
        (("worktree", "remove", "list"), True),
        (("worktree", "add", "../w", "list"), True),
        (("notes", "--ref=x", "list"), False),
        (("notes", "add", "-m", "show"), True),
        (("stash", "push", "-m", "list"), True),
        (("reflog", "show", "main"), False),
        (("reflog", "delete", "show"), True),
        (("config", "user.name"), False),
        (("config", "--local", "-z", "--get-regexp", "x"), False),
        (("config", "user.name", "x"), True),
        (("config", "--unset", "user.name"), True),
        (("symbolic-ref", "--quiet", "HEAD"), False),
        (("symbolic-ref", "HEAD", "refs/heads/x"), True),
        (("symbolic-ref", "-d", "HEAD"), True),
        (("worktree", "list", "--porcelain"), False),
        (("worktree", "prune"), True),
        (("branch", "--show-current"), False),
        (("branch", "x"), True),
        (("-c", "user.name=t", "commit"), True),
        (("-c", "color.ui=false", "grep", "x"), False),
        (("--literal-pathspecs", "grep", "x"), False),
        (("--literal-pathspecs", "add", "x"), True),
        (("--version",), True),
    ],
    ids=lambda value: " ".join(value) if isinstance(value, tuple) else "",
)
def test_which_git_may_hold_a_lock(args: tuple[str, ...], may_write: bool) -> None:
    assert git_repo._may_hold_a_lock(args) is may_write


def test_a_diff_that_ignores_the_request_is_killed(
    tmp_path: Path, slow_git: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = tmp_path / "bin" / "git"
    program.write_text(program.read_text().replace("(lock.unlink(), sys.exit(143))", "None"))
    monkeypatch.setattr(git_repo, "_LOCK_RELEASE_SECONDS", 0.2)
    started = time.monotonic()
    assert (
        run_git(tmp_path, "diff", timeout=Timeout.DAEMON_CONNECTION_CLOSE_GRACE).returncode
        == GIT_TIMED_OUT
    )
    assert time.monotonic() - started < scaled_seconds(30)


def test_a_diff_with_input_and_output_is_complete(repo: Path) -> None:
    (repo / "a").write_text("z\n" * 50_000)
    assert run_git(repo, "diff").stdout.count("\n+z") == 50_000


def test_a_git_that_cannot_start_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    result = run_git(tmp_path, "diff")
    assert result.returncode != 0
    assert "FileNotFoundError" in result.stderr
