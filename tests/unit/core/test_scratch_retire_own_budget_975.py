"""Retire judges the caller's own session even when other sessions spend the walk budget (GitHub #975).

The retire classification is a whole-root sweep walk. Every top-level session shares one
time and inode budget, judged in name order before any session is walked as a container,
so large sibling sessions could spend it first and every named entry came back refused as
not walked. The caller's session is now walked first and on a budget of its own.
"""

from __future__ import annotations

import dataclasses
import os
import time
from pathlib import Path
from typing import Any, cast

import pytest

from claude_code_hooks_daemon.core.scratch_apply import ScratchSources, project_config
from claude_code_hooks_daemon.core.scratch_retire import (
    RetireResult,
    judge_scratch_root,
    retire_entries,
)
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, SweepReport, run_sweep
from tests.support.scratch_tree import GitProject, build_git_project

_SESSION = "s-20200101T000000Z-aaaaaaaa"
#: Sorts before the caller's session, so a name-order walk reaches it first.
_SIBLING = "s-20190101T000000Z-cccccccc"
_INODE_CAP = 40


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _sibling_spends_the_budget(gp: GitProject) -> None:
    for index in range(_INODE_CAP * 3):
        gp.tree.file(f"{_SIBLING}/bulk/f{index:03}.log", b"noise\n")


def _retire(gp: GitProject, *entries: str, dry_run: bool = False) -> RetireResult:
    return retire_entries(
        gp.project,
        gp.tree.root / _SESSION,
        list(entries),
        dry_run=dry_run,
        max_inodes=_INODE_CAP,
        process_cwds=lambda: {1: Path("/elsewhere")},
    )


def _text(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


class TestTheCallersSessionHasItsOwnBudget:
    def test_a_disposable_entry_is_retired_although_a_sibling_spends_the_shared_budget(
        self, gp: GitProject
    ) -> None:
        _sibling_spends_the_budget(gp)
        path = gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log")

        assert not result.refused, _text(result, "done.log")
        assert not path.exists()

    def test_a_dry_run_says_it_would_retire_it(self, gp: GitProject) -> None:
        _sibling_spends_the_budget(gp)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log", dry_run=True)

        assert "would retire" in _text(result, "done.log")

    def test_the_siblings_content_is_untouched(self, gp: GitProject) -> None:
        _sibling_spends_the_budget(gp)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        _retire(gp, "done.log")

        assert (gp.tree.root / _SIBLING / "bulk" / "f000.log").exists()

    def test_without_a_priority_the_shared_budget_still_decides(self, gp: GitProject) -> None:
        """The apply sweep sets no priority: a session left unwalked stays unwalked there."""
        _sibling_spends_the_budget(gp)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        sources = _sources(gp)

        report = judge_scratch_root(sources)[0]
        prioritised = judge_scratch_root(dataclasses.replace(sources, priority_session=_SESSION))[0]

        assert report is not None and prioritised is not None
        assert not _own_row(report).walk_complete
        assert _own_row(prioritised).walk_complete

    def test_an_entry_too_large_for_its_own_budget_is_refused_for_its_own_reason(
        self, gp: GitProject
    ) -> None:
        for index in range(_INODE_CAP * 3):
            gp.tree.file(f"{_SESSION}/big/f{index:03}.log", b"noise\n")

        result = _retire(gp, "big")

        assert result.refused
        assert (gp.tree.root / _SESSION / "big").exists()


def _inodes(top: Path) -> int:
    return sum(len(dirs) + len(files) for _, dirs, files in os.walk(top)) + 1


class TestAnUnwalkedSessionStillProtectsWhatASiblingMayPointInto:
    """Review of #975: the session's own row can be cut short while its children are walked.

    The session's row is walked on its own budget and its children, as a container, on a
    second fresh one. The row walk also counts the session directory itself, so with the cap
    set to the children's count the row stops one short while every child is walked: the
    session's own post-pass sees nothing unwalked, so only the root above can hold them. A
    sibling session the shared budget leaves unwalked holds a ``.git`` file nobody read, and
    the session's row, not walked to the end, may hold git data that pointer leads into.
    """

    def _cut_short(self, gp: GitProject) -> tuple[Path, int]:
        """The caller's ``done.log`` and a cap one short of its session row's walk.

        ``store`` holds a git name, so a pointer may lead into it; ``done.log`` holds none.
        """
        done = gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/store/HEAD", b"ref: refs/heads/main\n")
        cap = _inodes(gp.tree.root / _SESSION) - 1
        gp.tree.git_marker(f"{_SIBLING}/wt", gitdir=str(gp.tree.root / _SESSION / "store"))
        for index in range(cap * 3):
            gp.tree.file(f"{_SIBLING}/bulk/f{index:04}.log", b"noise\n")
        return done, cap

    def _retire_both(self, gp: GitProject, cap: int) -> RetireResult:
        return retire_entries(
            gp.project,
            gp.tree.root / _SESSION,
            ["store", "done.log"],
            dry_run=True,
            max_inodes=cap,
            process_cwds=lambda: {1: Path("/elsewhere")},
        )

    def test_a_git_holding_child_is_held_for_the_unread_pointer(self, gp: GitProject) -> None:
        _, cap = self._cut_short(gp)

        result = self._retire_both(gp, cap)

        assert "not walked to the end" in _text(result, "store")

    def test_a_child_holding_no_git_data_is_still_retired(self, gp: GitProject) -> None:
        """A pointer can lead only into git data (issue #608), so the deferral holds no more."""
        _, cap = self._cut_short(gp)

        result = self._retire_both(gp, cap)

        assert "would retire" in _text(result, "done.log")

    def test_with_room_for_the_row_the_deferral_is_not_the_reason(self, gp: GitProject) -> None:
        """Control: one more inode and the session row is walked and found to hold git data,
        so the deferral holds it from the root above, the path that already existed."""
        _, cap = self._cut_short(gp)

        result = self._retire_both(gp, cap + 1)

        assert "not walked to the end" in _text(result, "store")
        assert "would retire" not in _text(result, "done.log"), "the existing blanket hold"


class TestThePriorityArguments:
    @pytest.mark.parametrize("which", ["session", "budget"])
    def test_one_without_the_other_is_refused(self, which: str) -> None:
        unused: Any = cast("Any", None)
        with pytest.raises(ValueError, match="together"):
            run_sweep(
                unused,
                config=unused,
                now=0.0,
                budget=unused,
                inputs=unused,
                project_root=Path(),
                project_git=None,
                priority_session=_SESSION if which == "session" else None,
                priority_budget=(lambda: unused) if which == "budget" else None,
            )


def _sources(gp: GitProject) -> ScratchSources:
    return ScratchSources(
        repo=gp.project,
        config=project_config(gp.project),
        budget_seconds=60.0,
        max_inodes=_INODE_CAP,
        scandir=os.scandir,
        wall_clock=time.time,
        budget_clock=time.monotonic,
        process_cwds=lambda: {1: Path("/elsewhere")},
        git_runner=None,
        classify_young_repos=True,
        retiring=True,
    )


def _own_row(report: SweepReport) -> EntryRow:
    """The caller's entry as its session reports it, or the session's own row if never split."""
    sub = next((s for s in report.sessions if Path(s.root).name == _SESSION), None)
    if sub is None:
        return next(row for row in report.rows if row.name == _SESSION)
    return next(row for row in sub.rows if row.name == "done.log")
