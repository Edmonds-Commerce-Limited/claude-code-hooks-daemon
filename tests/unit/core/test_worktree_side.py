"""Tests for worktree side classification (Plan 00646, Task 1.1)."""

from __future__ import annotations

import errno
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side import (
    ORIGIN_MARKER_FILE,
    ClassifiedWorktree,
    WorktreeSide,
    classify_worktree_records,
    classify_worktrees,
    read_origin_marker,
    write_origin_marker,
)
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord


def _deny_reading(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """Make reading ``target`` fail with EACCES, as an unreadable file does.

    A fault injected at the read rather than ``chmod``, so the test runs (and
    proves the error propagates) under root too.
    """
    real = Path.read_text

    def read_text(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if self == target:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)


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


def _gone_worktree(repo: Path, name: str) -> Path:
    """A worktree whose directory has been deleted but whose admin entry remains."""
    wt = _add_worktree(repo, name)
    shutil.rmtree(wt)
    return wt


def _classify(main: Path, records: tuple[WorktreeRecord, ...]) -> tuple[ClassifiedWorktree, ...]:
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

    def test_missing_path_under_main_checkout_without_admin_entry_is_unverifiable(
        self, main_repo: Path
    ) -> None:
        # A path prefix is not proof of origin: a host repo at <main>/proj with a
        # sibling worktree at <main>/proj-wts/sib looks identical.
        gone = main_repo / "wts" / "nothing"
        result = _classify(main_repo, (_record(main_repo), _record(gone)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE
        assert result[1].local_path is None
        assert result[1].foreign_root is None

    def test_sibling_of_a_nested_host_repo_is_unverifiable(self, main_repo: Path) -> None:
        sibling = main_repo / "proj-wts" / "sib"
        result = _classify(main_repo, (_record(main_repo), _record(sibling)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_admin_entry_without_origin_marker_is_unverifiable(self, main_repo: Path) -> None:
        wt = _gone_worktree(main_repo, "nomark")
        result = _classify(main_repo, (_record(main_repo), _record(wt)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_origin_marker_naming_this_side_is_truly_gone(self, main_repo: Path) -> None:
        wt = _gone_worktree(main_repo, "mine")
        write_origin_marker(main_repo / ".git", "mine", main_repo)
        result = _classify(main_repo, (_record(main_repo), _record(wt)))
        assert result[1].side is WorktreeSide.TRULY_GONE
        assert result[1].local_path is None

    def test_origin_marker_naming_another_root_is_unverifiable(self, main_repo: Path) -> None:
        wt = _gone_worktree(main_repo, "theirs")
        write_origin_marker(main_repo / ".git", "theirs", Path("/home/u/Projects/repo"))
        result = _classify(main_repo, (_record(main_repo), _record(wt)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_origin_marker_round_trips(self, main_repo: Path) -> None:
        _gone_worktree(main_repo, "rt")
        assert read_origin_marker(main_repo / ".git", "rt") is None
        write_origin_marker(main_repo / ".git", "rt", main_repo)
        assert read_origin_marker(main_repo / ".git", "rt") == main_repo

    def test_write_origin_marker_requires_an_existing_admin_entry(self, main_repo: Path) -> None:
        with pytest.raises(FileNotFoundError):
            write_origin_marker(main_repo / ".git", "no-such-admin", main_repo)

    def test_unreadable_origin_marker_raises(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _gone_worktree(main_repo, "noread-mark")
        write_origin_marker(main_repo / ".git", "noread-mark", main_repo)
        marker = main_repo / ".git" / "worktrees" / "noread-mark" / ORIGIN_MARKER_FILE
        _deny_reading(monkeypatch, marker)
        with pytest.raises(PermissionError):
            _classify(main_repo, (_record(main_repo), _record(wt)))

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


def _write_bare_repo_with_worktrees(tmp_path: Path) -> tuple[Path, Path, Path]:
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
    live = tmp_path / "bare-live"
    far = tmp_path / "bare-far"
    _git(bare, "worktree", "add", "-b", "live", str(live), "main")
    _git(bare, "worktree", "add", "-b", "far", str(far), "main")
    return bare, live, far


class TestReviewTwo:
    def test_nested_host_root_under_container_root_binds_as_foreign_side(
        self, main_repo: Path
    ) -> None:
        wt = _add_worktree(main_repo, "h")
        recorded = f"{main_repo}/repo/wts/h"
        (wt / ".git").write_text(f"gitdir: {main_repo}/repo/.git/worktrees/h\n")
        (main_repo / ".git" / "worktrees" / "h" / "gitdir").write_text(f"{recorded}/.git\n")
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.FOREIGN_SIDE
        assert result[1].local_path == wt
        assert result[1].foreign_root == main_repo / "repo"

    def test_bare_detected_from_linked_worktree(self, tmp_path: Path) -> None:
        bare, live, _far = _write_bare_repo_with_worktrees(tmp_path)
        recorded = "/nonexistent-host/bare-far"
        (bare / "worktrees" / "bare-far" / "gitdir").write_text(f"{recorded}/.git\n")
        result = classify_worktrees(live)
        assert result[0].record.bare is True
        assert result[0].side is WorktreeSide.LIVE
        item = next(r for r in result if r.record.path == Path(recorded))
        assert item.side is WorktreeSide.UNVERIFIABLE

    def test_permission_error_on_stat_propagates_instead_of_reading_as_gone(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = main_repo / "wts" / "locked-away"
        real_stat = os.stat

        def fake_stat(path: str | Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if Path(path) == target:
                raise PermissionError(errno.EACCES, "denied")
            return real_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(os, "stat", fake_stat)
        with pytest.raises(PermissionError):
            _classify(main_repo, (_record(main_repo), _record(target)))

    def test_path_below_a_file_is_missing(self, main_repo: Path) -> None:
        result = _classify(main_repo, (_record(main_repo), _record(main_repo / "f.txt" / "x")))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_non_utf8_admin_gitdir_does_not_abort(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "good")
        _add_worktree(main_repo, "bad")
        recorded = f"{FOREIGN_ROOT}/wts/good"
        _foreignise(main_repo / ".git", wt, "good", recorded)
        (main_repo / ".git" / "worktrees" / "bad" / "gitdir").write_bytes(b"/x\xff/.git\n")
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.FOREIGN_SIDE

    def test_candidate_gitdir_outside_this_repository_is_not_bound(self, main_repo: Path) -> None:
        wt = _add_worktree(main_repo, "alien")
        recorded = f"{FOREIGN_ROOT}/wts/alien"
        _foreignise(main_repo / ".git", wt, "alien", recorded)
        (wt / ".git").write_text("gitdir: /elsewhere/other-repo/worktrees/alien\n")
        result = _classify(main_repo, (_record(main_repo), _record(recorded)))
        assert result[1].side is WorktreeSide.UNVERIFIABLE

    def test_unreadable_candidate_dot_git_raises(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _add_worktree(main_repo, "noread")
        recorded = f"{FOREIGN_ROOT}/wts/noread"
        _foreignise(main_repo / ".git", wt, "noread", recorded)
        _deny_reading(monkeypatch, wt / ".git")
        with pytest.raises(PermissionError):
            _classify(main_repo, (_record(main_repo), _record(recorded)))

    def test_unreadable_admin_gitdir_raises(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _add_worktree(main_repo, "noadmin")
        recorded = f"{FOREIGN_ROOT}/wts/noadmin"
        _foreignise(main_repo / ".git", wt, "noadmin", recorded)
        _deny_reading(monkeypatch, main_repo / ".git" / "worktrees" / "noadmin" / "gitdir")
        with pytest.raises(PermissionError):
            _classify(main_repo, (_record(main_repo), _record(recorded)))
