"""A finished background command no longer pins a merged worktree's quiet scratch (N838).

``read_background_records`` holds a record whose pid has exited for a day, because
an exited wrapper's child may still run. For the evacuation of a MERGED worktree
that hold is released once the entry has been quiet for
``branches.evacuation_quiet_minutes``: a running child is also seen by the
``/proc`` scans. Every other hold stays: no recorded pid, a pid that is running,
an entry changed inside the window.

Real repository, real linked worktree, real classification, store and GNU tar.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import (
    _git_identity,
    _heads,
    _worktree,
)
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import main as _merged_main
from tests.unit.daemon.test_worktree_evacuate_quiet import _entry, _kept, _scratch, _sweep

from claude_code_hooks_daemon.core.branch_cleanup import render
from claude_code_hooks_daemon.daemon.cli import _daemon_untracked_dir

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
    path = _daemon_untracked_dir(main) / "background-processes.jsonl"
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
        assert "process exited" in lines, lines

    def test_a_record_with_no_pid_still_holds(self, main: Path) -> None:
        entry = _entry(main)
        _record(main, entry)

        report = _sweep(main, ahead=2 * _HOUR)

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


@pytest.fixture(autouse=True)
def _scratch_exists(main: Path) -> None:
    _scratch(main).mkdir(parents=True, exist_ok=True)
