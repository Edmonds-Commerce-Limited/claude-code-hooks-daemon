"""A cut-short walk resumes, progress is reported, other users are skipped (issue #617)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, LivenessInputs
from claude_code_hooks_daemon.core.scratch_sweep import SweepReport, run_sweep
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
from tests.support.scratch_tree import ScratchTree, build_scratch_tree, quiet_project_git

_DAY = 86400.0
_JUMP = 1e9
#: The verdicts ``--apply`` packs: an old, quiet, untracked entry is one of them.
_ACTIONABLE = {"DISPOSABLE", "UNCERTAIN"}


class _SlowOn:
    """A budget clock that jumps past the deadline when the walk lists one of ``names``."""

    def __init__(self, *names: str) -> None:
        self.names = set(names)
        self.now = 0.0
        self.listed: list[str] = []

    def clock(self) -> float:
        return self.now

    def scandir(self, path: str) -> Any:
        name = Path(path).name
        self.listed.append(name)
        if name in self.names:
            self.now += _JUMP
        return os.scandir(path)


def _tree(tmp_path: Path, now: float, *names: str) -> ScratchTree:
    tree = build_scratch_tree(tmp_path)
    for name in names:
        tree.file(f"{name}/a.txt", b"alpha")
        tree.set_tree_mtime(name, now - 3 * _DAY)
    return tree


def _sweep(
    tree: ScratchTree,
    now: float,
    slow: _SlowOn,
    *,
    resume_from: str | None = None,
    progress: Any = None,
    skipped: int = 0,
) -> SweepReport:
    config = ScratchConfig()
    return run_sweep(
        resolve_sweep_root(
            tree.root,
            project_root=tree.base / "project",
            config=config,
            reference_roots=("untracked/repos",),
        ),
        config=config,
        now=now,
        budget=WalkBudget(seconds=60, max_inodes=10_000, clock=slow.clock),
        inputs=LivenessInputs(
            cwds={1: Path("/elsewhere")},
            background=BackgroundRecords(()),
            min_age_minutes=30,
            now=now,
            skipped_other_users=skipped,
        ),
        project_root=tree.base / "project",
        project_git=quiet_project_git(tree.base / "project"),
        scandir=slow.scandir,
        resume_from=resume_from,
        progress=progress,
    )


def _walked(report: SweepReport) -> set[str]:
    return {row.name for row in report.rows if row.walk_complete}


class TestTheWalkResumes:
    def test_a_cut_short_walk_names_the_first_entry_it_never_started(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c", "d")
        report = _sweep(tree, now, _SlowOn("b"))
        assert _walked(report) == {"a"}
        assert report.resume_from == "c"

    def test_the_next_run_starts_there_and_wraps_round(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c", "d")
        slow = _SlowOn("a")
        report = _sweep(tree, now, slow, resume_from="c")
        assert _walked(report) == {"c", "d"}
        assert report.resume_from == "b"
        # The rows stay in name order whatever order they were walked in.
        assert [row.name for row in report.rows] == ["a", "b", "c", "d"]

    def test_a_huge_entry_cannot_stall_the_cursor(self, tmp_path: Path) -> None:
        # The entry that ran the budget out is retried only once the walk wraps round.
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c")
        report = _sweep(tree, now, _SlowOn("a"), resume_from="a")
        assert report.resume_from == "b"

    def test_cut_short_on_the_last_entry_wraps_to_the_first(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b")
        report = _sweep(tree, now, _SlowOn("a"), resume_from="b")
        assert _walked(report) == {"b"}
        assert report.resume_from is None

    def test_a_finished_walk_has_no_cursor(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b")
        report = _sweep(tree, now, _SlowOn(), resume_from="b")
        assert _walked(report) == {"a", "b"}
        assert report.resume_from is None

    def test_entries_walked_in_a_cut_short_run_are_still_judged_idle(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c")
        report = _sweep(tree, now, _SlowOn("c"), resume_from="b")
        verdicts = {row.name: row.verdict.value for row in report.rows}
        assert verdicts["b"] in _ACTIONABLE
        assert report.blocking == ()


class TestProgressIsReported:
    def test_every_entry_is_counted_against_the_total(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a", "b", "c")
        calls: list[tuple[str, int, int]] = []
        _sweep(tree, now, _SlowOn(), progress=lambda *call: calls.append(call))
        root = str(tree.root)
        assert calls == [(root, 0, 3), (root, 1, 3), (root, 2, 3), (root, 3, 3)]


class TestSkippedProcessesAreSaid:
    def test_the_skipped_count_is_a_note_not_a_block(self, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        tree = _tree(tmp_path, now, "a")
        report = _sweep(tree, now, _SlowOn(), skipped=948)
        assert report.complete
        assert any("948 process(es) of other users" in note for note in report.notes)
        assert report.rows[0].verdict.value in _ACTIONABLE
