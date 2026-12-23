"""The reviewer's binding cases for reaping a done worktree whole: (B) the lock, (E) the other side.

Plan 00665 DESIGN-done-worktree-reap.md, A5 and section 7. Red until the reap is built.
"""

from __future__ import annotations

import fcntl
import os
import threading
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    tree_names,
    write,
)

from claude_code_hooks_daemon.core.scratch_hold_store import hold_store_path

#: A reap blocked by a held lock must answer well inside this; the build refuses, never waits.
_ANSWER_SECONDS = 20.0


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path / "home")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture
def worktree(repo: Path) -> Path:
    where = add_done_worktree(repo)
    write(where / ".ruff_cache" / "c.json", "{}\n")
    return where


def _lock_file(repo: Path) -> Path:
    store = hold_store_path(repo)
    store.mkdir(parents=True, exist_ok=True)
    return store / ".lock"


def _reap_in_a_thread(repo: Path) -> threading.Thread:
    thread = threading.Thread(target=run_reap, args=(repo,), daemon=True)
    thread.start()
    thread.join(_ANSWER_SECONDS)
    return thread


class TestTheReapLock:
    def test_a_second_reap_while_one_holds_the_lock_refuses_at_once_with_nothing_moved(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)
        descriptor = os.open(_lock_file(repo), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            thread = _reap_in_a_thread(repo)
            assert not thread.is_alive(), "the reap waited on the lock instead of refusing"
        finally:
            os.close(descriptor)

        out = capsys.readouterr().out
        assert "another reap holds the lock" in out
        assert tree_names(worktree) == before
        assert not (repo / "untracked" / "scratch" / "ttl-24h").exists()

    def test_a_lock_file_left_by_a_dead_process_does_not_stop_the_reap(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # An flock dies with its process; the file it leaves behind is not a lock.
        _lock_file(repo).write_text("4242\n", encoding="utf-8")

        run_reap(repo)

        assert line_for(capsys.readouterr().out).startswith("REAPED")
        assert not worktree.exists()


class TestTheOtherSide:
    def _make_foreign(self, repo: Path, worktree: Path) -> None:
        # The record names the worktree at the other side's root; this side holds it locally.
        admin = repo / ".git" / "worktrees" / NAME / "gitdir"
        other_root = Path("/other-side-root") / "repo"
        admin.write_text(
            f"{other_root / '.claude' / 'worktrees' / NAME / '.git'}\n", encoding="utf-8"
        )
        assert worktree.is_dir()

    def test_a_foreign_side_worktree_is_never_touched_and_is_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._make_foreign(repo, worktree)
        before = tree_names(worktree)

        run_reap(repo)

        out = capsys.readouterr().out
        verdict = line_for(out)
        assert not verdict.startswith("REAPED"), out
        assert "foreign-side" in verdict
        assert tree_names(worktree) == before
        assert not (repo / "untracked" / "scratch" / "ttl-24h").exists()
        assert NAME in git(repo, "branch", "--list", NAME)
