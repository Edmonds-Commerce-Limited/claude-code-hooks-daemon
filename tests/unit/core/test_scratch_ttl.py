"""Scratch by declared time limit: the sweep (Plan 00665 DESIGN-scratch-ttl.md, sections 1, 3, 4 and 8).

Every test uses an injected clock and a real temporary tree. Red until ``core/scratch_ttl.py`` exists.
"""

from __future__ import annotations

import os
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_ttl import TTL_FOLDERS, sweep_scratch

_T0 = 1_800_000_000.0
_MINUTE = 60.0
_HOUR = 3600.0


def _entry(root: Path, folder: str, name: str, *, mtime: float = _T0) -> Path:
    path = root / folder / name
    path.mkdir(parents=True)
    (path / "f.txt").write_text("x\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _sweep(root: Path, now: float) -> list[str]:
    report = sweep_scratch(root, now=now)
    return sorted(str(p.relative_to(root)) for p in report.removed)


class TestTheFolders:
    def test_the_folders_are_exactly_the_declared_limits(self) -> None:
        assert dict(TTL_FOLDERS) == {
            "ttl-1m": 60.0,
            "ttl-5m": 300.0,
            "ttl-60m": 3600.0,
            "ttl-24h": 86400.0,
        }


class TestTheSweep:
    def test_each_folder_removes_only_what_is_past_its_own_limit(self, tmp_path: Path) -> None:
        _entry(tmp_path, "ttl-5m", "short")
        _entry(tmp_path, "ttl-24h", "long")
        sweep_scratch(tmp_path, now=_T0)  # first sight

        assert _sweep(tmp_path, _T0 + 6 * _MINUTE) == ["ttl-5m/short"]
        assert (tmp_path / "ttl-24h" / "long").is_dir()
        assert _sweep(tmp_path, _T0 + 25 * _HOUR) == ["ttl-24h/long"]

    def test_age_is_counted_from_first_sight_not_from_an_old_mtime(self, tmp_path: Path) -> None:
        # A `mv` or `cp -p` keeps a months-old mtime; the entry still gets its full limit.
        moved = _entry(tmp_path, "ttl-60m", "moved-in", mtime=_T0 - 90 * 24 * _HOUR)

        assert _sweep(tmp_path, _T0) == []
        assert _sweep(tmp_path, _T0 + 59 * _MINUTE) == []
        assert moved.is_dir()
        assert _sweep(tmp_path, _T0 + 61 * _MINUTE) == ["ttl-60m/moved-in"]

    def test_the_record_is_one_small_file_per_folder_and_is_never_swept(self, tmp_path: Path) -> None:
        _entry(tmp_path, "ttl-5m", "a")
        _entry(tmp_path, "ttl-5m", "b")

        sweep_scratch(tmp_path, now=_T0)

        assert sorted(p.name for p in (tmp_path / "ttl-5m").iterdir()) == [".first-seen", "a", "b"]
        sweep_scratch(tmp_path, now=_T0 + 10 * _MINUTE)
        assert sorted(p.name for p in (tmp_path / "ttl-5m").iterdir()) == [".first-seen"]

    def test_a_lost_record_makes_entries_age_from_now_never_earlier(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-60m", "kept-by-loss")
        sweep_scratch(tmp_path, now=_T0)
        (tmp_path / "ttl-60m" / ".first-seen").unlink()

        assert _sweep(tmp_path, _T0 + 2 * _HOUR) == []  # first sight again, now
        assert entry.is_dir()
        assert _sweep(tmp_path, _T0 + 3 * _HOUR + _MINUTE) == ["ttl-60m/kept-by-loss"]

    def test_a_corrupt_record_is_treated_as_lost(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-5m", "c")
        sweep_scratch(tmp_path, now=_T0)
        (tmp_path / "ttl-5m" / ".first-seen").write_text("{not json", encoding="utf-8")

        assert _sweep(tmp_path, _T0 + 10 * _MINUTE) == []
        assert entry.is_dir()
        assert _sweep(tmp_path, _T0 + 16 * _MINUTE) == ["ttl-5m/c"]

    def test_writing_inside_an_entry_does_not_extend_its_limit(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-5m", "busy")
        sweep_scratch(tmp_path, now=_T0)
        (entry / "later.txt").write_text("y\n", encoding="utf-8")
        os.utime(entry, (_T0 + 4 * _MINUTE, _T0 + 4 * _MINUTE))

        assert _sweep(tmp_path, _T0 + 6 * _MINUTE) == ["ttl-5m/busy"]

    def test_a_stray_outside_the_folders_is_swept_as_24h(self, tmp_path: Path) -> None:
        stray = tmp_path / "old-pile"
        stray.mkdir()
        sweep_scratch(tmp_path, now=_T0)

        assert _sweep(tmp_path, _T0 + 23 * _HOUR) == []
        assert _sweep(tmp_path, _T0 + 25 * _HOUR) == ["old-pile"]
        assert not stray.exists()

    def test_every_removal_is_reported_with_its_age(self, tmp_path: Path) -> None:
        _entry(tmp_path, "ttl-1m", "probe")
        sweep_scratch(tmp_path, now=_T0)

        report = sweep_scratch(tmp_path, now=_T0 + 2 * _MINUTE)

        ((path, age),) = report.events
        assert path == tmp_path / "ttl-1m" / "probe"
        assert age == 2 * _MINUTE


class TestWhatTheSweepNeverDoes:
    def test_an_entry_holding_a_git_at_its_top_is_never_removed_and_is_named(self, tmp_path: Path) -> None:
        clone = _entry(tmp_path, "ttl-5m", "a-clone")
        (clone / ".git").mkdir()
        sweep_scratch(tmp_path, now=_T0)

        report = sweep_scratch(tmp_path, now=_T0 + 10 * _HOUR)

        assert report.removed == ()
        assert report.left_for_the_worktree_rule == (clone,)
        assert clone.is_dir()

    def test_a_symlink_entry_is_removed_as_a_link_and_its_target_survives(self, tmp_path: Path) -> None:
        target = tmp_path.parent / f"{tmp_path.name}-outside"
        target.mkdir()
        (target / "keep.txt").write_text("k\n", encoding="utf-8")
        (tmp_path / "ttl-5m").mkdir()
        link = tmp_path / "ttl-5m" / "link"
        link.symlink_to(target)
        sweep_scratch(tmp_path, now=_T0)

        assert _sweep(tmp_path, _T0 + 10 * _MINUTE) == ["ttl-5m/link"]
        assert not link.is_symlink()
        assert (target / "keep.txt").read_text(encoding="utf-8") == "k\n"

    def test_an_entry_already_gone_counts_as_success(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-5m", "raced")
        _entry(tmp_path, "ttl-5m", "neighbour")
        sweep_scratch(tmp_path, now=_T0)
        for child in entry.iterdir():
            child.unlink()
        entry.rmdir()  # another runner got there first

        report = sweep_scratch(tmp_path, now=_T0 + 10 * _MINUTE)

        assert report.failed == ()
        assert report.removed == (tmp_path / "ttl-5m" / "neighbour",)

    def test_a_mount_below_an_entry_is_never_descended(self, tmp_path: Path) -> None:
        entry = _entry(tmp_path, "ttl-5m", "with-mount")
        mounted = entry / "mnt"
        mounted.mkdir()
        (mounted / "precious.txt").write_text("p\n", encoding="utf-8")
        root_device = os.lstat(tmp_path).st_dev

        def device_of(path: Path) -> int:
            return root_device + 1 if path == mounted or mounted in path.parents else root_device

        sweep_scratch(tmp_path, now=_T0, device_of=device_of)
        report = sweep_scratch(tmp_path, now=_T0 + 10 * _MINUTE, device_of=device_of)

        assert (mounted / "precious.txt").exists()
        assert report.failed == (entry,)
