"""The prompt-time TTL scratch step: the announced migration, then the sweep (Plan 00665 DESIGN-scratch-ttl.md).

Section 6 and 8.07: the migration runs on an announced date, at least one session ahead, so until it
has run the sweep touches only the four folders. Before then a root stray is never aged by ctime,
because the migration owes it a stamp and 24 hours. Section 3: one event line per entry the sweep
acted on goes to the disposal events file. The process-cwd collector feeds the migration's one
liveness skip, and a cwd it cannot read holds nothing (the reviewer's #1102 point: a setuid helper's
cwd is unreadable and is really at "/").
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_ttl import migration_notice
from claude_code_hooks_daemon.core.scratch_ttl_runner import (
    MIGRATION_NOTICE_SECONDS,
    SIGHTINGS_NAME,
    CwdCollection,
    TtlRunResult,
    collect_process_cwds,
    read_or_announce,
    record_sighting,
    run_ttl_scratch,
    schedule_line,
)

_NOW = 1_800_000_000.0
_DAY = 86_400.0


def _write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _no_cwds() -> CwdCollection:
    return CwdCollection(cwds=(), unreadable=0)


def _old_ctime(_path: Path) -> float:
    """Every unstamped path looks a month old: only the stamp or the schedule may save it."""
    return _NOW - 30 * _DAY


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class _Paths:
    def __init__(self, tmp_path: Path) -> None:
        untracked = tmp_path / "main" / "untracked"
        self.scratch = untracked / "scratch"
        self.scratch.mkdir(parents=True)
        self.record = untracked / "scratch-migration.json"
        self.events = untracked / "scratch-disposal-events.jsonl"

    def run(
        self,
        now: float,
        *,
        worktree_scratches: tuple[Path, ...] = (),
        session_id: str | None = None,
        process_cwds: Callable[[], CwdCollection] = _no_cwds,
    ) -> TtlRunResult:
        return run_ttl_scratch(
            self.scratch,
            worktree_scratches,
            now=now,
            session_id=session_id,
            record=self.record,
            events=self.events,
            process_cwds=process_cwds,
            ctime_of=_old_ctime,
        )

    def event_lines(self) -> list[dict[str, object]]:
        if not self.events.exists():
            return []
        return [json.loads(line) for line in self.events.read_text(encoding="utf-8").splitlines()]


class TestTheCwdCollector:
    @staticmethod
    def _proc(tmp_path: Path, *pids: str) -> Path:
        proc = tmp_path / "proc"
        for pid in pids:
            (proc / pid).mkdir(parents=True)
        (proc / "self").mkdir(parents=True, exist_ok=True)
        _write(proc / "uptime", "1 1\n")
        return proc

    def test_each_readable_pid_gives_its_cwd_and_other_names_are_ignored(
        self, tmp_path: Path
    ) -> None:
        proc = self._proc(tmp_path, "101", "202")
        where = {"101": "/work/a", "202": "/work/b"}

        found = collect_process_cwds(proc_root=proc, readlink=lambda link: where[link.parent.name])

        assert found == CwdCollection(cwds=(Path("/work/a"), Path("/work/b")), unreadable=0)

    def test_an_unreadable_cwd_holds_nothing_is_counted_and_logs_one_line(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        proc = self._proc(tmp_path, "101", "202", "303")

        def readlink(link: Path) -> str:
            if link.parent.name != "101":
                raise PermissionError(13, "Permission denied", str(link))
            return "/work/a"

        with caplog.at_level(logging.INFO):
            found = collect_process_cwds(proc_root=proc, readlink=readlink)

        assert found == CwdCollection(cwds=(Path("/work/a"),), unreadable=2)
        lines = [r.getMessage() for r in caplog.records if "could not be read" in r.getMessage()]
        assert len(lines) == 1
        assert "2 process" in lines[0]

    def test_a_process_that_exited_meanwhile_is_neither_a_cwd_nor_unreadable(
        self, tmp_path: Path
    ) -> None:
        proc = self._proc(tmp_path, "101")

        def gone(link: Path) -> str:
            raise FileNotFoundError(2, "No such file or directory", str(link))

        assert collect_process_cwds(proc_root=proc, readlink=gone) == CwdCollection(
            cwds=(), unreadable=0
        )

    def test_with_an_unreadable_cwd_every_entry_still_migrates(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "old-notes" / "a.txt")
        _write(paths.scratch / "s-20261220T191049Z-aaaaaaaa" / "b.txt")
        proc = self._proc(tmp_path, "1")

        def unreadable(link: Path) -> str:
            raise PermissionError(13, "Permission denied", str(link))

        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        result = paths.run(
            _NOW, process_cwds=lambda: collect_process_cwds(proc_root=proc, readlink=unreadable)
        )

        assert result.migrated == 2
        assert _names(paths.scratch) == ["ttl-24h"]


class TestTheSchedule:
    def test_the_first_sight_announces_a_date_one_notice_period_ahead(self, tmp_path: Path) -> None:
        record = tmp_path / "scratch-migration.json"

        schedule = read_or_announce(record, _NOW)

        assert schedule.announced_at == _NOW
        assert schedule.due_at == _NOW + MIGRATION_NOTICE_SECONDS
        assert schedule.done_at is None
        assert MIGRATION_NOTICE_SECONDS >= _DAY

    def test_a_later_sight_keeps_the_announced_date(self, tmp_path: Path) -> None:
        record = tmp_path / "scratch-migration.json"
        first = read_or_announce(record, _NOW)

        again = read_or_announce(record, _NOW + 3_600)

        assert again == first

    def test_an_unreadable_record_is_announced_again_which_only_delays(
        self, tmp_path: Path
    ) -> None:
        record = _write(tmp_path / "scratch-migration.json", "{not json")

        schedule = read_or_announce(record, _NOW)

        assert schedule.due_at == _NOW + MIGRATION_NOTICE_SECONDS

    def test_the_line_before_the_date_names_it_and_the_way_in(self, tmp_path: Path) -> None:
        schedule = read_or_announce(tmp_path / "r.json", _NOW)

        line = schedule_line(schedule, _NOW + 60)

        assert line is not None
        assert "2027-01-16T08:00:00Z" in line
        assert "ttl-24h" in line
        assert "scratch new <name> --ttl" in line

    def test_after_the_migration_the_line_is_the_migration_notice_until_the_removal(
        self, tmp_path: Path
    ) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "old-notes" / "a.txt")
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        paths.run(_NOW)
        schedule = read_or_announce(paths.record, _NOW + 60)

        assert schedule.done_at == _NOW
        assert schedule_line(schedule, _NOW + 60) == migration_notice(_NOW)
        assert schedule_line(schedule, _NOW + _DAY + 1) is None


class TestBeforeTheMigrationIsDue:
    def test_a_root_stray_is_never_aged_by_ctime(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "s-20261220T191049Z-aaaaaaaa" / "notes.txt")
        _write(paths.scratch / "loose.log")

        result = paths.run(_NOW)

        assert _names(paths.scratch) == ["loose.log", "s-20261220T191049Z-aaaaaaaa"]
        assert result.migrated == 0
        assert result.removed == 0

    def test_the_four_folders_are_still_swept(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "ttl-5m" / f"{int(_NOW) - 600}-probe" / "p.json")
        _write(paths.scratch / "ttl-5m" / f"{int(_NOW) - 60}-fresh" / "p.json")

        result = paths.run(_NOW)

        assert _names(paths.scratch / "ttl-5m") == [f"{int(_NOW) - 60}-fresh"]
        assert result.removed == 1

    def test_the_first_run_announces_when_no_session_start_did(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)

        result = paths.run(_NOW)

        assert read_or_announce(paths.record, _NOW + 1).due_at == _NOW + MIGRATION_NOTICE_SECONDS
        assert result.notice == schedule_line(read_or_announce(paths.record, _NOW), _NOW)


class TestOnceTheMigrationIsDue:
    def test_every_entry_moves_and_is_kept_its_full_24_hours(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "old-notes" / "a.txt")
        inner = tmp_path / "wt" / "untracked" / "scratch"
        _write(inner / "capture.txt")
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)

        result = paths.run(_NOW, worktree_scratches=(inner,))

        assert result.migrated == 2
        assert _names(paths.scratch / "ttl-24h") == [
            f"{int(_NOW)}-capture.txt",
            f"{int(_NOW)}-old-notes",
        ]
        assert _names(inner) == []
        paths.run(_NOW + _DAY - 60)
        assert len(_names(paths.scratch / "ttl-24h")) == 2
        paths.run(_NOW + _DAY + 60)
        assert _names(paths.scratch / "ttl-24h") == []

    def test_the_announced_migration_is_recorded_once(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        paths.run(_NOW)

        paths.run(_NOW + 60)

        assert read_or_announce(paths.record, _NOW + 60).done_at == _NOW

    def test_a_later_root_stray_is_stamped_on_sight_never_aged_by_ctime(
        self, tmp_path: Path
    ) -> None:
        paths = _Paths(tmp_path)
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        paths.run(_NOW)
        _write(paths.scratch / "made-later.log")

        result = paths.run(_NOW + 60)

        assert result.migrated == 1
        assert result.removed == 0
        assert _names(paths.scratch / "ttl-24h") == [f"{int(_NOW) + 60}-made-later.log"]

    def test_the_prompting_sessions_own_old_directory_waits_and_is_never_swept(
        self, tmp_path: Path
    ) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "s-20261220T191049Z-aaaaaaaa" / "notes.txt")
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)

        result = paths.run(_NOW, session_id="a" * 36)

        assert _names(paths.scratch) == ["s-20261220T191049Z-aaaaaaaa"]
        assert result.migrated == 0
        assert len(result.skipped) == 1

        once_it_ended = paths.run(_NOW + 3_600, session_id="b" * 36)

        assert once_it_ended.migrated == 1
        assert _names(paths.scratch / "ttl-24h") == [
            f"{int(_NOW) + 3_600}-s-20261220T191049Z-aaaaaaaa"
        ]


class TestEveryLiveSessionKeepsItsDirectory:
    """Review of call (i): a stamp is a rename, and a rename breaks every path a live session holds.

    The prompting session is not the only live one: every session the runner saw within the last
    24 hours is live, and its old-shape directory stays where it is, unstamped, until it goes quiet.
    """

    @staticmethod
    def _paths(tmp_path: Path) -> tuple[_Paths, Path]:
        paths = _Paths(tmp_path)
        return paths, paths.scratch.parent / SIGHTINGS_NAME

    def test_another_sessions_old_directory_stays_put_and_it_can_still_write_there(
        self, tmp_path: Path
    ) -> None:
        paths, sightings = self._paths(tmp_path)
        old = _write(paths.scratch / "s-20261220T191049Z-aaaaaaaa" / "notes.txt").parent
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        record_sighting(sightings, "a" * 36, now=_NOW - 3_600)

        result = run_ttl_scratch(
            paths.scratch,
            (),
            now=_NOW,
            session_id="b" * 36,
            record=paths.record,
            events=paths.events,
            sightings=sightings,
            process_cwds=_no_cwds,
            ctime_of=_old_ctime,
        )

        assert _names(paths.scratch) == ["s-20261220T191049Z-aaaaaaaa"]
        assert result.migrated == 0
        assert [reason for _path, reason in result.skipped] == [
            "its session is still live: moved once it ends"
        ]
        _write(old / "more.txt")
        assert (old / "more.txt").is_file()

    def test_a_session_quiet_for_over_24_hours_has_its_old_directory_moved(
        self, tmp_path: Path
    ) -> None:
        paths, sightings = self._paths(tmp_path)
        _write(paths.scratch / "s-20261220T191049Z-aaaaaaaa" / "notes.txt")
        read_or_announce(paths.record, _NOW - MIGRATION_NOTICE_SECONDS)
        record_sighting(sightings, "a" * 36, now=_NOW - _DAY - 1)

        result = run_ttl_scratch(
            paths.scratch,
            (),
            now=_NOW,
            session_id="b" * 36,
            record=paths.record,
            events=paths.events,
            sightings=sightings,
            process_cwds=_no_cwds,
            ctime_of=_old_ctime,
        )

        assert result.migrated == 1
        assert _names(paths.scratch / "ttl-24h") == [f"{int(_NOW)}-s-20261220T191049Z-aaaaaaaa"]

    def test_each_run_records_its_own_session_as_seen(self, tmp_path: Path) -> None:
        paths, sightings = self._paths(tmp_path)

        run_ttl_scratch(
            paths.scratch,
            (),
            now=_NOW,
            session_id="a" * 36,
            record=paths.record,
            events=paths.events,
            sightings=sightings,
            process_cwds=_no_cwds,
            ctime_of=_old_ctime,
        )

        assert record_sighting(sightings, "b" * 36, now=_NOW + 60) == ("a" * 36, "b" * 36)

    def test_the_record_forgets_sessions_quiet_for_over_24_hours(self, tmp_path: Path) -> None:
        _paths, sightings = self._paths(tmp_path)
        record_sighting(sightings, "a" * 36, now=_NOW - _DAY - 1)

        assert record_sighting(sightings, "b" * 36, now=_NOW) == ("b" * 36,)
        assert json.loads(sightings.read_text(encoding="utf-8")) == {"b" * 36: _NOW}

    def test_an_unreadable_record_is_started_again_and_still_counts_this_session(
        self, tmp_path: Path
    ) -> None:
        _paths, sightings = self._paths(tmp_path)
        _write(sightings, "{not json")

        assert record_sighting(sightings, "a" * 36, now=_NOW) == ("a" * 36,)


class TestTheEventsFile:
    def test_one_line_per_removed_entry_with_its_path_and_age(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        gone = _write(paths.scratch / "ttl-1m" / f"{int(_NOW) - 120}-probe")

        paths.run(_NOW)

        assert paths.event_lines() == [
            {
                "event": "ttl-sweep",
                "outcome": "removed",
                "path": str(gone),
                "age_seconds": 120,
                "at": int(_NOW),
            }
        ]

    def test_a_run_that_removes_nothing_writes_nothing(self, tmp_path: Path) -> None:
        paths = _Paths(tmp_path)
        _write(paths.scratch / "ttl-60m" / f"{int(_NOW) - 60}-fresh")

        paths.run(_NOW)

        assert not paths.events.exists()
