"""A merged worktree's scratch that is merely young, STUCK or session-held is evacuated (N846).

``branch-sweep --clean --apply`` refused every merged worktree whose scratch held
an entry the sweep reported as ``LIVE (not yet due)`` or ``STUCK (not yet due)``.
Archiving moves an entry into the main checkout's store, restorable and under
its remaining TTL, so for a MERGED branch those holds lose nothing:

- a session child held only because a FINISHED background command named its
  session directory (``LIVE (not yet due)``) is archived;
- a young entry holding a git repository, which the sweep never classified
  while the entry was young (``STUCK (not yet due)``), is classified and archived.

What could break something running still refuses: a live process with its
working directory inside the entry, or a running command naming the session.

Real repository, real linked worktree, real classification, store and GNU tar.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support.scratch_tree import git
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import (
    _git_identity,
    _heads,
    _restore_ids,
    _worktree,
)
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import main as _merged_main
from tests.unit.daemon.test_worktree_evacuate_quiet import (
    _SESSION,
    _kept,
    _scratch,
    _sweep,
)

from claude_code_hooks_daemon.core.branch_cleanup import render
from claude_code_hooks_daemon.core.scratch_archive_apply import Pressure, pressured_count
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, SweepReport
from claude_code_hooks_daemon.core.scratch_verdict import RepositoryMarker, Verdict
from claude_code_hooks_daemon.core.scratch_walk import NodeKind
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir

__all__ = ["_git_identity"]

main = _merged_main

_HOUR = 3600.0
_NAME = "merged-work"


def _exited_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _session_child(main: Path) -> Path:
    ensure_session_dir(
        _scratch(main),
        "abcdefgh-1234-5678",
        now=datetime.now(UTC),
        checkout="the-worktree",
        branch=_NAME,
        name=_SESSION,
    )
    child = _scratch(main) / _SESSION / "mv.txt"
    child.write_bytes(b"a capture")
    return child


def _record_naming_session(main: Path, pid: int) -> None:
    """A tracker record whose command names the session DIRECTORY, not the child."""
    session = (_scratch(main) / _SESSION).resolve()
    path = get_untracked_dir(main) / "background-processes.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"command": f"ls {session}", "recorded_at": time.time(), "pid": pid}
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")


def _young_repository(main: Path, name: str = "review-2.11") -> Path:
    entry = _scratch(main) / name
    entry.mkdir(parents=True)
    git(entry, "init", "-q")
    (entry / "notes.txt").write_bytes(b"a review clone")
    return entry


def _restore(main: Path, archive_id: str) -> None:
    (main / "untracked" / "scratch").mkdir(parents=True, exist_ok=True)
    args = build_parser().parse_args(["scratch-sweep", "restore", archive_id])
    args.project_root = main
    assert cmd_scratch_sweep(args) == 0


class TestSessionHeldByFinishedCommand:
    def test_the_child_is_evacuated_restorable_and_the_branch_deleted(self, main: Path) -> None:
        _session_child(main)
        _record_naming_session(main, _exited_pid())

        report = _sweep(main, ahead=2 * _HOUR)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert _NAME not in _heads(main), lines
        ids = _restore_ids(lines)
        assert len(ids) == 1, lines
        _restore(main, ids[0])
        restored = main / "untracked" / "scratch" / _SESSION / "mv.txt"
        assert restored.read_bytes() == b"a capture"

    def test_a_running_command_naming_the_session_still_refuses(self, main: Path) -> None:
        _session_child(main)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            _record_naming_session(main, child.pid)

            report = _sweep(main, ahead=2 * _HOUR)

            assert "session directory" in _kept(main, report)
        finally:
            child.kill()
            child.wait()


def _young(name: str, held: Verdict) -> EntryRow:
    return EntryRow(
        name=name,
        kind=NodeKind.DIRECTORY,
        verdict=Verdict.LIVE,
        reasons=(),
        proofs=(),
        repository=RepositoryMarker.NONE,
        git_markers=(),
        walk_complete=True,
        directories=1,
        files=1,
        bytes=1,
        age_hours=2.0,
        due=False,
        uncovered=(),
        uncovered_count=0,
        ttl_hold=held,
    )


class TestOnlyAnEvacuationReleasesStuckAndSessionHolds:
    @pytest.mark.parametrize("held", [Verdict.STUCK, Verdict.LIVE])
    def test_an_evacuation_counts_it_and_a_pressure_run_never_does(self, held: Verdict) -> None:
        report = SweepReport("r", (_young("a", held),), True, (), ())

        assert pressured_count(report, Pressure(idle_hours=0, ttl_hours=24)) == 0
        assert pressured_count(report, Pressure(idle_hours=0, ttl_hours=24, evacuating=True)) == 1

    def test_a_stuck_session_directory_is_never_a_candidate_itself(self) -> None:
        report = SweepReport("r", (_young(_SESSION, Verdict.STUCK),), True, (), ())

        assert pressured_count(report, Pressure(idle_hours=0, ttl_hours=24, evacuating=True)) == 0


class TestYoungRepositoryEntry:
    def test_it_is_evacuated_restorable_and_the_branch_deleted(self, main: Path) -> None:
        _young_repository(main)

        report = _sweep(main, ahead=2 * _HOUR)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert _NAME not in _heads(main), lines
        ids = _restore_ids(lines)
        assert len(ids) == 1, lines
        _restore(main, ids[0])
        restored = main / "untracked" / "scratch" / "review-2.11"
        assert (restored / "notes.txt").read_bytes() == b"a review clone"
        assert (restored / ".git").is_dir()

    def test_a_process_working_inside_it_still_refuses(self, main: Path) -> None:
        entry = _young_repository(main)

        report = _sweep(main, ahead=2 * _HOUR, classify_cwds={4242: entry.resolve()})

        assert "review-2.11: LIVE" in _kept(main, report)
