"""Plan 00665 O10: a merged worktree holding only expired scratch is disposable.

Nothing is evacuated or archived: expired untracked scratch is deleted with the worktree.
Age is the sweep's clock, so "expired" is reached by moving ``now`` forward, never by
back-dating mtimes (a copy that restores old mtimes keeps a fresh ctime).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.merged_worktree_disposal import (
    Disposal,
    dispose_leftovers,
    merged_leftovers_disposable,
)
from tests.unit.core.test_merged_worktree_disposal import _git

_CONFIG = ScratchConfig()


def _later() -> float:
    return time.time() + 48 * 3600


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
    return ("untracked/scratch/",)


def _disposable(
    wt: Path, *, now: float | None = None, scratch: ScratchConfig | None = _CONFIG
) -> bool:
    return merged_leftovers_disposable(
        wt, _blockers(wt), scratch=scratch, now=_later() if now is None else now
    )


def _run(wt: Path, tmp_path: Path, *, now: float | None = None) -> Disposal:
    return dispose_leftovers(
        wt,
        events_path=tmp_path / "e.jsonl",
        regenerable=(),
        prove_merged=lambda _worktree: None,
        process_cwds=lambda: {1: Path("/elsewhere")},
        scratch=_CONFIG,
        now=_later() if now is None else now,
    )


class TestScratchOnlyWorktree:
    def test_past_ttl_is_disposable_and_deleted(self, worktree: Path, tmp_path: Path) -> None:
        assert _disposable(worktree) is True
        result = _run(worktree, tmp_path)
        assert result.deleted is True
        assert not (worktree / "untracked" / "scratch").exists()
        assert not (tmp_path / "scratch-archive").exists()

    def test_in_ttl_is_kept(self, worktree: Path, tmp_path: Path) -> None:
        assert _disposable(worktree, now=time.time()) is False
        result = _run(worktree, tmp_path, now=time.time())
        assert result.deleted is False
        assert (worktree / "untracked" / "scratch" / "s-x" / "entry" / "a.txt").exists()

    def test_only_a_fresh_ctime_keeps(self, worktree: Path) -> None:
        """A copy that restored old mtimes is not expired: the sweep's clock reads the ctime."""
        scratch = worktree / "untracked" / "scratch"
        old = time.time() - 72 * 3600
        for path in sorted(scratch.rglob("*"), reverse=True):
            os.utime(path, (old, old))
        os.utime(scratch, (old, old))
        assert _disposable(worktree, now=time.time()) is False

    def test_one_new_file_among_old_ones_keeps(self, worktree: Path) -> None:
        fresh = worktree / "untracked" / "scratch" / "s-x" / "fresh.txt"
        fresh.write_text("new")
        later = time.time() + 30 * 3600
        os.utime(fresh, (later, later))
        assert _disposable(worktree, now=later + 3600) is False

    def test_keep_marker_keeps(self, worktree: Path, tmp_path: Path) -> None:
        marker = worktree / "untracked" / "scratch" / "s-x" / ".scratch-keep"
        marker.write_text("keep")
        assert _disposable(worktree) is False
        assert _run(worktree, tmp_path).deleted is False
        assert marker.exists()

    def test_a_deeply_nested_keep_marker_keeps(self, worktree: Path, tmp_path: Path) -> None:
        deep = worktree / "untracked" / "scratch" / "s-x" / "a" / "b" / "c" / "d" / "e" / "f" / "g"
        deep.mkdir(parents=True)
        (deep / ".scratch-keep").write_text("keep")
        assert _disposable(worktree) is False
        assert _run(worktree, tmp_path).deleted is False
        assert (deep / ".scratch-keep").exists()

    def test_never_ttl_keeps(self, worktree: Path) -> None:
        never = ScratchConfig(untracked_ttl={"scratch": "*"})
        assert _disposable(worktree, scratch=never) is False

    def test_malformed_ttl_keeps(self, worktree: Path) -> None:
        bad = ScratchConfig(untracked_ttl={"scratch": "soon"})
        assert _disposable(worktree, scratch=bad) is False

    def test_no_config_keeps(self, worktree: Path) -> None:
        assert _disposable(worktree, scratch=None) is False

    def test_a_longer_ttl_keeps_what_the_default_would_remove(self, worktree: Path) -> None:
        long = ScratchConfig(untracked_ttl={"scratch": "7d"})
        assert _disposable(worktree, scratch=long) is False

    def test_a_symlink_out_of_scratch_is_removed_but_not_its_target(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep me")
        (worktree / "untracked" / "scratch" / "s-x" / "link").symlink_to(outside)
        result = _run(worktree, tmp_path)
        assert result.deleted is True
        assert not (worktree / "untracked" / "scratch").exists()
        assert (outside / "precious.txt").read_text() == "keep me"


class TestOutsideTheScratchRoot:
    def test_an_untracked_file_outside_keeps(self, worktree: Path, tmp_path: Path) -> None:
        source = worktree / "new_module.py"
        source.write_text("work = 1\n")
        assert _disposable(worktree) is False
        assert _run(worktree, tmp_path).deleted is False
        assert source.exists()

    def test_a_dirty_tracked_file_keeps(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "tracked.txt").write_text("changed")
        assert _disposable(worktree) is False
        assert _run(worktree, tmp_path).deleted is False
        assert (worktree / "untracked" / "scratch").exists()


def test_a_staged_rename_into_scratch_keeps(tmp_path: Path) -> None:
    """git lists a rename as two fields (new, old); the untracked-file reading refuses it."""
    wt = _worktree(tmp_path, "other/\n")
    _git(wt, "mv", "tracked.txt", "untracked/scratch/s-x/moved.txt")
    assert _disposable(wt) is False
    assert _run(wt, tmp_path).deleted is False
    assert (wt / "untracked" / "scratch" / "s-x" / "moved.txt").exists()
