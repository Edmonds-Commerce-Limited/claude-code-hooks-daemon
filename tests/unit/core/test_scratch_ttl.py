"""Scratch by declared time limit: the sweep (Plan 00665 DESIGN-scratch-ttl.md, sections 1, 3, 4 and 8).

Age is the unix stamp ``scratch new`` puts in the entry's name; an unstamped stray ages from its
ctime. Every test uses an injected clock and a real temporary tree.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.scratch_ttl import TTL_FOLDERS, SweepReport, sweep_scratch

_T0 = 1_800_000_000
_MINUTE = 60
_HOUR = 3600
_LONG_AGO = _T0 - 90 * 24 * _HOUR


def _entry(root: Path, folder: str, name: str, *, stamp: int = _T0) -> Path:
    path = root / folder / f"{stamp}-{name}"
    path.mkdir(parents=True)
    (path / "f.txt").write_text("x\n", encoding="utf-8")
    os.utime(path, (_LONG_AGO, _LONG_AGO))  # mtime never matters
    return path


def _at_t0(_path: Path) -> float:
    return float(_T0)


def _report(
    root: Path,
    now: float,
    *,
    ctime_of: Callable[[Path], float] = _at_t0,
    device_of: Callable[[Path], int] | None = None,
    remove_tree: Callable[[Path], None] | None = None,
    clock: Callable[[], float] | None = None,
    budget_seconds: float | None = None,
) -> SweepReport:
    return sweep_scratch(
        root,
        now=now,
        ctime_of=ctime_of,
        device_of=device_of,
        remove_tree=remove_tree,
        clock=clock,
        budget_seconds=budget_seconds,
    )


def _removed(root: Path, now: float, *, ctime_of: Callable[[Path], float] = _at_t0) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in _report(root, now, ctime_of=ctime_of).removed)


def _plain_remove(path: Path) -> None:
    for child in path.iterdir():
        child.unlink()
    path.rmdir()


class TestTheFolders:
    def test_the_folders_are_exactly_the_declared_limits(self) -> None:
        assert dict(TTL_FOLDERS) == {
            "ttl-1m": 60.0,
            "ttl-5m": 300.0,
            "ttl-60m": 3600.0,
            "ttl-24h": 86400.0,
        }


class TestTheStamp:
    def test_each_folder_removes_only_what_is_past_its_own_limit(self, tmp_path: Path) -> None:
        _entry(tmp_path, "ttl-5m", "short")
        _entry(tmp_path, "ttl-24h", "long")

        assert _removed(tmp_path, _T0 + 4 * _MINUTE) == []
        assert _removed(tmp_path, _T0 + 6 * _MINUTE) == [f"ttl-5m/{_T0}-short"]
        assert _removed(tmp_path, _T0 + 25 * _HOUR) == [f"ttl-24h/{_T0}-long"]

    def test_an_old_mtime_from_a_copy_does_not_age_a_stamped_entry(self, tmp_path: Path) -> None:
        # _entry gives every entry a 90-day-old mtime, as `cp -p` or `tar -x` would.
        kept = _entry(tmp_path, "ttl-60m", "copied")

        assert _removed(tmp_path, _T0 + 59 * _MINUTE) == []
        assert kept.is_dir()
        assert _removed(tmp_path, _T0 + 61 * _MINUTE) == [f"ttl-60m/{_T0}-copied"]

    def test_a_stamp_a_little_ahead_is_clock_skew_and_is_kept_as_stamped(
        self, tmp_path: Path
    ) -> None:
        ahead = _entry(tmp_path, "ttl-5m", "skewed", stamp=_T0 + _MINUTE)
        _entry(tmp_path, "ttl-5m", "due")

        assert _removed(tmp_path, _T0 + 5 * _MINUTE + 30) == [f"ttl-5m/{_T0}-due"]
        assert ahead.is_dir()
        assert _removed(tmp_path, _T0 + 6 * _MINUTE + 30) == [f"ttl-5m/{_T0 + _MINUTE}-skewed"]

    def test_a_stamp_far_ahead_is_no_loophole_and_ages_by_ctime(self, tmp_path: Path) -> None:
        _entry(tmp_path, "ttl-5m", "forever", stamp=_T0 + 24 * _HOUR)

        assert _removed(tmp_path, _T0 + 4 * _MINUTE) == []
        assert _removed(tmp_path, _T0 + 6 * _MINUTE) == [f"ttl-5m/{_T0 + 24 * _HOUR}-forever"]

    @pytest.mark.parametrize(
        "name",
        [
            "2026-notes",  # a year: as a stamp it is 1970, deleted at once
            "1734912345678-x",  # 13 digits of milliseconds: as a stamp, kept for ever
            "20261223-report",  # a date
            "0000000001-x",  # ten digits, but long before any real stamp
            "9999999999-x",  # ten digits, far ahead
            "1800000000x-y",  # no dash after the digits
            "1800000000",  # no dash, no name
            "\uff11\uff18\uff10\uff10\uff10\uff10\uff10\uff10\uff10\uff10-x",  # full-width digits pass str.isdigit
        ],
    )
    def test_a_name_that_only_looks_like_a_stamp_ages_by_ctime(
        self, tmp_path: Path, name: str
    ) -> None:
        (tmp_path / "ttl-5m" / name).mkdir(parents=True)

        assert _removed(tmp_path, _T0 + 1 * _MINUTE) == []
        assert _removed(tmp_path, _T0 + 6 * _MINUTE) == [f"ttl-5m/{name}"]

    def test_the_sweep_keeps_no_state_of_its_own(self, tmp_path: Path) -> None:
        # b is made 8 minutes after a, so at +10 minutes it is 2 minutes old and not yet due. (A
        # stamp further ahead than the skew allowance is no stamp at all; see the far-ahead test.)
        _entry(tmp_path, "ttl-5m", "a")
        _entry(tmp_path, "ttl-5m", "b", stamp=_T0 + 8 * _MINUTE)

        _report(tmp_path, _T0 + 10 * _MINUTE)

        assert sorted(p.name for p in (tmp_path / "ttl-5m").iterdir()) == [f"{_T0 + 8 * _MINUTE}-b"]


class TestAnUnstampedStray:
    def test_a_stray_ages_from_its_ctime_so_an_old_mtime_never_removes_it_early(
        self, tmp_path: Path
    ) -> None:
        stray = tmp_path / "ttl-24h" / "no-stamp"
        stray.mkdir(parents=True)
        os.utime(stray, (_LONG_AGO, _LONG_AGO))

        assert _removed(tmp_path, _T0 + 23 * _HOUR) == []
        assert stray.is_dir()
        assert _removed(tmp_path, _T0 + 25 * _HOUR) == ["ttl-24h/no-stamp"]

    def test_a_stray_outside_the_folders_ages_from_its_ctime_as_24h(self, tmp_path: Path) -> None:
        stray = tmp_path / "old-pile"
        stray.mkdir()
        os.utime(stray, (_LONG_AGO, _LONG_AGO))

        assert _removed(tmp_path, _T0 + 23 * _HOUR) == []
        assert _removed(tmp_path, _T0 + 25 * _HOUR) == ["old-pile"]


class TestWhatTheSweepNeverRemoves:
    def test_a_git_directory_at_the_top_leaves_the_entry_for_the_worktree_rule(
        self, tmp_path: Path
    ) -> None:
        clone = _entry(tmp_path, "ttl-5m", "a-clone")
        (clone / ".git").mkdir()
        _entry(tmp_path, "ttl-5m", "plain")

        report = _report(tmp_path, _T0 + 10 * _HOUR)

        assert report.removed == (tmp_path / "ttl-5m" / f"{_T0}-plain",)
        assert report.left_for_the_worktree_rule == (clone,)

    def test_a_git_file_at_the_top_is_a_worktree_and_is_left(self, tmp_path: Path) -> None:
        linked = _entry(tmp_path, "ttl-5m", "a-worktree")
        (linked / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")

        assert _report(tmp_path, _T0 + 10 * _HOUR).left_for_the_worktree_rule == (linked,)

    def test_a_clone_one_level_down_is_left(self, tmp_path: Path) -> None:
        holder = _entry(tmp_path, "ttl-5m", "holder")
        (holder / "sub" / "repo" / ".git").mkdir(parents=True)

        report = _report(tmp_path, _T0 + 10 * _HOUR)

        assert report.left_for_the_worktree_rule == (holder,)
        assert holder.is_dir()

    def test_the_folders_and_the_root_are_never_removed(self, tmp_path: Path) -> None:
        for folder in TTL_FOLDERS:
            (tmp_path / folder).mkdir()
        _entry(tmp_path, "ttl-1m", "the-only-entry")

        report = _report(tmp_path, _T0 + 1000 * _HOUR)

        assert len(report.removed) == 1
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(TTL_FOLDERS)

    def test_a_folder_that_is_a_symlink_is_refused_and_its_target_survives(
        self, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path.parent / f"{tmp_path.name}-elsewhere"
        (elsewhere / f"{_T0}-victim").mkdir(parents=True)
        (tmp_path / "ttl-5m").symlink_to(elsewhere)

        report = _report(tmp_path, _T0 + 10 * _HOUR)

        assert (elsewhere / f"{_T0}-victim").is_dir()
        assert report.failed == (tmp_path / "ttl-5m",)

    def test_a_scratch_root_that_is_a_symlink_is_refused(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        _entry(real, "ttl-5m", "inside")
        link = tmp_path / "scratch"
        link.symlink_to(real)

        report = _report(link, _T0 + 10 * _HOUR)

        assert report.removed == ()
        assert report.failed == (link,)
        assert (real / "ttl-5m" / f"{_T0}-inside").is_dir()


class TestLinksMountsAndRaces:
    def test_a_symlink_entry_is_removed_as_a_link_and_its_target_survives(
        self, tmp_path: Path
    ) -> None:
        target = tmp_path.parent / f"{tmp_path.name}-outside"
        target.mkdir()
        (target / "keep.txt").write_text("k\n", encoding="utf-8")
        (tmp_path / "ttl-5m").mkdir()
        (tmp_path / "ttl-5m" / f"{_T0}-link").symlink_to(target)

        assert _removed(tmp_path, _T0 + 10 * _MINUTE) == [f"ttl-5m/{_T0}-link"]
        assert (target / "keep.txt").exists()

    def test_a_symlink_inside_an_entry_is_never_followed(self, tmp_path: Path) -> None:
        target = tmp_path.parent / f"{tmp_path.name}-outside-2"
        target.mkdir()
        (target / "keep.txt").write_text("k\n", encoding="utf-8")
        entry = _entry(tmp_path, "ttl-5m", "with-link")
        (entry / "out").symlink_to(target)

        assert _removed(tmp_path, _T0 + 10 * _MINUTE) == [f"ttl-5m/{_T0}-with-link"]
        assert (target / "keep.txt").exists()

    def test_a_mount_below_an_entry_is_never_descended(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-5m", "with-mount")
        mounted = entry / "mnt"
        mounted.mkdir()
        (mounted / "precious.txt").write_text("p\n", encoding="utf-8")
        root_device = os.lstat(tmp_path).st_dev

        def device_of(path: Path) -> int:
            return root_device + 1 if path == mounted or mounted in path.parents else root_device

        report = _report(tmp_path, _T0 + 10 * _MINUTE, device_of=device_of)

        assert (mounted / "precious.txt").exists()
        assert report.failed == (entry,)

    def test_an_entry_already_gone_is_success_and_the_rest_still_run(self, tmp_path: Path) -> None:
        raced = _entry(tmp_path, "ttl-5m", "raced")
        neighbour = _entry(tmp_path, "ttl-5m", "neighbour")

        def remove_tree(path: Path) -> None:
            if path == raced:
                raise FileNotFoundError(path)
            _plain_remove(path)

        report = _report(tmp_path, _T0 + 10 * _MINUTE, remove_tree=remove_tree)

        assert report.failed == ()
        assert neighbour in report.removed

    def test_an_entry_that_goes_while_its_device_is_read_counts_as_removed(
        self, tmp_path: Path
    ) -> None:
        raced = _entry(tmp_path, "ttl-5m", "raced")

        def device_of(path: Path) -> int:
            if raced in path.parents:
                path.unlink()
                raced.rmdir()
            return os.lstat(path).st_dev

        report = _report(tmp_path, _T0 + 10 * _MINUTE, device_of=device_of)

        assert report.removed == (raced,)
        assert report.failed == ()

    def test_a_child_that_goes_while_its_device_is_read_leaves_the_entry_to_the_next_run(
        self, tmp_path: Path
    ) -> None:
        raced = _entry(tmp_path, "ttl-5m", "raced")

        def device_of(path: Path) -> int:
            if raced in path.parents:
                path.unlink()
            return os.lstat(path).st_dev

        report = _report(tmp_path, _T0 + 10 * _MINUTE, device_of=device_of)

        assert (report.removed, report.failed) == ((), ())
        assert raced.is_dir()
        assert _report(tmp_path, _T0 + 10 * _MINUTE).removed == (raced,)

    def test_an_entry_it_may_not_remove_is_a_failure_and_the_rest_still_run(
        self, tmp_path: Path
    ) -> None:
        refused = _entry(tmp_path, "ttl-5m", "not-ours")
        other = _entry(tmp_path, "ttl-5m", "ours")

        def remove_tree(path: Path) -> None:
            if path == refused:
                raise PermissionError(path)
            _plain_remove(path)

        report = _report(tmp_path, _T0 + 10 * _MINUTE, remove_tree=remove_tree)

        assert report.failed == (refused,)
        assert report.removed == (other,)


class TestAnyOtherOsError:
    """Any OSError but ENOENT fails that one entry or folder; the rest of the run still goes."""

    def test_an_unreadable_directory_inside_an_entry_fails_only_that_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        locked = _entry(tmp_path, "ttl-5m", "locked")
        (locked / "sealed").mkdir()
        other = _entry(tmp_path, "ttl-5m", "other")
        real_scandir = os.scandir

        def scandir(path: os.PathLike[str] | str) -> Any:
            if Path(path) == locked / "sealed":
                raise OSError(errno.EACCES, "Permission denied", str(path))
            return real_scandir(path)

        monkeypatch.setattr(os, "scandir", scandir)

        report = _report(tmp_path, _T0 + 10 * _MINUTE)

        assert report.failed == (locked,)
        assert report.removed == (other,)
        assert (locked / "sealed").is_dir()

    def test_a_subdirectory_vanishing_mid_walk_never_reports_a_present_entry_as_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Its owner tidying, or a second runner: the child goes between being found and listed.
        entry = _entry(tmp_path, "ttl-5m", "tidying")
        (entry / "gone").mkdir()
        (entry / "gone" / "g.txt").write_text("g\n", encoding="utf-8")
        (entry / "stays").mkdir()
        (entry / "stays" / "s.txt").write_text("s\n", encoding="utf-8")
        real_scandir = os.scandir

        def scandir(path: os.PathLike[str] | str) -> Any:
            if Path(path) == entry / "gone":
                (entry / "gone" / "g.txt").unlink()
                (entry / "gone").rmdir()
            return real_scandir(path)

        monkeypatch.setattr(os, "scandir", scandir)

        report = _report(tmp_path, _T0 + 10 * _MINUTE)

        assert (entry in report.removed) == (not os.path.lexists(entry))
        monkeypatch.setattr(os, "scandir", real_scandir)
        _report(tmp_path, _T0 + 10 * _MINUTE)
        assert not os.path.lexists(entry)

    def test_a_root_that_cannot_be_listed_is_reported_failed_never_raised(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_iterdir = Path.iterdir

        def iterdir(self: Path) -> Any:
            if self == tmp_path:
                raise OSError(errno.EACCES, "Permission denied", str(self))
            return real_iterdir(self)

        monkeypatch.setattr(Path, "iterdir", iterdir)

        report = _report(tmp_path, _T0 + 10 * _MINUTE)

        assert report.failed == (tmp_path,)
        assert report.events == ((tmp_path, "failed", 0.0),)

    def test_a_folder_that_fails_has_its_event(self, tmp_path: Path) -> None:
        (tmp_path / "ttl-5m").write_text("a file where a folder belongs\n", encoding="utf-8")

        report = _report(tmp_path, _T0 + 10 * _MINUTE)

        assert report.failed == (tmp_path / "ttl-5m",)
        assert report.events == ((tmp_path / "ttl-5m", "failed", 0.0),)

    def test_a_removal_refused_by_the_filesystem_fails_only_that_entry(
        self, tmp_path: Path
    ) -> None:
        busy = _entry(tmp_path, "ttl-5m", "busy")
        other = _entry(tmp_path, "ttl-5m", "other")

        def remove_tree(path: Path) -> None:
            if path == busy:
                raise OSError(errno.EBUSY, "Device or resource busy", str(path))
            _plain_remove(path)

        report = _report(tmp_path, _T0 + 10 * _MINUTE, remove_tree=remove_tree)

        assert report.failed == (busy,)
        assert report.removed == (other,)

    def test_a_folder_that_cannot_be_listed_fails_and_the_other_folders_still_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(tmp_path, "ttl-1m", "hidden")
        kept_going = _entry(tmp_path, "ttl-5m", "visible")
        real_iterdir = Path.iterdir

        def iterdir(self: Path) -> Any:
            if self == tmp_path / "ttl-1m":
                raise OSError(errno.EACCES, "Permission denied", str(self))
            return real_iterdir(self)

        monkeypatch.setattr(Path, "iterdir", iterdir)

        report = _report(tmp_path, _T0 + 10 * _MINUTE)

        assert report.failed == (tmp_path / "ttl-1m",)
        assert report.removed == (kept_going,)


class TestTheReport:
    def test_every_outcome_is_an_event_with_its_age(self, tmp_path: Path) -> None:
        gone = _entry(tmp_path, "ttl-1m", "probe")
        clone = _entry(tmp_path, "ttl-1m", "clone")
        (clone / ".git").mkdir()

        report = _report(tmp_path, _T0 + 2 * _MINUTE)

        assert sorted(report.events) == sorted(
            [(gone, "removed", 2.0 * _MINUTE), (clone, "left-for-worktree-rule", 2.0 * _MINUTE)]
        )

    def test_a_run_past_its_budget_stops_says_so_and_the_next_run_finishes(
        self, tmp_path: Path
    ) -> None:
        for n in range(5):
            _entry(tmp_path, "ttl-5m", f"e{n}")
        ticks = iter(range(0, 1000, 10))

        def clock() -> float:
            return float(next(ticks))

        first = _report(tmp_path, _T0 + 10 * _MINUTE, clock=clock, budget_seconds=25.0)

        assert first.incomplete
        assert 0 < len(first.removed) < 5
        second = _report(tmp_path, _T0 + 10 * _MINUTE)
        assert len(second.removed) == 5 - len(first.removed)
        assert not second.incomplete

    def test_a_budget_that_ends_inside_one_large_entry_is_incomplete_not_failed(
        self, tmp_path: Path
    ) -> None:
        # The real remover, on a real tree: it checks the budget as it goes, file by file.
        big = _entry(tmp_path, "ttl-5m", "big")
        for n in range(50):
            (big / f"part-{n}.bin").write_bytes(b"x")
        ticks = iter(range(10_000))

        def clock() -> float:
            return float(next(ticks))

        first = _report(tmp_path, _T0 + 10 * _MINUTE, clock=clock, budget_seconds=10.0)

        assert first.incomplete
        assert first.failed == ()
        assert big not in first.removed
        assert _report(tmp_path, _T0 + 10 * _MINUTE).removed == (big,)
        assert not big.exists()


class TestTheBudgetInsideTheWalk:
    def test_a_budget_that_ends_inside_the_walk_leaves_the_entry_whole_and_incomplete(
        self, tmp_path: Path
    ) -> None:
        # The .git and device walk runs before anything is removed; a deep tree's walk alone
        # can overrun the budget, so the walk checks it too, directory by directory.
        deep = _entry(tmp_path, "ttl-5m", "deep")
        level = deep
        for n in range(40):
            level = level / f"d{n}"
        level.mkdir(parents=True)
        ticks = iter(range(10_000))

        def clock() -> float:
            return float(next(ticks))

        first = _report(tmp_path, _T0 + 10 * _MINUTE, clock=clock, budget_seconds=10.0)

        assert first.incomplete
        assert first.removed == ()
        assert first.failed == ()
        assert level.is_dir()
        assert (deep / "f.txt").exists()
        assert _report(tmp_path, _T0 + 10 * _MINUTE).removed == (deep,)


class TestTheRealRemover:
    def test_it_removes_a_deep_real_tree_and_never_follows_a_link_anywhere_in_it(
        self, tmp_path: Path
    ) -> None:
        outside = tmp_path.parent / f"{tmp_path.name}-untouchable"
        (outside / "inner").mkdir(parents=True)
        (outside / "inner" / "keep.txt").write_text("k\n", encoding="utf-8")
        entry = _entry(tmp_path, "ttl-5m", "deep")
        (entry / "a" / "b" / "c").mkdir(parents=True)
        (entry / "a" / "b" / "c" / "leaf.txt").write_text("l\n", encoding="utf-8")
        (entry / "a" / "b" / "to-dir").symlink_to(outside)
        (entry / "a" / "to-file").symlink_to(outside / "inner" / "keep.txt")

        report = sweep_scratch(tmp_path, now=_T0 + 10 * _MINUTE)

        assert report.removed == (entry,)
        assert not entry.exists()
        assert (outside / "inner" / "keep.txt").read_text(encoding="utf-8") == "k\n"
        assert sorted(str(p.relative_to(outside)) for p in outside.rglob("*")) == [
            "inner",
            "inner/keep.txt",
        ]
