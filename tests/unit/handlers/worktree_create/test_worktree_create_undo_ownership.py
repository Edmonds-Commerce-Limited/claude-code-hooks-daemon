"""The undo of a failed worktree add removes only a registration this run created."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    _UNDO_MARKER_FILE,
    WorktreeCreateHandler,
)
from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git

_MODULE_RUN_GIT = (
    "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git"
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _git(root, "config", "user.email", "t@t.t")
    _git(root, "config", "user.name", "t")
    (root / "README.md").write_text("hi\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _failing_add(repo: Path, path: Path, *, create_first: bool) -> None:
    """Run the add with a ``worktree add`` that fails (after really creating, if asked)."""

    def fake_run_git(
        cwd: Path, *args: str, timeout: float = 5.0
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "add"):
            if create_first:
                real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)
            return subprocess.CompletedProcess(["git"], 128, "", "fatal: add failed")
        return real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)

    with patch(_MODULE_RUN_GIT, side_effect=fake_run_git):
        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")


def test_a_registration_that_existed_before_the_add_survives_a_failed_add(repo: Path) -> None:
    path = repo / ".claude" / "worktrees" / "w"
    _git(repo, "worktree", "add", "--detach", str(path))
    (path / "unique.txt").write_text("only here\n", encoding="utf-8")
    _git(path, "add", "unique.txt")
    _git(path, "commit", "-q", "-m", "unique")
    unique = _git(path, "rev-parse", "HEAD").strip()
    shutil.rmtree(path)  # the registration is now a stale record holding the only reference

    _failing_add(repo, path, create_first=False)

    listing = _git(repo, "worktree", "list", "--porcelain")
    assert f"HEAD {unique}" in listing
    assert _git(repo, "cat-file", "-t", unique).strip() == "commit"


def test_a_registration_this_run_created_is_still_undone(repo: Path) -> None:
    path = repo / ".claude" / "worktrees" / "w"

    _failing_add(repo, path, create_first=True)

    assert str(path.resolve()) not in _git(repo, "worktree", "list", "--porcelain")
    assert not path.exists()
    assert "wb" not in _git(repo, "branch", "--format=%(refname:short)").split()


def test_a_killed_add_that_left_the_checkout_seeded_is_undone_so_the_retry_works(
    repo: Path,
) -> None:
    path = repo / ".claude" / "worktrees" / "w"

    def fake_run_git(
        cwd: Path, *args: str, timeout: float = 5.0
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "add"):
            real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)
            (path / "seeded.txt").write_text("seeded\n", encoding="utf-8")  # untracked
            (path / "README.md").write_text("edited\n", encoding="utf-8")  # modified
            _git(path, "worktree", "lock", "--reason", "initializing", str(path))
            return subprocess.CompletedProcess(["git"], 128, "", "fatal: add failed")
        return real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)

    with patch(_MODULE_RUN_GIT, side_effect=fake_run_git):
        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")

    assert str(path.resolve()) not in _git(repo, "worktree", "list", "--porcelain")
    assert not path.exists()
    assert "wb" not in _git(repo, "branch", "--format=%(refname:short)").split()
    # The retry of the same creation now succeeds.
    WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")
    assert path.is_dir()


def test_a_registration_whose_head_moved_is_kept(repo: Path) -> None:
    path = repo / ".claude" / "worktrees" / "w"

    def fake_run_git(
        cwd: Path, *args: str, timeout: float = 5.0
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "add"):
            real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)
            (path / "later.txt").write_text("later\n", encoding="utf-8")
            _git(path, "add", "later.txt")
            _git(path, "commit", "-q", "-m", "later")
            return subprocess.CompletedProcess(["git"], 128, "", "fatal: add failed")
        return real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)

    with patch(_MODULE_RUN_GIT, side_effect=fake_run_git):
        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")

    assert str(path.resolve()) in _git(repo, "worktree", "list", "--porcelain")
    assert path.exists()


def test_an_unreadable_token_is_logged_and_is_not_this_runs(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = repo / ".claude" / "worktrees" / "w"
    _git(repo, "worktree", "add", "--detach", str(path))
    admin = WorktreeCreateHandler._admin_dir(str(repo), path)
    assert admin is not None
    (admin / _UNDO_MARKER_FILE).mkdir()  # a directory: reading it raises OSError

    with caplog.at_level("WARNING"):
        held = WorktreeCreateHandler._holds_token(str(repo), path, "tok")

    assert held is False
    assert "the undo token could not be read" in caplog.text


def test_one_unreadable_admin_entry_is_skipped_and_the_scan_goes_on(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first = repo / ".claude" / "worktrees" / "a"
    second = repo / ".claude" / "worktrees" / "b"
    _git(repo, "worktree", "add", "--detach", str(first))
    _git(repo, "worktree", "add", "--detach", str(second))
    wanted = WorktreeCreateHandler._admin_dir(str(repo), second)
    other = WorktreeCreateHandler._admin_dir(str(repo), first)
    assert wanted is not None and other is not None
    # Make the entry sorted first unreadable: its gitdir becomes a directory.
    broken = min(wanted, other)
    target = max(wanted, other)
    (broken / "gitdir").unlink()
    (broken / "gitdir").mkdir()
    path = second if target == wanted else first

    with caplog.at_level("WARNING"):
        found = WorktreeCreateHandler._admin_dir(str(repo), path)

    assert found == target
    assert "one admin entry could not be read" in caplog.text
