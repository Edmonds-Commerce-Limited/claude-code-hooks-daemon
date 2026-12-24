"""The per-prompt scratch step and what the sweep spares (Plan 00665 DESIGN-scratch-ttl.md).

A session directory is ``ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``, made once per UTC day. A long
session never sees SessionStart again, so every prompt records a sighting and makes today's
directory; the sweep spares the directories of every session seen within the live window.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import scratch_ttl
from claude_code_hooks_daemon.core.scratch_ttl_runner import (
    LOCK_WAIT_SECONDS,
    RECORD_NAME,
    SIGHTINGS_NAME,
    CwdCollection,
    TtlRunResult,
    run_ttl_scratch,
    session_scratch_step,
)
from tests.load_scaling import scaled_seconds

_MIDNIGHT = 1_799_971_200.0  # 2027-01-15T00:00:00Z
_T0 = _MIDNIGHT + 86_340.0  # 23:59 UTC
_HOUR = 3_600.0
_SESSION_A = "a" * 8
_SESSION_B = "b" * 8
_SESSION_C = "c" * 8
_PREFIX = "Your scratch directory for today: "


def _no_cwds() -> CwdCollection:
    return CwdCollection(cwds=(), unreadable=0)


class _Checkout:
    def __init__(self, tmp_path: Path) -> None:
        self.untracked = tmp_path / "main" / "untracked"
        self.root = self.untracked / "scratch"
        self.root.mkdir(parents=True)
        self.sightings = self.untracked / SIGHTINGS_NAME
        self.folder = self.root / "ttl-24h"

    def step(self, session: str, now: float) -> str | None:
        return session_scratch_step(self.root, session, now=now)

    def sweep(self, now: float, session: str | None = None) -> TtlRunResult:
        return run_ttl_scratch(
            self.root,
            (),
            now=now,
            session_id=session,
            record=self.untracked / RECORD_NAME,
            events=self.untracked / "events.jsonl",
            sightings=self.sightings,
            process_cwds=_no_cwds,
        )

    def names(self) -> list[str]:
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.is_dir() else []

    def dirs_of(self, session: str) -> list[Path]:
        return sorted(p for p in self.folder.iterdir() if p.name.endswith(f"-{session}"))


class TestLongSession:
    def test_a_new_utc_day_announces_a_new_directory_and_keeps_the_old_one(
        self, tmp_path: Path
    ) -> None:
        checkout = _Checkout(tmp_path)
        assert checkout.step(_SESSION_A, _T0) is not None
        (day_one,) = checkout.dirs_of(_SESSION_A)
        assert "-s-20270115-" in day_one.name

        line = checkout.step(_SESSION_A, _T0 + 660.0)  # 00:10 the next day

        assert line is not None and line.startswith(_PREFIX)
        both = checkout.dirs_of(_SESSION_A)
        assert len(both) == 2 and day_one in both
        assert str(both[1]) in line and "-s-20270116-" in both[1].name
        (day_one / "still-writable.txt").write_text("x\n", encoding="utf-8")

    def test_the_same_day_announces_nothing_more(self, tmp_path: Path) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_A, _T0)
        assert checkout.step(_SESSION_A, _T0 + 5.0) is None
        assert len(checkout.dirs_of(_SESSION_A)) == 1

    def test_both_day_directories_survive_25_hours_while_the_session_prompts(
        self, tmp_path: Path
    ) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_A, _T0)
        checkout.step(_SESSION_A, _T0 + 660.0)
        day_one, day_two = checkout.dirs_of(_SESSION_A)
        kept = day_two / "work.txt"
        kept.write_text("recent\n", encoding="utf-8")

        later = _T0 + 660.0 + 25 * _HOUR
        checkout.step(_SESSION_A, later)
        report = checkout.sweep(later)

        assert report.removed == 0
        assert day_one.is_dir() and day_two.is_dir() and kept.is_file()

    def test_both_go_once_the_session_has_been_quiet_over_24_hours(self, tmp_path: Path) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_A, _T0)
        checkout.step(_SESSION_A, _T0 + 660.0)
        last = _T0 + 660.0 + 25 * _HOUR
        checkout.step(_SESSION_A, last)

        checkout.sweep(last + 24 * _HOUR + 1.0)

        assert checkout.names() == []

    def test_an_unsighted_sessions_directory_is_swept_by_its_stamp(self, tmp_path: Path) -> None:
        checkout = _Checkout(tmp_path)
        orphan = checkout.folder / f"{int(_T0)}-s-20270115-{_SESSION_C}"
        orphan.mkdir(parents=True)
        checkout.step(_SESSION_A, _T0)

        checkout.sweep(_T0 + 25 * _HOUR, session=_SESSION_A)

        assert not orphan.exists()
        assert len(checkout.dirs_of(_SESSION_A)) == 1


class TestTwoSessions:
    def test_a_session_sighted_by_the_step_alone_keeps_its_directories(
        self, tmp_path: Path
    ) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_B, _T0)
        checkout.step(_SESSION_B, _T0 + 24 * _HOUR)
        day_one, _day_two = checkout.dirs_of(_SESSION_B)

        checkout.sweep(_T0 + 25 * _HOUR, session=_SESSION_A)

        assert day_one.is_dir()

    def test_a_sweep_with_no_prompting_session_still_spares_the_sighted(
        self, tmp_path: Path
    ) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_B, _T0)
        (day_one,) = checkout.dirs_of(_SESSION_B)
        checkout.step(_SESSION_B, _T0 + 24 * _HOUR)

        checkout.sweep(_T0 + 25 * _HOUR, session=None)

        assert day_one.is_dir()


class TestTheStepIsCheap:
    def test_a_repeat_prompt_walks_no_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkout = _Checkout(tmp_path)
        checkout.step(_SESSION_B, _T0)
        under_root: list[str] = []
        real_scandir = os.scandir
        real_listdir = os.listdir
        real_iterdir = Path.iterdir

        def watch(path: Any) -> None:
            if str(path).startswith(str(checkout.root)):
                under_root.append(str(path))

        def scandir(path: Any = ".") -> Any:
            watch(path)
            return real_scandir(path)

        def listdir(path: Any = ".") -> Any:
            watch(path)
            return real_listdir(path)

        def iterdir(self: Path) -> Any:
            watch(self)
            return real_iterdir(self)

        def forbidden(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("the per-prompt step must not sweep or walk")

        monkeypatch.setattr(os, "scandir", scandir)
        monkeypatch.setattr(os, "listdir", listdir)
        monkeypatch.setattr(Path, "iterdir", iterdir)
        monkeypatch.setattr(scratch_ttl, "_walk_bottom_up", forbidden)
        monkeypatch.setattr(scratch_ttl, "sweep_scratch", forbidden)
        monkeypatch.setattr(scratch_ttl, "migrate_scratch", forbidden)

        assert checkout.step(_SESSION_B, _T0 + 30.0) is None
        assert under_root == []
        record = json.loads(checkout.sightings.read_text(encoding="utf-8"))
        assert record[_SESSION_B] == _T0 + 30.0


_HOLDER = """
import fcntl, sys
lock = open(sys.argv[1], "a")
fcntl.flock(lock, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.read()
"""


class TestLockHeldByAnotherProcess:
    def test_the_step_gives_up_within_the_bound_and_says_so_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        checkout = _Checkout(tmp_path)
        lock_file = checkout.sightings.with_name(f".{checkout.sightings.name}.lock")
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, str(lock_file)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout is not None
            assert holder.stdout.readline().strip() == "held"
            caplog.set_level(logging.INFO)

            started = time.monotonic()
            line = checkout.step(_SESSION_A, _T0)
            elapsed = time.monotonic() - started
        finally:
            assert holder.stdin is not None
            holder.stdin.close()
            holder.wait(timeout=Timeout.QA_TEST_TIMEOUT)

        assert LOCK_WAIT_SECONDS < 0.5
        assert elapsed < scaled_seconds(0.5)
        assert not checkout.sightings.exists()
        assert line is not None and line.startswith(_PREFIX)
        skips = [
            r for r in caplog.records if r.levelno == logging.INFO and "skip" in r.getMessage()
        ]
        assert len(skips) == 1 and "lock" in skips[0].getMessage()


class TestUnrecordableSchedule:
    def test_the_migration_waits_and_the_notice_says_why(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        checkout = _Checkout(tmp_path)
        stray = checkout.root / "old-stray.txt"
        stray.write_text("x\n", encoding="utf-8")
        (checkout.untracked / RECORD_NAME).mkdir()  # a directory: the record cannot be replaced
        caplog.set_level(logging.WARNING)

        first = checkout.sweep(_T0)
        second = checkout.sweep(_T0 + 30 * _HOUR)

        for result in (first, second):
            assert result.notice is not None
            assert "the migration date could not be recorded (" in result.notice
            assert "it is announced again each run until it can be" in result.notice
            assert result.migrated == 0
        assert stray.is_file() and not (checkout.folder / stray.name).exists()
        assert any(r.levelno == logging.WARNING for r in caplog.records)
