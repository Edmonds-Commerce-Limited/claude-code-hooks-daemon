"""Tests for worktree side classification (Plan 00646, Task 1.1)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    WorktreeSide,
    classify_worktree_records,
    classify_worktrees,
)
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord, parse_worktree_porcelain

FOREIGN_ROOT = "/nonexistent-root"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    """A real git repo with one commit."""
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "init")
    return repo


def _add_worktree(repo: Path, name: str) -> Path:
    path = repo / "wts" / name
    _git(repo, "worktree", "add", "-b", name, str(path))
    return path


def _record(path: str) -> WorktreeRecord:
    return WorktreeRecord(path=Path(path), branch=None, locked=False, prunable=False)


def _foreignise(worktree: Path, admin_name: str) -> None:
    """Rewrite the worktree's .git file as if made from the other side."""
    (worktree / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{admin_name}\n")


class TestClassifyRecords:
    def test_main_record_is_live(self, main_repo: Path) -> None:
        result = classify_worktree_records(
            (_record(str(main_repo)),), main_repo, main_repo / ".git"
        )
        assert result[0].side is WorktreeSide.LIVE

    def test_main_record_is_live_even_when_path_differs(self, main_repo: Path) -> None:
        result = classify_worktree_records(
            (_record(f"{FOREIGN_ROOT}"),), main_repo, main_repo / ".git"
        )
        assert result[0].side is WorktreeSide.LIVE

    def test_existing_path_is_live(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-live")
        records = (_record(str(main_repo)), _record(str(wt)))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert [r.side for r in result] == [WorktreeSide.LIVE, WorktreeSide.LIVE]

    def test_foreign_side_detected(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-foreign")
        _foreignise(wt, "wt-foreign")
        recorded = f"{FOREIGN_ROOT}/wts/wt-foreign"
        records = (_record(f"{FOREIGN_ROOT}"), _record(recorded))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        item = result[1]
        assert item.side is WorktreeSide.FOREIGN_SIDE
        assert item.record.path == Path(recorded)
        assert item.local_path == wt
        assert item.foreign_root == Path(FOREIGN_ROOT)

    def test_truly_gone(self, main_repo: Path) -> None:
        records = (_record(str(main_repo)), _record(f"{FOREIGN_ROOT}/wts/nothing"))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.TRULY_GONE
        assert result[1].local_path is None
        assert result[1].foreign_root is None

    def test_different_admin_name_stays_truly_gone(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-a")
        _foreignise(wt, "other-name")
        records = (_record(str(main_repo)), _record(f"{FOREIGN_ROOT}/wts/wt-a"))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.TRULY_GONE

    def test_admin_dir_missing_locally_stays_truly_gone(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-b")
        _foreignise(wt, "no-such-admin")
        records = (_record(str(main_repo)), _record(f"{FOREIGN_ROOT}/wts/wt-b"))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.TRULY_GONE

    def test_candidate_without_dot_git_stays_truly_gone(self, main_repo: Path) -> None:
        (main_repo / "wts" / "plain").mkdir(parents=True)
        records = (_record(str(main_repo)), _record(f"{FOREIGN_ROOT}/wts/plain"))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.TRULY_GONE

    def test_dot_git_file_without_gitdir_line_stays_truly_gone(self, main_repo: Path) -> None:
        bad = main_repo / "wts" / "bad"
        bad.mkdir(parents=True)
        (bad / ".git").write_text("not a gitdir line\n")
        records = (_record(str(main_repo)), _record(f"{FOREIGN_ROOT}/wts/bad"))
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.TRULY_GONE


class TestClassifyWorktrees:
    def test_runs_git_for_repo(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-run")
        result = classify_worktrees(main_repo)
        assert all(isinstance(r, ClassifiedWorktree) for r in result)
        assert [r.side for r in result] == [WorktreeSide.LIVE, WorktreeSide.LIVE]
        assert result[1].record.path.resolve() == wt.resolve()

    def test_from_linked_worktree_uses_main_checkout(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-from")
        result = classify_worktrees(wt)
        assert len(result) == 2

    def test_foreign_listing_end_to_end(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-e2e")
        _foreignise(wt, "wt-e2e")
        listing = (
            f"worktree {FOREIGN_ROOT}\n\nworktree {FOREIGN_ROOT}/wts/wt-e2e\nprunable gitdir x\n"
        )
        records = parse_worktree_porcelain(listing)
        result = classify_worktree_records(records, main_repo, main_repo / ".git")
        assert result[1].side is WorktreeSide.FOREIGN_SIDE

    def test_git_failure_raises(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError):
            classify_worktrees(tmp_path / "not-a-repo")
