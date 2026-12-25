"""Folders the daemon has just made do not start a worktree's quiet period (GitHub #1073).

A session that enters a done worktree gets a session directory there, so the folders of
``untracked/scratch/`` are new although nobody wrote anything. The quiet period asks when a
FILE was last written; for those folders, and for the ignore file the daemon writes beside
them, that says nothing. A file anywhere in the scratch still counts.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_IGNORE_CONTENT
from tests.support.done_worktree import (
    LATER,
    add_done_worktree,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    write,
)

_SESSION = Path("untracked") / "scratch" / "ttl-24h" / "1-s-20261201-1"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def _entered(worktree: Path, at: float, *files: str) -> None:
    """The daemon's folders in ``worktree``, and ``files`` in the session's, all made ``at``."""
    (worktree / _SESSION).mkdir(parents=True)
    write(worktree / "untracked" / ".gitignore", SCRATCH_IGNORE_CONTENT)
    for name in files:
        write(worktree / _SESSION / name)
    made = worktree / "untracked"
    for path in (*sorted(made.rglob("*"), reverse=True), made):
        os.utime(path, (at, at))


def _run(repo: Path, now: float, capsys: pytest.CaptureFixture[str]) -> str:
    run_reap(repo, now=lambda: now)
    return line_for(capsys.readouterr().out)


def test_an_empty_session_directory_does_not_make_it_wait(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree, now = add_done_worktree(repo), time.time() + LATER
    _entered(worktree, now)

    line = _run(repo, now, capsys)

    assert line.startswith("REAPED"), line
    assert not worktree.exists()


def test_a_file_written_in_it_does(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    worktree, now = add_done_worktree(repo), time.time() + LATER
    _entered(worktree, now, "notes.md")

    line = _run(repo, now, capsys)

    assert "inside its quiet period" in line
    assert (worktree / _SESSION / "notes.md").is_file()


def test_a_new_folder_elsewhere_does(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    worktree, now = add_done_worktree(repo), time.time() + LATER
    write(worktree / "untracked" / "build" / "old.o")
    os.utime(worktree / "untracked" / "build", (now, now))

    assert "inside its quiet period" in _run(repo, now, capsys)


def test_a_process_inside_the_session_directory_keeps_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree, now = add_done_worktree(repo), time.time() + LATER
    _entered(worktree, now)

    run_reap(repo, now=lambda: now, process_cwds={77: worktree / _SESSION})

    assert "in use: process 77" in line_for(capsys.readouterr().out)
    assert (worktree / _SESSION).is_dir()
