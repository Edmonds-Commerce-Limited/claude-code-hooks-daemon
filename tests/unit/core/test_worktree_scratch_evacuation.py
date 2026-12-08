"""The all-or-nothing gate for evacuating a worktree's scratch (Plan 00627 Task 6.2 Unit 2).

A session directory is a container: its children are judged like root-level
entries, and a session-named name that is not a plain directory, or a session
directory holding a keep marker, refuses the whole worktree. Every entry must
be due and actionable, or not due and held by its TTL alone; anything else is
a blocker named by entry, and the gate decides before anything is packed.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_scratch_evacuation as gate_mod
from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, SweepReport
from claude_code_hooks_daemon.core.scratch_verdict import KEEP_MARKER, RepositoryMarker, Verdict
from claude_code_hooks_daemon.core.scratch_walk import NodeKind
from claude_code_hooks_daemon.core.worktree_scratch_evacuation import (
    SESSION_BLOCKER,
    EvacuationGate,
    evacuation_gate,
)

TTL = 24.0
MAX = 1000


def row(
    name: str,
    verdict: Verdict = Verdict.DISPOSABLE,
    *,
    due: bool = True,
    ttl_hold: Verdict | None = None,
    walk_complete: bool = True,
    idle_seconds: float | None = None,
) -> EntryRow:
    return EntryRow(
        name=name,
        kind=NodeKind.DIRECTORY,
        verdict=verdict,
        reasons=(),
        proofs=(),
        repository=RepositoryMarker.NONE,
        git_markers=(),
        walk_complete=walk_complete,
        directories=1,
        files=1,
        bytes=1,
        age_hours=1.0,
        due=due,
        uncovered=(),
        uncovered_count=0,
        ttl_hold=ttl_hold,
        idle_seconds=idle_seconds,
    )


def not_due(
    name: str, held: Verdict = Verdict.DISPOSABLE, *, idle_seconds: float | None = None
) -> EntryRow:
    return row(name, Verdict.LIVE, due=False, ttl_hold=held, idle_seconds=idle_seconds)


def _session_held(young: EntryRow) -> EntryRow:
    """``young``, marked LIVE only by a session whose every hold is LIVE when its hold is LIVE."""
    return dataclasses.replace(young, held_by_container=young.ttl_hold is Verdict.LIVE)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "scratch"
    path.mkdir()
    return path


def make(root: Path, *names: str) -> None:
    for name in names:
        (root / name).mkdir()
        (root / name / "f.txt").write_text(name)


def report(root: Path, *rows: EntryRow, complete: bool = True) -> SweepReport:
    reasons = () if complete else ("budget spent",)
    return SweepReport(str(root), rows, complete, reasons, ())


def gate(rep: SweepReport) -> EvacuationGate:
    return evacuation_gate(rep, ttl_hours=TTL, max_inodes=MAX)


class TestEvacuable:
    def test_due_and_not_due_actionable_rows_pass_and_bind_consent(self, root: Path) -> None:
        make(root, "a", "b", "c")
        result = gate(
            report(root, row("a"), row("b", Verdict.UNCERTAIN), not_due("c", Verdict.UNCERTAIN))
        )
        assert result.blockers == ()
        assert result.consent is not None
        assert result.consent.idle_hours == 0
        assert result.consent.ttl_hours == TTL
        assert result.consent.consented == frozenset({str(root / "c")})
        assert result.entries == 3
        assert result.not_due == 1
        assert dict(result.by_verdict) == {"DISPOSABLE": 1, "UNCERTAIN": 2}

    def test_a_plain_file_entry_passes(self, root: Path) -> None:
        (root / "notes.md").write_text("notes")
        file_row = dataclasses.replace(row("notes.md"), kind=NodeKind.FILE)
        assert gate(report(root, file_row)).blockers == ()

    def test_an_empty_root_passes_with_nothing_to_pack(self, root: Path) -> None:
        result = gate(report(root))
        assert result.blockers == ()
        assert result.entries == 0


class TestBlockers:
    def test_an_incomplete_report_blocks(self, root: Path) -> None:
        make(root, "a")
        result = gate(report(root, row("a"), complete=False))
        assert result.blockers
        assert "budget spent" in result.blockers[0]
        assert result.consent is None

    def test_a_session_sub_report_is_judged_by_its_children(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / "child").mkdir()
        sub = SweepReport(str(root / name), (row("child"),), True, (), (), identity=(0, 0))
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        result = gate(rep)
        assert result.blockers == ()
        assert result.entries == 1
        assert result.sessions == (name,)

    def test_a_blocked_child_of_a_session_blocks(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / "child").mkdir()
        sub = SweepReport(
            str(root / name), (row("child", Verdict.KEPT),), True, (), (), identity=(0, 0)
        )
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        result = gate(rep)
        assert result.blockers == ("child: KEPT",)
        assert result.sessions == ()

    def test_an_unlisted_name_in_a_session_blocks(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / "stray").mkdir()
        sub = SweepReport(str(root / name), (), True, (), (), identity=(0, 0))
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        assert "stray: not listed by the classification" in gate(rep).blockers[0]

    def test_a_session_keep_marker_blocks(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / KEEP_MARKER).write_text("")
        sub = SweepReport(str(root / name), (), True, (), (), identity=(0, 0))
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        assert gate(rep).blockers == (gate_mod.KEPT_SESSION_BLOCKER.format(name=name),)

    def test_a_session_named_row_blocks(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        make(root, name)
        result = gate(report(root, row(name, Verdict.STUCK)))
        assert result.blockers == (SESSION_BLOCKER.format(name=name),)

    @pytest.mark.parametrize(
        "verdict",
        [Verdict.PROTECTED, Verdict.KEPT, Verdict.LIVE],
    )
    def test_a_due_row_with_a_holding_verdict_blocks(self, root: Path, verdict: Verdict) -> None:
        make(root, "a", "b")
        result = gate(report(root, row("a"), row("b", verdict)))
        assert result.blockers == (f"b: {verdict.value}",)
        assert result.consent is None

    def test_a_due_stuck_row_passes(self, root: Path) -> None:
        """N846: the sweep not deciding loses nothing restorable for a merged branch."""
        make(root, "a", "b")
        assert gate(report(root, row("a"), row("b", Verdict.STUCK))).blockers == ()

    def test_a_due_row_live_only_by_its_session_hold_passes(self, root: Path) -> None:
        """N846: the caller re-reads a session's hold on live signals before the gate."""
        make(root, "a")
        held = dataclasses.replace(row("a", Verdict.LIVE), held_by_container=True)
        assert gate(report(root, held)).blockers == ()

    def test_a_live_row_with_no_ttl_hold_blocks_even_not_due(self, root: Path) -> None:
        """Minimum age, a working directory, a background record: LIVE with no ttl_hold."""
        make(root, "a")
        result = gate(report(root, row("a", Verdict.LIVE, due=False)))
        assert result.blockers == ("a: LIVE",)

    @pytest.mark.parametrize("due", [True, False])
    def test_a_holding_row_names_its_first_reason(self, root: Path, due: bool) -> None:
        make(root, "a")
        held = dataclasses.replace(
            row("a", Verdict.LIVE, due=due),
            reasons=("a tracked background command names the entry", "second"),
        )
        result = gate(report(root, held))
        assert result.blockers == ("a: LIVE (a tracked background command names the entry)",)

    def test_a_not_due_row_held_as_kept_blocks(self, root: Path) -> None:
        make(root, "a")
        result = gate(report(root, not_due("a", Verdict.KEPT)))
        assert result.blockers == ("a: KEPT (not yet due)",)

    def test_an_incomplete_walk_blocks(self, root: Path) -> None:
        make(root, "a")
        result = gate(report(root, row("a", walk_complete=False)))
        assert result.blockers == ("a: walk incomplete",)

    def test_a_not_due_entry_with_no_birth_stamp_blocks(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        make(root, "a")
        monkeypatch.setattr(gate_mod, "birth_stamp", lambda fd, name: None)
        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.scratch_archive_apply.birth_stamp",
            lambda fd, name: None,
        )
        result = gate(report(root, not_due("a")))
        assert result.blockers == ("a: no birth stamp",)
        assert result.consent is None

    def test_a_due_entry_with_no_birth_stamp_blocks(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        make(root, "a")
        monkeypatch.setattr(gate_mod, "birth_stamp", lambda fd, name: None)
        assert gate(report(root, row("a"))).blockers == ("a: no birth stamp",)

    def test_a_due_entry_that_is_gone_blocks(self, root: Path) -> None:
        """statx fails: unknown, so a blocker."""
        assert gate(report(root, row("gone"))).blockers == ("gone: no birth stamp",)

    def test_a_foreign_owned_inode_blocks(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        make(root, "a")

        def refuse(listing: object, name: str) -> None:
            raise PackRefused("an inode another user owns")

        monkeypatch.setattr(gate_mod, "refuse_unrestorable", refuse)
        assert gate(report(root, row("a"))).blockers == ("a: an inode another user owns",)

    def test_an_entry_holding_a_user_xattr_blocks_before_anything_is_packed(
        self, root: Path
    ) -> None:
        """A pack would refuse it, so the gate must, or the worktree is half evacuated."""
        make(root, "a", "b")
        try:
            os.setxattr(root / "b" / "f.txt", "user.note", b"x")
        except OSError as exc:
            pytest.skip(f"this filesystem keeps no user xattrs: {exc}")
        result = gate(report(root, row("a"), row("b")))
        assert len(result.blockers) == 1
        assert result.blockers[0].startswith("b: ") and "user.note" in result.blockers[0]

    def test_an_entry_that_cannot_be_walked_blocks(self, root: Path) -> None:
        make(root, "a")
        result = evacuation_gate(report(root, row("a")), ttl_hours=TTL, max_inodes=1)
        assert result.blockers == ("a: cannot be walked",)

    def test_a_root_that_cannot_be_opened_blocks(self, tmp_path: Path) -> None:
        missing = tmp_path / "nope"
        result = gate(report(missing, row("a")))
        assert result.blockers == (f"{missing}: could not be opened",)

    def test_a_name_on_disk_no_row_lists_blocks(self, root: Path) -> None:
        """A skipped name, a leftover claim or a marker: unjudged, so never packed around."""
        make(root, "a", ".sweeping-b")
        (root / ".scratch-keep").write_text("")
        result = gate(report(root, row("a")))
        assert result.blockers == (
            ".scratch-keep: not listed by the classification",
            ".sweeping-b: not listed by the classification",
        )

    def test_a_name_on_disk_blocks_an_otherwise_empty_report(self, root: Path) -> None:
        make(root, "a")
        assert gate(report(root)).blockers == ("a: not listed by the classification",)

    def test_a_session_directory_row_and_sub_report_pass_together(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        sub = SweepReport(str(root / name), (), True, (), (), identity=(0, 0))
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        assert gate(rep).blockers == ()

    def test_the_session_blocker_names_the_next_step(self) -> None:
        text = SESSION_BLOCKER.format(name="s-x")
        assert "tracked file" in text and "by hand" not in text

    def test_one_blocker_withholds_consent_for_all(self, root: Path) -> None:
        make(root, "a", "b")
        result = gate(report(root, not_due("a"), row("b", Verdict.PROTECTED)))
        assert result.consent is None


_HOUR_SECONDS = 3600.0


def quiet_gate(rep: SweepReport, minutes: int = 60) -> EvacuationGate:
    return evacuation_gate(rep, ttl_hours=TTL, max_inodes=MAX, quiet_minutes=minutes)


class TestQuietWindow:
    """Plan 00646 Task 2.9 (N824): age alone no longer holds a merged branch's entry."""

    def test_a_young_entry_quiet_past_the_window_passes_and_is_consented(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", idle_seconds=2 * _HOUR_SECONDS)))
        assert result.blockers == ()
        assert result.consent is not None
        assert result.consent.evacuating is True
        assert result.consent.idle_hours == 1.0
        assert result.consent.consented == frozenset({str(root / "a")})

    def test_a_young_entry_written_inside_the_window_blocks_naming_it(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", idle_seconds=10 * 60.0)), minutes=60)
        assert len(result.blockers) == 1
        assert result.blockers[0].startswith("a: ")
        assert "10 minute" in result.blockers[0]
        assert "60-minute quiet window" in result.blockers[0]
        assert "branches.evacuation_quiet_minutes" in result.blockers[0]
        assert result.consent is None

    def test_the_window_edge_is_quiet(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", idle_seconds=_HOUR_SECONDS)))
        assert result.blockers == ()

    def test_a_zero_window_passes_an_entry_written_just_now(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", idle_seconds=0.0)), minutes=0)
        assert result.blockers == ()

    def test_a_referenced_young_entry_passes_once_quiet(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(
            report(root, not_due("a", Verdict.REFERENCED, idle_seconds=2 * _HOUR_SECONDS))
        )
        assert result.blockers == ()
        assert dict(result.by_verdict) == {"REFERENCED": 1}

    def test_a_referenced_young_entry_inside_the_window_blocks(self, root: Path) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", Verdict.REFERENCED, idle_seconds=60.0)))
        assert "quiet window" in result.blockers[0]

    @pytest.mark.parametrize("verdict", [Verdict.KEPT, Verdict.PROTECTED])
    def test_kept_and_protected_young_entries_still_block_when_quiet(
        self, root: Path, verdict: Verdict
    ) -> None:
        make(root, "a")
        result = quiet_gate(report(root, not_due("a", verdict, idle_seconds=9 * _HOUR_SECONDS)))
        assert result.blockers == (f"a: {verdict.value} (not yet due)",)

    @pytest.mark.parametrize("verdict", [Verdict.STUCK, Verdict.LIVE])
    def test_stuck_and_session_held_young_entries_pass_when_quiet(
        self, root: Path, verdict: Verdict
    ) -> None:
        """N846: STUCK, or LIVE underneath (its session's hold), loses nothing once archived."""
        make(root, "a")
        young = _session_held(not_due("a", verdict, idle_seconds=9 * _HOUR_SECONDS))
        result = quiet_gate(report(root, young))
        assert result.blockers == ()

    @pytest.mark.parametrize("verdict", [Verdict.STUCK, Verdict.LIVE])
    def test_stuck_and_session_held_young_entries_still_wait_for_the_window(
        self, root: Path, verdict: Verdict
    ) -> None:
        make(root, "a")
        result = quiet_gate(report(root, _session_held(not_due("a", verdict, idle_seconds=60.0))))
        assert "quiet window" in result.blockers[0]

    def test_a_young_live_hold_not_carried_by_a_wholly_live_session_blocks(
        self, root: Path
    ) -> None:
        """A LIVE ``ttl_hold`` that may hide a PROTECTED or REFERENCED session hold (N846)."""
        make(root, "a")
        result = quiet_gate(
            report(root, not_due("a", Verdict.LIVE, idle_seconds=9 * _HOUR_SECONDS))
        )
        assert result.blockers == ("a: LIVE (not yet due)",)

    def test_an_entry_in_use_blocks_whatever_its_quiet(self, root: Path) -> None:
        """LIVE with no ttl_hold is LIVE because something uses it, never because it is young."""
        make(root, "a")
        in_use = row("a", Verdict.LIVE, due=False, idle_seconds=99 * _HOUR_SECONDS)
        result = quiet_gate(report(root, in_use), minutes=0)
        assert result.blockers == ("a: LIVE",)

    def test_a_due_referenced_entry_passes_on_the_terms_of_a_young_one(self, root: Path) -> None:
        """Age must not flip the outcome: an old cited entry goes where a young one does."""
        make(root, "a")
        result = quiet_gate(report(root, row("a", Verdict.REFERENCED)))
        assert result.blockers == ()
        assert dict(result.by_verdict) == {"REFERENCED": 1}

    def test_a_due_referenced_session_child_passes_too(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / "child").mkdir()
        info = (root / name).stat()
        sub = SweepReport(
            str(root / name),
            (row("child", Verdict.REFERENCED),),
            True,
            (),
            (),
            identity=(info.st_dev, info.st_ino),
        )
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(sub,))
        assert quiet_gate(rep).blockers == ()

    def test_a_session_child_follows_the_same_rule(self, root: Path) -> None:
        name = "s-20261121T000000Z-abcdefgh"
        (root / name).mkdir()
        (root / name / "child").mkdir()
        info = (root / name).stat()
        loud = SweepReport(
            str(root / name),
            (not_due("child", idle_seconds=60.0),),
            True,
            (),
            (),
            identity=(info.st_dev, info.st_ino),
        )
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(loud,))
        assert "quiet window" in quiet_gate(rep).blockers[0]
        quiet = dataclasses.replace(loud, rows=(not_due("child", idle_seconds=2 * _HOUR_SECONDS),))
        rep = dataclasses.replace(report(root, row(name, Verdict.STUCK)), sessions=(quiet,))
        assert quiet_gate(rep).blockers == ()

    def test_the_default_window_is_zero_so_a_caller_that_names_none_waits_for_nothing(
        self, root: Path
    ) -> None:
        make(root, "a")
        result = gate(report(root, not_due("a", idle_seconds=0.0)))
        assert result.blockers == ()
        assert result.consent is not None
        assert result.consent.evacuating is True
