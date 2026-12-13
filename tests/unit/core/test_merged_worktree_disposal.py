"""A proven-merged worktree's untracked leftovers are disposable (Plan 00657, #632).

Real git repositories: a main checkout with a linked worktree holding the leftovers the
issue names (reports, out files, commit-message files, in-TTL scratch).
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core import merged_worktree_disposal as disposal

#: Two days on: the scratch these fixtures build is past the 24h scratch TTL at this time.
_TWO_DAYS = 48 * 3600


def merged_leftovers_disposable(worktree: Path, blockers: tuple[str, ...], **kwargs: Any) -> bool:
    """The real check, judged two days from now with the default scratch config."""
    kwargs.setdefault("scratch", ScratchConfig())
    kwargs.setdefault("now", time.time() + _TWO_DAYS)
    return disposal.merged_leftovers_disposable(worktree, blockers, **kwargs)


def dispose_leftovers(worktree: Path, **kwargs: Any) -> disposal.Disposal:
    """The real disposal, two days from now with the default scratch config."""
    kwargs.setdefault("scratch", ScratchConfig())
    kwargs.setdefault("now", time.time() + _TWO_DAYS)
    return disposal.dispose_leftovers(worktree, **kwargs)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("untracked/\n.claude/reports/\ncommit-msg.txt\n")
    (main / "tracked.txt").write_text("t")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    (wt / "untracked" / "scratch" / "s-x" / "entry").mkdir(parents=True)
    (wt / "untracked" / "scratch" / "s-x" / "entry" / "a.txt").write_text("in ttl")
    (wt / "untracked" / "out-1.txt").write_text("out")
    (wt / ".claude" / "reports").mkdir(parents=True)
    (wt / ".claude" / "reports" / "r.md").write_text("report")
    (wt / "commit-msg.txt").write_text("msg")
    return wt


def _blockers(wt: Path) -> tuple[str, ...]:
    return ("untracked/", ".claude/reports/", "commit-msg.txt")


class TestDisposable:
    def test_leftovers_only_is_disposable(self, worktree: Path) -> None:
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is True

    def test_an_untracked_source_file_is_not(self, worktree: Path) -> None:
        (worktree / "new_module.py").write_text("work = 1\n")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_modified_tracked_file_is_not(self, worktree: Path) -> None:
        (worktree / "tracked.txt").write_text("changed")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_keep_marker_inside_is_not(self, worktree: Path) -> None:
        keep = worktree / "untracked" / "scratch" / "s-x" / "entry" / ".scratch-keep"
        keep.write_text("keep")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_git_check_failure_blocker_is_not(self, worktree: Path) -> None:
        assert merged_leftovers_disposable(worktree, ("<git status failed: x>",)) is False


class TestDispose:
    def test_deletes_every_leftover_and_writes_one_event(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        events = tmp_path / "events.jsonl"
        result = dispose_leftovers(
            worktree, events_path=events, process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert result.deleted is True
        assert not (worktree / "untracked").exists()
        assert not (worktree / ".claude" / "reports").exists()
        assert not (worktree / "commit-msg.txt").exists()
        assert (worktree / "tracked.txt").exists()
        lines = [json.loads(line) for line in events.read_text().splitlines()]
        assert len(lines) == 1
        assert lines[0]["event"] == "worktree-leftovers-delete"
        assert lines[0]["path"] == str(worktree)
        assert lines[0]["files"] == 4
        assert lines[0]["reason"] == "merged-worktree"
        assert not (tmp_path / "scratch-archive").exists()

    def test_a_live_process_inside_refuses(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {7: worktree / "untracked"},
        )
        assert result.deleted is False
        assert "live process" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_unreadable_liveness_refuses(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(worktree, events_path=tmp_path / "e.jsonl", process_cwds=dict)
        assert result.deleted is False
        assert (worktree / "untracked").exists()

    def test_a_locked_worktree_refuses(self, worktree: Path, tmp_path: Path) -> None:
        _git(worktree, "worktree", "lock", str(worktree))
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert "locked" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_a_keep_marker_refuses(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "untracked" / "scratch" / "s-x" / ".scratch-keep").write_text("keep")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert "scratch-keep" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_an_untracked_source_file_is_never_deleted(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        source = worktree / "new_module.py"
        source.write_text("work = 1\n")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert source.read_text() == "work = 1\n"
        assert (worktree / "untracked").exists()

    def test_tracked_changes_refuse(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "tracked.txt").write_text("changed")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert (worktree / "untracked").exists()


def _marked_worktree(tmp_path: Path, tracked: str, marker: str, kept: str) -> Path:
    """A worktree where git lists an ignored keep marker and its kept file one by one.

    A tracked file beside them stops `ls-files --directory` from folding them into one
    directory entry (review of #642 at f29e5097b4).
    """
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text(".scratch-keep\nkeep-me.md\n")
    (main / tracked).parent.mkdir(parents=True, exist_ok=True)
    (main / tracked).write_text("tracked")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    (wt / marker).write_text("keep")
    (wt / kept).parent.mkdir(parents=True, exist_ok=True)
    (wt / kept).write_text("kept work")
    return wt


_MARKER_CASES = [
    pytest.param("notes/README.txt", "notes/.scratch-keep", "notes/keep-me.md", id="beside"),
    pytest.param(
        "notes/sub/README.txt", "notes/.scratch-keep", "notes/sub/keep-me.md", id="ancestor"
    ),
]


class TestAKeepMarkerGitListsAsAFile:
    @pytest.mark.parametrize(("tracked", "marker", "kept"), _MARKER_CASES)
    def test_is_not_disposable(self, tmp_path: Path, tracked: str, marker: str, kept: str) -> None:
        wt = _marked_worktree(tmp_path, tracked, marker, kept)
        assert merged_leftovers_disposable(wt, ("notes/",)) is False

    @pytest.mark.parametrize(("tracked", "marker", "kept"), _MARKER_CASES)
    def test_is_never_deleted(self, tmp_path: Path, tracked: str, marker: str, kept: str) -> None:
        wt = _marked_worktree(tmp_path, tracked, marker, kept)
        result = dispose_leftovers(
            wt, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert result.deleted is False
        assert (wt / kept).read_text() == "kept work"
        assert (wt / marker).exists()
