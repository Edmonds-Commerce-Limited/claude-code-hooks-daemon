"""Permanent deletion of due scratch entries (Plan 00657, issue 632)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused, delete_unarchived
from claude_code_hooks_daemon.core.scratch_deletion import (
    EVENT_REASON_DUE,
    DeletionSummary,
    WorktreeReleaser,
    append_event,
    run_scratch_deletion,
    tally,
)
from claude_code_hooks_daemon.core.scratch_worktree_release import WorktreeRelease
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.scratch_tree import build_git_project, git

DAY = 86400.0


def _tree(base: Path, files: int, size: int = 10, age_days: float = 0.0) -> Path:
    """A directory of tmp*/{origin.git,work,other} fixtures: files spread over folders."""
    base.mkdir(parents=True)
    stamp = time.time() - age_days * DAY
    for index in range(files):
        folder = base / f"tmp{index % 4}" / ("origin.git", "work", "other")[index % 3]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"f{index}.txt"
        path.write_bytes(b"x" * size)
        os.utime(path, (stamp, stamp))
    return base


class TestTally:
    def test_counts_files_and_bytes(self, tmp_path: Path) -> None:
        _tree(tmp_path / "e", files=6, size=10)
        found = tally(tmp_path / "e")
        assert (found.files, found.bytes) == (6, 60)

    def test_a_symlink_is_not_followed(self, tmp_path: Path) -> None:
        outside = _tree(tmp_path / "outside", files=20)
        entry = tmp_path / "e"
        entry.mkdir()
        (entry / "link").symlink_to(outside)
        assert tally(entry).files == 1


class TestDelete:
    def test_removes_a_nested_tree_and_not_a_link_target(self, tmp_path: Path) -> None:
        outside = _tree(tmp_path / "outside", files=3)
        root = tmp_path / "root"
        entry = _tree(root / "e", files=9)
        (entry / "link").symlink_to(outside)
        fd = open_dir(root)
        try:
            removed = delete_unarchived(fd, "e")
        finally:
            os.close(fd)
        assert removed >= 9
        assert not entry.exists()
        assert len(list(outside.rglob("*.txt"))) == 3

    def test_removes_a_plain_file(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_text("x")
        fd = open_dir(tmp_path)
        try:
            assert delete_unarchived(fd, "f") == 1
        finally:
            os.close(fd)
        assert not (tmp_path / "f").exists()

    def test_refuses_a_name_with_a_separator(self, tmp_path: Path) -> None:
        fd = open_dir(tmp_path)
        try:
            with pytest.raises(ValueError):
                delete_unarchived(fd, "a/b")
        finally:
            os.close(fd)

    def test_a_vanished_entry_is_a_refusal(self, tmp_path: Path) -> None:
        fd = open_dir(tmp_path)
        try:
            with pytest.raises(RemoveRefused):
                delete_unarchived(fd, "gone")
        finally:
            os.close(fd)


class _Run:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.lines: list[str] = []
        self.events = root.parent / "events.jsonl"

    def go(self, names: list[str], *, in_use: set[str] | None = None) -> DeletionSummary:
        busy = in_use or set()
        return run_scratch_deletion(
            self.root,
            names,
            in_use=lambda name: name in busy,
            now=time.time(),
            events_path=self.events,
            emit=self.lines.append,
        )

    def event_lines(self) -> list[dict[str, object]]:
        if not self.events.exists():
            return []
        return [json.loads(line) for line in self.events.read_text().splitlines()]


class TestRunScratchDeletion:
    """The real case, made small: many tmp* git fixture repos, files 3 to 8 days old."""

    def test_a_big_due_session_directory_is_deleted_with_one_event(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "s-big", files=60, size=40, age_days=5)
        run = _Run(root)
        summary = run.go(["s-big"])
        assert not (root / "s-big").exists()
        assert summary.deleted == 1
        assert summary.freed_bytes == 2400
        events = run.event_lines()
        assert len(events) == 1
        assert events[0]["reason"] == EVENT_REASON_DUE
        assert events[0]["path"] == str(root / "s-big")
        assert events[0]["size_bytes"] == 2400
        assert events[0]["files"] == 60

    def test_a_small_entry_is_deleted_too_with_no_archive(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e", files=2, age_days=3)
        run = _Run(root)
        assert run.go(["e"]).deleted == 1
        assert not (root / "e").exists()
        assert not (tmp_path / "scratch-archive").exists()

    def test_a_keep_marker_wins(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e", files=60, age_days=30)
        (root / "e" / ".scratch-keep").write_text("keep")
        _Run(root).go(["e"])
        assert (root / "e").exists()

    def test_an_entry_in_use_wins(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e", files=60, age_days=30)
        _Run(root).go(["e"], in_use={"e"})
        assert (root / "e").exists()

    def test_progress_line_per_entry_and_event_written_as_each_completes(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "scratch"
        _tree(root / "a", files=6, age_days=5)
        _tree(root / "b", files=6, age_days=5)
        run = _Run(root)
        run.go(["a", "b"])
        assert len([line for line in run.lines if "deleted" in line]) == 2
        assert [event["path"] for event in run.event_lines()] == [
            str(root / "a"),
            str(root / "b"),
        ]

    def test_a_due_plain_file_is_deleted_without_a_traceback(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """#654: a file cannot hold a marker, so ENOTDIR is "no marker", not "kept"."""
        root = tmp_path / "scratch"
        root.mkdir()
        (root / "old.txt").write_text("x")
        run = _Run(root)
        with caplog.at_level("DEBUG"):
            summary = run.go(["old.txt"])
        assert summary.deleted == 1
        assert summary.skipped == ()
        assert not (root / "old.txt").exists()
        assert [r for r in caplog.records if r.exc_info] == []

    def test_a_plain_file_under_a_marked_ancestor_is_kept(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        root.mkdir()
        (root / ".scratch-keep").write_text("keep")
        (root / "old.txt").write_text("x")
        summary = _Run(root).go(["old.txt"])
        assert summary.deleted == 0
        assert (root / "old.txt").exists()

    def test_a_plain_file_in_use_is_still_kept(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        root.mkdir()
        (root / "old.txt").write_text("x")
        _Run(root).go(["old.txt"], in_use={"old.txt"})
        assert (root / "old.txt").exists()

    def test_a_missing_name_is_skipped(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        root.mkdir()
        assert _Run(root).go(["ghost"]).deleted == 0

    def test_a_symlink_entry_is_never_deleted(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        target = _tree(tmp_path / "t", files=6, age_days=30)
        root.mkdir()
        (root / "ln").symlink_to(target)
        _Run(root).go(["ln"])
        assert target.exists()


def test_append_event_writes_one_json_line(tmp_path: Path) -> None:
    path = tmp_path / "d" / "events.jsonl"
    append_event(path, {"a": 1})
    append_event(path, {"b": 2})
    assert [json.loads(x) for x in path.read_text().splitlines()] == [{"a": 1}, {"b": 2}]


class _Releaser:
    """Records the git-side steps the deletion asks for."""

    def __init__(self, *, fail: bool = False) -> None:
        self.marked: list[Path] = []
        self.prunes = 0
        self.fail = fail

    def mark(self, worktree: Path) -> None:
        if self.fail:
            raise RuntimeError("git listed no worktree of the project")
        self.marked.append(worktree)

    def prune(self) -> str:
        self.prunes += 1
        return "the registrations of the deleted worktrees were pruned"


def _release_run(
    root: Path, names: list[str], worktrees: dict[str, tuple[str, ...]], releaser: WorktreeReleaser
) -> tuple[DeletionSummary, list[str]]:
    lines: list[str] = []
    summary = run_scratch_deletion(
        root,
        names,
        in_use=lambda _name: False,
        now=time.time(),
        events_path=root.parent / "events.jsonl",
        emit=lines.append,
        worktrees=worktrees,
        release=releaser,
    )
    return summary, lines


class TestAReleasableWorktreeIsReleased:
    """An entry holding a releasable detached worktree: marked, deleted, then pruned (#651)."""

    def test_marks_the_worktree_deletes_and_prunes_once(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e" / "wt", files=2)
        _tree(root / "f", files=2)
        releaser = _Releaser()
        summary, lines = _release_run(root, ["e", "f"], {"e": ("e/wt",)}, releaser)
        assert summary.deleted == 2
        assert releaser.marked == [root / "e" / "wt"]
        assert releaser.prunes == 1
        assert any("registrations" in line for line in lines)

    def test_no_releasable_worktree_means_no_prune(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "f", files=2)
        releaser = _Releaser()
        _release_run(root, ["f"], {}, releaser)
        assert releaser.prunes == 0

    def test_a_mark_that_fails_keeps_the_entry(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e" / "wt", files=2)
        releaser = _Releaser(fail=True)
        summary, lines = _release_run(root, ["e"], {"e": ("e/wt",)}, releaser)
        assert summary.deleted == 0
        assert (root / "e").exists()
        assert releaser.prunes == 0
        assert any("NOT deleted" in line and "not marked" in line for line in lines)
        assert [error.split(":")[0] for error in summary.errors] == ["e"]

    def test_a_kept_entry_is_neither_marked_nor_pruned(self, tmp_path: Path) -> None:
        root = tmp_path / "scratch"
        _tree(root / "e" / "wt", files=2)
        (root / "e" / ".scratch-keep").write_text("keep")
        releaser = _Releaser()
        _release_run(root, ["e"], {"e": ("e/wt",)}, releaser)
        assert releaser.marked == []
        assert releaser.prunes == 0


class TestTheRealRecordIsPruned:
    def test_a_deleted_detached_worktree_leaves_no_record(self, tmp_path: Path) -> None:
        gp = build_git_project(tmp_path)
        target = gp.tree.root / "e" / "wt"
        git(gp.project, "worktree", "add", "-q", "--detach", str(target))
        summary, _lines = _release_run(
            gp.tree.root, ["e"], {"e": ("e/wt",)}, WorktreeRelease(gp.project)
        )
        assert summary.deleted == 1
        listing = run_git(gp.project, "worktree", "list", "--porcelain").stdout
        assert str(target) not in listing


class TestADirtyWorktreeIsReReadBeforeDeletion:
    """GitHub #822: the dirty check ran at classification only; a later edit was deleted."""

    def test_a_tracked_edit_made_after_classification_keeps_the_entry(self, tmp_path: Path) -> None:
        gp = build_git_project(tmp_path)
        target = gp.tree.root / "e" / "wt"
        git(gp.project, "worktree", "add", "-q", "--detach", str(target))
        (target / "src" / "app.py").write_text("print('edited after classification')\n")
        summary, lines = _release_run(
            gp.tree.root, ["e"], {"e": ("e/wt",)}, WorktreeRelease(gp.project)
        )
        assert summary.deleted == 0
        assert (target / "src" / "app.py").read_text() == "print('edited after classification')\n"
        assert any("src/app.py" in error for error in summary.errors)
        assert any("NOT deleted" in line for line in lines)

    def test_an_unreadable_status_keeps_the_entry(self, tmp_path: Path) -> None:
        gp = build_git_project(tmp_path)
        target = gp.tree.root / "e" / "wt"
        git(gp.project, "worktree", "add", "-q", "--detach", str(target))
        (target / ".git").write_text("gitdir: /nonexistent/admin\n")
        summary, _lines = _release_run(
            gp.tree.root, ["e"], {"e": ("e/wt",)}, WorktreeRelease(gp.project)
        )
        assert summary.deleted == 0
        assert target.exists()
