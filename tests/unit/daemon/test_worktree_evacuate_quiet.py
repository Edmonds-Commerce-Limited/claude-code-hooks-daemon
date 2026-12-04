"""A merged worktree's young scratch no longer holds it once it is quiet (Plan 00646 Task 2.9, N824).

``branch-sweep --clean --apply`` evacuates a merged worktree's scratch into the
main checkout's store. An entry inside its TTL used to block the whole worktree,
so every merge held its branch for a day and the merged pool filled. Age alone
now protects nothing there: an entry that only the TTL holds is evacuated once
nothing under it has changed for ``branches.evacuation_quiet_minutes``. An
entry in use, and a KEPT, PROTECTED or STUCK one, still blocks.

Real repository, real linked worktree, real classification, store and GNU tar.
The classification clock runs ahead of the entry's creation so that "quiet" and
"just written" are both reachable without waiting.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.support.scratch_tree import commit_file, git
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import (
    _git_identity,
    _heads,
    _restore_ids,
    _worktree,
)
from tests.unit.daemon.test_branch_sweep_scratch_evacuation import main as _merged_main

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import CleanupReport, clean_sweep, render
from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore
from claude_code_hooks_daemon.core.scratch_archive_apply import Pressure, pressured_count
from claude_code_hooks_daemon.core.scratch_archive_expire import expire_due
from claude_code_hooks_daemon.core.scratch_session import MANIFEST_NAME, ensure_session_dir
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, SweepReport
from claude_code_hooks_daemon.core.scratch_verdict import KEEP_MARKER, RepositoryMarker, Verdict
from claude_code_hooks_daemon.core.scratch_walk import NodeKind
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams, sweep_evacuator

__all__ = ["_git_identity"]

main = _merged_main

_MINUTE = 60.0
_HOUR = 3600.0
_DAY = 86400.0
_NAME = "merged-work"
_SESSION = "s-20261121T000000Z-abcdefgh"
_ELSEWHERE: Mapping[int, Path] = {1: Path("/elsewhere")}


def _scratch(main: Path) -> Path:
    return _worktree(main) / "untracked" / "scratch"


def _entry(main: Path, name: str = "fresh", content: bytes = b"alpha") -> Path:
    """A young entry: created now, so the TTL (24h) is far off."""
    entry = _scratch(main) / name
    entry.mkdir(parents=True)
    (entry / "a.txt").write_bytes(content)
    return entry


def _quiet_minutes(main: Path, minutes: int) -> None:
    (main / ".claude" / "hooks-daemon.yaml").write_text(
        f"version: '2.0'\nbranches:\n  evacuation_quiet_minutes: {minutes}\n"
    )


def _sweep(
    main: Path,
    *,
    ahead: float,
    classify_cwds: Mapping[int, Path] = _ELSEWHERE,
    probe: Callable[[], Mapping[int, Path]] | None = None,
    dry_run: bool = False,
) -> CleanupReport:
    """Sweep with the classification clock ``ahead`` seconds past now.

    Two process seams, both set (N820): the evacuator's own probe for a process
    inside the worktree (``probe``) and the classification's (``classify_cwds``).
    """
    evacuator = sweep_evacuator(
        main,
        seams=EvacuateSeams(
            wall_clock=lambda: time.time() + ahead,
            process_cwds=lambda: dict(classify_cwds),
        ),
        process_cwds=probe or (lambda: dict(_ELSEWHERE)),
    )
    return clean_sweep(
        main,
        BranchesConfig(),
        dry_run=dry_run,
        untracked=main / "untracked",
        evacuate=evacuator,
    )


def _kept(main: Path, report: CleanupReport) -> str:
    """Assert the worktree survived with nothing archived; return the sweep's text."""
    text = "\n".join(render(report))
    assert _worktree(main).is_dir(), text
    assert _NAME in _heads(main), text
    assert not (main / "untracked" / "scratch-archive").exists(), text
    return text


def _expiries(main: Path) -> list[str | None]:
    with ArchiveStore.open(main / "untracked" / "scratch-archive") as store:
        return [record.expires_at for record in store.read_index().records]


def _cite(main: Path, path: str) -> None:
    """Commit a tracked file naming ``path`` in the worktree and merge it, so the entry is REFERENCED."""
    commit_file(_worktree(main), "notes.md", f"see {path} for the data\n", "reference")
    git(main, "merge", "-q", "--ff-only", _NAME)
    git(main, "push", "-q", "origin", "main")
    git(main, "fetch", "-q", "origin")


def _verdicts(main: Path) -> list[str]:
    with ArchiveStore.open(main / "untracked" / "scratch-archive") as store:
        return [record.verdict for record in store.read_index().records]


class TestYoungButQuiet:
    def test_a_young_entry_quiet_for_two_hours_is_evacuated_and_restores(self, main: Path) -> None:
        _entry(main)

        report = _sweep(main, ahead=2 * _HOUR)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert _NAME not in _heads(main), lines
        ids = _restore_ids(lines)
        assert len(ids) == 1, lines
        main_scratch = main / "untracked" / "scratch"
        main_scratch.mkdir(parents=True, exist_ok=True)
        args = build_parser().parse_args(["scratch-sweep", "restore", ids[0]])
        args.project_root = main
        assert cmd_scratch_sweep(args) == 0
        assert (main_scratch / "fresh" / "a.txt").read_bytes() == b"alpha"

    def test_it_is_archived_under_the_long_retention_never_the_short_one(self, main: Path) -> None:
        _entry(main)

        _sweep(main, ahead=2 * _HOUR)

        assert _verdicts(main) == ["UNCERTAIN"]

    def test_a_referenced_young_entry_is_evacuated_too(self, main: Path) -> None:
        _entry(main, "refd")
        _cite(main, "untracked/scratch/refd")

        report = _sweep(main, ahead=2 * _HOUR)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert len(_restore_ids(lines)) == 1, lines
        assert _verdicts(main) == ["REFERENCED"]
        assert _expiries(main) == [None]

    def test_a_dry_run_offers_it(self, main: Path) -> None:
        _entry(main)

        report = _sweep(main, ahead=2 * _HOUR, dry_run=True)

        assert "would archive the scratch" in "\n".join(render(report))
        assert _worktree(main).is_dir()

    def test_a_session_directory_child_follows_the_same_rule(self, main: Path) -> None:
        ensure_session_dir(
            _scratch(main),
            "abcdefgh-1234-5678",
            now=datetime.now(UTC),
            checkout="the-worktree",
            branch=_NAME,
            name=_SESSION,
        )
        child = _scratch(main) / _SESSION / "child"
        child.mkdir()
        (child / "a.txt").write_bytes(b"in a session")

        report = _sweep(main, ahead=2 * _HOUR)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert (main / "untracked" / "scratch" / _SESSION / MANIFEST_NAME).is_file()
        assert len(_restore_ids(lines)) == 1, lines

    def test_a_session_directory_child_inside_the_window_blocks(self, main: Path) -> None:
        ensure_session_dir(
            _scratch(main),
            "abcdefgh-1234-5678",
            now=datetime.now(UTC),
            checkout="the-worktree",
            branch=_NAME,
            name=_SESSION,
        )
        child = _scratch(main) / _SESSION / "child"
        child.mkdir()
        (child / "a.txt").write_bytes(b"in a session")

        report = _sweep(main, ahead=45 * _MINUTE)

        assert "quiet window" in _kept(main, report)


class TestReferencedEntriesNeverExpire:
    """A tracked file names the entry: its archive is kept for ever, old or young."""

    def test_a_due_referenced_entry_is_evacuated_into_a_never_expiring_archive(
        self, main: Path
    ) -> None:
        _entry(main, "refd")
        _cite(main, "untracked/scratch/refd")

        report = _sweep(main, ahead=3 * _DAY)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert len(_restore_ids(lines)) == 1, lines
        assert _verdicts(main) == ["REFERENCED"]
        assert _expiries(main) == [None]

    def test_expiry_never_deletes_it_and_it_restores_after_the_worktree_is_gone(
        self, main: Path
    ) -> None:
        _entry(main, "refd")
        _cite(main, "untracked/scratch/refd")
        lines = render(_sweep(main, ahead=3 * _DAY))
        assert not _worktree(main).exists(), lines
        far = datetime.now(UTC) + timedelta(days=3650)

        with ArchiveStore.open(main / "untracked" / "scratch-archive") as store, store.lock():
            outcomes = expire_due(
                store,
                clock=lambda: far,
                retention_hours={"DISPOSABLE": 1.0, "UNCERTAIN": 1.0},
                still_referenced=lambda _records: False,
            )

        assert [outcome.outcome for outcome in outcomes] != ["expired"]
        assert not any(outcome.outcome == "expired" for outcome in outcomes)
        ids = _restore_ids(lines)
        main_scratch = main / "untracked" / "scratch"
        main_scratch.mkdir(parents=True, exist_ok=True)
        args = build_parser().parse_args(["scratch-sweep", "restore", ids[0]])
        args.project_root = main
        assert cmd_scratch_sweep(args) == 0
        assert (main_scratch / "refd" / "a.txt").read_bytes() == b"alpha"

    def test_a_session_child_named_through_its_parent_root_is_kept_for_ever(
        self, main: Path
    ) -> None:
        ensure_session_dir(
            _scratch(main),
            "abcdefgh-1234-5678",
            now=datetime.now(UTC),
            checkout="the-worktree",
            branch=_NAME,
            name=_SESSION,
        )
        child = _scratch(main) / _SESSION / "child"
        child.mkdir()
        (child / "a.txt").write_bytes(b"in a session")
        _cite(main, f"untracked/scratch/{_SESSION}")

        report = _sweep(main, ahead=3 * _DAY)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert _verdicts(main) == ["REFERENCED"]
        assert _expiries(main) == [None]


class TestInsideTheQuietWindow:
    def test_an_entry_written_forty_five_minutes_ago_blocks_naming_the_window(
        self, main: Path
    ) -> None:
        _entry(main)

        report = _sweep(main, ahead=45 * _MINUTE)

        text = _kept(main, report)
        assert "quiet window" in text
        assert "branches.evacuation_quiet_minutes" in text
        assert "60-minute" in text

    def test_a_zero_window_evacuates_it_at_once(self, main: Path) -> None:
        _entry(main)
        _quiet_minutes(main, 0)

        report = _sweep(main, ahead=45 * _MINUTE)

        assert not _worktree(main).exists(), render(report)

    def test_a_longer_window_holds_what_the_default_would_release(self, main: Path) -> None:
        _entry(main)
        _quiet_minutes(main, 240)

        report = _sweep(main, ahead=2 * _HOUR)

        assert "240-minute" in _kept(main, report)

    def test_a_write_after_the_gate_is_refused_by_the_recheck(self, main: Path) -> None:
        entry = _entry(main)
        calls: list[int] = []

        def probe() -> Mapping[int, Path]:
            # First read: the sweep's own check. Second: the recheck after the gate.
            calls.append(1)
            if len(calls) == 2:
                written = time.time() + 2 * _HOUR - _MINUTE
                (entry / "late.txt").write_bytes(b"written after the gate")
                os.utime(entry / "late.txt", (written, written))
            return dict(_ELSEWHERE)

        report = _sweep(main, ahead=2 * _HOUR, probe=probe)

        text = "\n".join(render(report))
        assert len(calls) >= 2
        assert _worktree(main).is_dir(), text
        assert _NAME in _heads(main), text
        # The fresh classification before packing saw the write and refused the entry.
        assert "not-actionable" in text, text
        assert _restore_ids(render(report)) == []
        assert (entry / "a.txt").is_file()
        assert (entry / "late.txt").is_file()


class TestInUseStillBlocks:
    @pytest.mark.parametrize("ahead", [2 * _HOUR, 10 * _HOUR])
    def test_a_process_working_in_the_entry_blocks_whatever_its_age(
        self, main: Path, ahead: float
    ) -> None:
        entry = _entry(main)

        report = _sweep(main, ahead=ahead, classify_cwds={4242: entry.resolve()})

        assert "fresh: LIVE" in _kept(main, report)

    def test_a_process_started_after_the_gate_blocks_before_packing(self, main: Path) -> None:
        calls: list[int] = []

        def probe() -> Mapping[int, Path]:
            calls.append(1)
            if len(calls) == 2:
                return {4242: _worktree(main).resolve()}
            return dict(_ELSEWHERE)

        _entry(main)

        report = _sweep(main, ahead=2 * _HOUR, probe=probe)

        assert "pid" in _kept(main, report)

    def test_a_keep_marker_still_blocks_a_quiet_young_entry(self, main: Path) -> None:
        entry = _entry(main)
        (entry / KEEP_MARKER).write_text("a human pinned this\n")

        report = _sweep(main, ahead=2 * _HOUR)

        assert "fresh: KEPT (not yet due)" in _kept(main, report)


def _young_row(verdict: Verdict) -> EntryRow:
    return EntryRow(
        name="a",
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
        ttl_hold=verdict,
    )


class TestMainCheckoutScratchSweepIsNotChanged:
    """Only a worktree evacuation widens what a young entry may do."""

    def test_pressure_without_the_evacuation_flag_never_takes_a_referenced_young_entry(
        self,
    ) -> None:
        referenced = SweepReport("r", (_young_row(Verdict.REFERENCED),), True, (), ())
        plain = Pressure(idle_hours=0, ttl_hours=24)
        evacuating = Pressure(idle_hours=0, ttl_hours=24, evacuating=True)

        assert pressured_count(referenced, plain) == 0
        assert pressured_count(referenced, evacuating) == 1
        assert pressured_count(referenced, None) == 0

    def test_a_disposable_young_entry_is_not_taken_without_pressure(self) -> None:
        report = SweepReport("r", (_young_row(Verdict.DISPOSABLE),), True, (), ())

        assert pressured_count(report, None) == 0
