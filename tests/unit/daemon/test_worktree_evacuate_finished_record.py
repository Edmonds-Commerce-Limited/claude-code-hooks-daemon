"""A finished background command no longer pins a merged worktree's quiet scratch (N838).

``read_background_records`` holds a record for a day, because an exited wrapper's
child may still run. For the evacuation of a MERGED worktree that hold is released
for a record not shown running (no pid, or an exited one, N846) once the entry has
been quiet for ``branches.evacuation_quiet_minutes``: a running child is also seen
by the ``/proc`` scans. Every other hold stays: a pid that is running, an entry
changed inside the window.

Real repository, real linked worktree, real classification, store and GNU tar.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import (
    _git_identity,
    _heads,
    _worktree,
)
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import main as _merged_main
from tests.unit.daemon.test_worktree_evacuate_quiet import (
    _ELSEWHERE,
    _SESSION,
    _entry,
    _kept,
    _scratch,
    _sweep,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import scratch_liveness
from claude_code_hooks_daemon.core.branch_cleanup import CleanupReport, clean_sweep, render
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams, sweep_evacuator

__all__ = ["_git_identity"]

main = _merged_main

_HOUR = 3600.0
_MINUTE = 60.0
_NAME = "merged-work"


def _exited_pid() -> int:
    """The pid of a process that has finished and been reaped."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _record(main: Path, entry: Path, **extra: object) -> None:
    """A tracker record in the main checkout whose command names ``entry``, written now."""
    path = get_untracked_dir(main) / "background-processes.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"command": f"tail -f {entry.resolve()}/a.txt", "recorded_at": time.time(), **extra}
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")


class TestFinishedRecordReleasedOnceQuiet:
    def test_an_exited_pid_record_on_a_quiet_entry_is_released_and_archived(
        self, main: Path
    ) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=2 * _HOUR)

        lines = "\n".join(render(report))
        assert not _worktree(main).exists(), lines
        assert _NAME not in _heads(main), lines
        assert "restore" in lines, lines
        assert "RELEASED" in lines, lines
        assert "no running process is recorded for it" in lines, lines

    def test_a_record_with_no_pid_on_a_quiet_entry_is_released_and_archived(
        self, main: Path
    ) -> None:
        """N846: no record carries a pid, so a pid-less one must not pin the branch for a day."""
        entry = _entry(main)
        _record(main, entry)

        report = _sweep(main, ahead=2 * _HOUR)

        lines = "\n".join(render(report))
        assert not _worktree(main).exists(), lines
        assert "RELEASED" in lines, lines
        assert "no running process is recorded for it" in lines, lines
        assert "process exited" not in lines, lines

    def test_a_shell_backgrounded_record_on_a_quiet_entry_is_released(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry, run_in_background=False)

        report = _sweep(main, ahead=2 * _HOUR)

        assert not _worktree(main).exists(), "\n".join(render(report))

    def test_a_record_with_no_pid_on_an_entry_changed_inside_the_window_holds(
        self, main: Path
    ) -> None:
        entry = _entry(main)
        _record(main, entry)

        report = _sweep(main, ahead=30 * _MINUTE)

        assert "quiet window" in _kept(main, report)

    def test_a_record_with_no_pid_and_a_live_process_in_the_entry_holds(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry)

        report = _sweep(main, ahead=2 * _HOUR, classify_cwds={4242: entry.resolve()})

        assert "fresh: LIVE" in _kept(main, report)

    def test_a_record_whose_pid_is_running_still_holds(self, main: Path) -> None:
        entry = _entry(main)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            _record(main, entry, pid=child.pid)

            report = _sweep(main, ahead=2 * _HOUR)

            assert "fresh: LIVE" in _kept(main, report)
        finally:
            child.kill()
            child.wait()

    def test_an_entry_changed_inside_the_quiet_window_still_holds(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=30 * _MINUTE)

        text = _kept(main, report)
        assert "fresh: LIVE" in text
        assert "quiet window" in text

    def test_an_entry_a_live_process_works_in_still_holds(self, main: Path) -> None:
        """The ``/proc`` scans still decide: a process inside the entry holds it."""
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=2 * _HOUR, classify_cwds={4242: entry.resolve()})

        assert "fresh: LIVE" in _kept(main, report)


def _quiet_config(main: Path, quiet_minutes: int, ttl_hours: int | None = None) -> None:
    ttl = "" if ttl_hours is None else f"scratch:\n  untracked_ttl:\n    scratch: {ttl_hours}h\n"
    (main / ".claude" / "hooks-daemon.yaml").write_text(
        f"version: '2.0'\n{ttl}branches:\n  evacuation_quiet_minutes: {quiet_minutes}\n"
    )


def _sweep_reading(
    main: Path,
    reading: ProcessCwdReading,
    monkeypatch: pytest.MonkeyPatch,
    *,
    ahead: float,
    dry_run: bool = False,
) -> CleanupReport:
    """Sweep where the classification reads ``reading`` as the process table (open files, argv)."""
    monkeypatch.setattr(scratch_liveness, "read_process_cwds", lambda: reading)
    evacuator = sweep_evacuator(
        main,
        seams=EvacuateSeams(wall_clock=lambda: time.time() + ahead),
        process_cwds=lambda: dict(_ELSEWHERE),
    )
    return clean_sweep(
        main,
        BranchesConfig(),
        dry_run=dry_run,
        untracked=main / "untracked",
        evacuate=evacuator,
    )


def _evacuator(
    main: Path, *, ahead: float
) -> Callable[[str, Path, bool], tuple[bool, tuple[str, ...]]]:
    return sweep_evacuator(
        main,
        seams=EvacuateSeams(
            wall_clock=lambda: time.time() + ahead, process_cwds=lambda: dict(_ELSEWHERE)
        ),
        process_cwds=lambda: dict(_ELSEWHERE),
    )


class TestTheQuietWindowIsThisHoldsOwn:
    def test_it_holds_a_due_entry_changed_inside_a_window_longer_than_the_ttl(
        self, main: Path
    ) -> None:
        """TTL 1h, window 180 min, changed 90 min ago: only the finished-record hold says so."""
        _quiet_config(main, quiet_minutes=180, ttl_hours=1)
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=90 * _MINUTE)

        text = _kept(main, report)
        assert "no running process is recorded for it; the entry changed inside the quiet" in text

    def test_a_zero_minute_window_does_not_release_inside_the_one_minute_floor(
        self, main: Path
    ) -> None:
        _quiet_config(main, quiet_minutes=0)
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=20.0)

        assert "no running process is recorded for it; the entry changed inside" in _kept(
            main, report
        )

    def test_a_zero_minute_window_releases_once_past_the_floor(self, main: Path) -> None:
        _quiet_config(main, quiet_minutes=0)
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        report = _sweep(main, ahead=45 * _MINUTE)

        assert not _worktree(main).exists(), "\n".join(render(report))


class TestDryRunAgreesWithApply:
    def test_the_preview_offers_what_apply_archives(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        preview = _sweep(main, ahead=2 * _HOUR, dry_run=True)

        assert "would archive the scratch" in "\n".join(render(preview))
        assert _worktree(main).is_dir()
        assert not (main / "untracked" / "scratch-archive").exists()

        passes, lines = _evacuator(main, ahead=2 * _HOUR)(_NAME, _worktree(main), True)
        text = "\n".join(lines)
        assert passes, text
        assert "will be archived restorable" in text, text
        assert "ARCHIVED" not in text, text

        applied = _sweep(main, ahead=2 * _HOUR)
        assert not _worktree(main).exists(), "\n".join(render(applied))

    def test_the_preview_and_apply_both_refuse_a_changed_entry(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())

        preview = _sweep(main, ahead=30 * _MINUTE, dry_run=True)
        assert "would archive the scratch" not in "\n".join(render(preview))
        _kept(main, _sweep(main, ahead=30 * _MINUTE))


class TestEveryOtherScanStillHolds:
    def test_a_deep_file_changed_while_the_directory_mtime_is_unchanged_holds(
        self, main: Path
    ) -> None:
        entry = _entry(main)
        deep = entry / "sub" / "deeper"
        deep.mkdir(parents=True)
        (deep / "late.txt").write_bytes(b"late")
        _record(main, entry, pid=_exited_pid())
        late = time.time() + 90 * _MINUTE  # changed 30 minutes before the clock below
        os.utime(deep / "late.txt", (late, late))
        quiet = time.time()
        for directory in (deep, entry / "sub", entry):
            os.utime(directory, (quiet, quiet))
        os.utime(entry / "a.txt", (quiet, quiet))

        report = _sweep(main, ahead=2 * _HOUR)

        assert "quiet window" in _kept(main, report)

    def test_a_process_holding_a_file_in_the_entry_open_holds(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())
        reading = ProcessCwdReading(
            dict(_ELSEWHERE), (), open_paths={4242: ((entry / "a.txt").resolve(),)}
        )

        report = _sweep_reading(main, reading, monkeypatch, ahead=2 * _HOUR)

        assert "holds a file inside the entry open" in _kept(main, report)

    def test_a_process_naming_the_entry_in_argv_or_environment_holds(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entry = _entry(main)
        _record(main, entry, pid=_exited_pid())
        reading = ProcessCwdReading(
            dict(_ELSEWHERE), (), texts={4242: f"python\0{entry.resolve()}/a.txt\0"}
        )

        report = _sweep_reading(main, reading, monkeypatch, ahead=2 * _HOUR)

        assert "names the entry in its command line or environment" in _kept(main, report)

    def test_a_pid_without_a_start_time_holds_while_any_process_has_that_pid(
        self, main: Path
    ) -> None:
        entry = _entry(main)
        _record(main, entry, pid=os.getpid())

        report = _sweep(main, ahead=2 * _HOUR)

        assert "fresh: LIVE" in _kept(main, report)

    def test_a_record_naming_an_entry_in_a_session_directory_is_released_once_quiet(
        self, main: Path
    ) -> None:
        ensure_session_dir(
            _scratch(main),
            "abcdefgh-1234-5678",
            now=datetime.now(UTC),
            checkout="the-worktree",
            branch="merged-work",
            name=_SESSION,
        )
        child = _scratch(main) / _SESSION / "child"
        child.mkdir()
        (child / "a.txt").write_bytes(b"in a session")
        _record(main, child, pid=_exited_pid())

        report = _sweep(main, ahead=2 * _HOUR)

        lines = "\n".join(render(report))
        assert not _worktree(main).exists(), lines
        assert "RELEASED" in lines, lines

    def test_the_same_session_entry_changed_inside_the_window_holds(self, main: Path) -> None:
        ensure_session_dir(
            _scratch(main),
            "abcdefgh-1234-5678",
            now=datetime.now(UTC),
            checkout="the-worktree",
            branch="merged-work",
            name=_SESSION,
        )
        child = _scratch(main) / _SESSION / "child"
        child.mkdir()
        (child / "a.txt").write_bytes(b"in a session")
        _record(main, child, pid=_exited_pid())

        _kept(main, _sweep(main, ahead=30 * _MINUTE))


@pytest.fixture(autouse=True)
def _scratch_exists(main: Path) -> None:
    _scratch(main).mkdir(parents=True, exist_ok=True)
