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
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord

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


def _add_worktree(repo: Path, name: str, rel: str = "wts") -> Path:
    path = repo / rel / name
    _git(repo, "worktree", "add", "-b", name, str(path))
    return path


def _record(path: str | Path) -> WorktreeRecord:
    return WorktreeRecord(path=Path(path), branch=None, locked=False, prunable=False)


def _foreignise(common: Path, worktree: Path, admin_name: str, recorded_as: str) -> None:
    """Rewrite BOTH link files as if the worktree were made from the other side."""
    (worktree / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{admin_name}\n")
    (common / "worktrees" / admin_name / "gitdir").write_text(f"{recorded_as}/.git\n")


def _classify(
    main: Path, records: tuple[WorktreeRecord, ...]
) -> tuple[ClassifiedWorktree, ...]:
    return classify_worktree_records(records, main, main / ".git")


class TestClassifyRecords:
    def test_main_record_is_live(self, main_repo: Path) -> None:
        result = _classify(main_repo, (_record(main_repo),))
        assert result[0].side is WorktreeSide.LIVE

    def test_main_record_is_live_even_when_path_differs(self, main_repo: Path) -> None:
        result = _classify(main_repo, (_record(FOREIGN_ROOT),))
        assert result[0].side is WorktreeSide.LIVE

    def test_existing_path_is_live(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-live")
        result = _classify(main_repo, (_record(main_repo), _record(wt)))
        assert [r.side for r in result] == [WorktreeSide.LIVE, WorktreeSide.LIVE]

    def test_foreign_side_detected(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-foreign")
        recorded = f"{FOREIGN_ROOT}/wts/wt-foreign"
        _foreignise(main_repo / ".git", wt, "wt-foreign", recorded)
        result = _classify(main_repo, (_record(FOREIGN_ROOT), _record(recorded)))
        item = result[1]
        assert item.side is WorktreeSide.FOREIGN_SIDE
        assert item.record.path == Path(recorded)
        assert item.local_path == wt
        assert item.foreign_root == Path(FOREIGN_ROOT)

    def test_missing_path_in_this_sides_own_form_is_truly_gone(self, main_repo: Path) -> None:
        gone = main_repo / "wts" / "nothing"
        result = _classify(main_repo, (_record(main_repo), _record(gone)))
        assert result[1].side is WorktreeSide.TRULY_GONE
        assert result[1].local_path is None
        assert result[1].foreign_root is None

    def test_missing_path_outside_this_side_without_counterpart_is_unverifiable(
        self, main_repo: Path
    ) -> None:
        records = (_record(main_repo), _record("/nonexistent-host/repo-wt/x"))
        result = _classify(main_repo, records)
        assert result[1].side is WorktreeSide.UNVERIFIABLE
        assert result[1].local_path is None

    def test_different_admin_name_stays_unverifiable(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-a")
        recorded = f"{FOREIGN_ROOT}/wts/wt-a"
        _foreignise(main_repo / ".git", wt, "wt-a", recorded)
        (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/other-name\n")
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_candidate_without_dot_git_stays_unverifiable(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-b")
        recorded = f"{FOREIGN_ROOT}/wts/wt-b"
        _foreignise(main_repo / ".git", wt, "wt-b", recorded)
        (wt / ".git").unlink()
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_dot_git_file_without_gitdir_line_stays_unverifiable(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-c")
        recorded = f"{FOREIGN_ROOT}/wts/wt-c"
        _foreignise(main_repo / ".git", wt, "wt-c", recorded)
        (wt / ".git").write_text("not a gitdir line\n")
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_basename_collision_with_unrelated_worktree_does_not_match(
        self, main_repo: Path
    ) -> None:
        other = main_repo / "x"  # live, unrelated, admin name differs from its basename
        _git(main_repo, "worktree", "add", "-b", "x2", str(other))
        records = (_record(main_repo), _record(f"{FOREIGN_ROOT}/wts/x"))
        result = _classify(main_repo, records)
        assert result[1].side is WorktreeSide.UNVERIFIABLE
        assert result[1].local_path is None

    def test_longest_suffix_wins(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "deep", rel="a/b")
        recorded = "/nonexistent-root/a/b/deep"
        _foreignise(main_repo / ".git", wt, "deep", recorded)
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.FOREIGN_SIDE
        assert result[1].local_path == wt
        assert result[1].foreign_root == Path("/nonexistent-root")

    def test_bare_first_record_is_not_a_checkout_root(self, tmp_path: Path) -> None:
        bare = tmp_path / "bare.git"
        records = (_record(bare), _record("/nonexistent-host/wt"))
        result = classify_worktree_records(records, None, bare)
        assert result[0].side is WorktreeSide.UNVERIFIABLE
        assert result[1].side is WorktreeSide.UNVERIFIABLE


class TestClassifyWorktrees:
    def test_runs_git_for_repo(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-run")
        result = classify_worktrees(main_repo)
        assert [r.side for r in result] == [WorktreeSide.LIVE, WorktreeSide.LIVE]
        assert result[1].record.path.resolve() == wt.resolve()

    def test_foreign_side_end_to_end_from_real_git_listing(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "wt-e2e")
        recorded = f"{FOREIGN_ROOT}/wts/wt-e2e"
        _foreignise(main_repo / ".git", wt, "wt-e2e", recorded)
        result = classify_worktrees(main_repo)
        assert Path(recorded) in [r.record.path for r in result]
        item = next(r for r in result if r.record.path == Path(recorded))
        assert item.record.prunable is True
        assert item.side is WorktreeSide.FOREIGN_SIDE
        assert item.local_path is not None
        assert item.local_path.resolve() == wt.resolve()
        assert item.foreign_root == Path(FOREIGN_ROOT)

    def test_from_linked_worktree_uses_main_checkout_as_root(self, main_repo: Path) -> None:
        foreign = _add_worktree(main_repo, "wt-far")
        here = _add_worktree(main_repo, "wt-here")
        recorded = f"{FOREIGN_ROOT}/wts/wt-far"
        _foreignise(main_repo / ".git", foreign, "wt-far", recorded)
        result = classify_worktrees(here)
        item = next(r for r in result if r.record.path == Path(recorded))
        assert item.side is WorktreeSide.FOREIGN_SIDE
        assert item.local_path is not None
        assert item.local_path.resolve() == foreign.resolve()

    def test_bare_repo_has_no_main_checkout(self, tmp_path: Path) -> None:
        bare = tmp_path / "bare.git"
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
        seed = tmp_path / "seed"
        seed.mkdir()
        _git(seed, "init", "-b", "main")
        _git(seed, "config", "user.email", "t@example.com")
        _git(seed, "config", "user.name", "t")
        (seed / "f").write_text("x")
        _git(seed, "add", "f")
        _git(seed, "commit", "-m", "init")
        _git(seed, "push", str(bare), "main")
        wt = tmp_path / "bare-wt"
        _git(bare, "worktree", "add", str(wt), "main")
        recorded = "/nonexistent-host/bare-wt"
        _foreignise(bare, wt, "bare-wt", recorded)
        result = classify_worktrees(bare)
        assert result[0].side is WorktreeSide.LIVE
        item = next(r for r in result if r.record.path == Path(recorded))
        assert item.side is WorktreeSide.UNVERIFIABLE

    def test_git_failure_raises(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError):
            classify_worktrees(tmp_path / "not-a-repo")
