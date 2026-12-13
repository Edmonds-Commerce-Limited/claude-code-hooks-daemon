"""Plan 00665 O10: a merged worktree holding only expired scratch is disposable.

Nothing is evacuated or archived: expired untracked scratch is deleted with the worktree.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.merged_worktree_disposal import (
    dispose_leftovers,
    merged_leftovers_disposable,
)
from tests.unit.core.test_merged_worktree_disposal import _git, age_tree


def _worktree(tmp_path: Path, ignore: str) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text(ignore)
    (main / "tracked.txt").write_text("t")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    entry = wt / "untracked" / "scratch" / "s-x" / "entry"
    entry.mkdir(parents=True)
    (entry / "a.txt").write_text("scratch")
    return wt


@pytest.fixture(params=["ignored", "not-ignored"])
def worktree(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """Scratch git-ignored, or untracked and not ignored: O10 treats both alike."""
    return _worktree(tmp_path, "untracked/\n" if request.param == "ignored" else "other/\n")


def _blockers(wt: Path) -> tuple[str, ...]:
    return ("untracked/",)


def _run(wt: Path, tmp_path: Path):
    return dispose_leftovers(
        wt, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/elsewhere")}
    )


class TestScratchOnlyWorktree:
    def test_past_ttl_is_disposable_and_deleted(self, worktree: Path, tmp_path: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is True
        result = _run(worktree, tmp_path)
        assert result.deleted is True
        assert not (worktree / "untracked" / "scratch").exists()
        assert not (tmp_path / "scratch-archive").exists()

    def test_in_ttl_is_kept(self, worktree: Path, tmp_path: Path) -> None:
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False
        result = _run(worktree, tmp_path)
        assert result.deleted is False
        assert (worktree / "untracked" / "scratch" / "s-x" / "entry" / "a.txt").exists()

    def test_one_new_file_among_old_ones_keeps(self, worktree: Path, tmp_path: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        (worktree / "untracked" / "scratch" / "s-x" / "fresh.txt").write_text("new")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_keep_marker_keeps(self, worktree: Path, tmp_path: Path) -> None:
        marker = worktree / "untracked" / "scratch" / "s-x" / ".scratch-keep"
        marker.write_text("keep")
        age_tree(worktree / "untracked" / "scratch")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False
        assert _run(worktree, tmp_path).deleted is False
        assert marker.exists()

    def test_never_ttl_keeps(self, worktree: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        never = ScratchConfig(untracked_ttl={"scratch": "*"})
        assert merged_leftovers_disposable(worktree, _blockers(worktree), scratch=never) is False

    def test_malformed_ttl_keeps(self, worktree: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        bad = ScratchConfig(untracked_ttl={"scratch": "soon"})
        assert merged_leftovers_disposable(worktree, _blockers(worktree), scratch=bad) is False

    def test_a_longer_ttl_keeps_what_the_default_would_remove(self, worktree: Path) -> None:
        age_tree(worktree / "untracked" / "scratch", hours=48)
        long = ScratchConfig(untracked_ttl={"scratch": "7d"})
        assert merged_leftovers_disposable(worktree, _blockers(worktree), scratch=long) is False


class TestOutsideTheScratchRoot:
    def test_an_untracked_file_outside_keeps(self, worktree: Path, tmp_path: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        source = worktree / "new_module.py"
        source.write_text("work = 1\n")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False
        assert _run(worktree, tmp_path).deleted is False
        assert source.exists()

    def test_a_dirty_tracked_file_keeps(self, worktree: Path, tmp_path: Path) -> None:
        age_tree(worktree / "untracked" / "scratch")
        (worktree / "tracked.txt").write_text("changed")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False
        assert _run(worktree, tmp_path).deleted is False
        assert (worktree / "untracked" / "scratch").exists()
