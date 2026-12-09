"""Every linked worktree judged once, for the session and stop lines (Plan 00646 Task 3.1)."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import worktree_judging
from claude_code_hooks_daemon.core.worktree_judging import (
    WorktreeReading,
    collect_verdicts,
    worktree_summary_lines,
)
from claude_code_hooks_daemon.core.worktree_side import ClassifiedWorktree, WorktreeSide
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason, VerdictKind, WorktreeVerdict
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, WorktreeRecord, run_git

_CONFIG = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _elsewhere() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def main(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    (root / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(root, "add", "base.txt", ".gitignore")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _add_worktree(main: Path, name: str, *, age_minutes: float = 60) -> Path:
    path = main / ".claude" / "worktrees" / name
    _git(main, "worktree", "add", "-q", "-b", name, str(path))
    past = time.time() - age_minutes * 60
    os.utime(path / ".git", (past, past))
    return path


def _collect(main: Path, *, budget: float = 60.0) -> WorktreeReading:
    return collect_verdicts(main, _CONFIG, budget_seconds=budget, process_cwds_fn=_elsewhere)


def _the_verdict(reading: WorktreeReading) -> WorktreeVerdict:
    assert len(reading.verdicts) == 1
    return reading.verdicts[0]


class TestEachVerdictIsRead:
    def test_a_clean_old_worktree_is_removable(self, main: Path) -> None:
        _add_worktree(main, "agent-old")
        verdict = _the_verdict(_collect(main))
        assert verdict.kind is VerdictKind.REMOVE
        assert verdict.scratch_first is False

    def test_a_worktree_with_uncommitted_work_is_kept_dirty(self, main: Path) -> None:
        path = _add_worktree(main, "agent-dirty")
        (path / "wip.txt").write_text("wip\n", encoding="utf-8")
        assert _the_verdict(_collect(main)).keep is KeepReason.DIRTY

    def test_a_worktree_with_commits_on_no_remote_is_kept_unpushed(self, main: Path) -> None:
        path = _add_worktree(main, "agent-ahead")
        # A real change: an empty commit loses nothing, so delete-branch's proof clears it.
        (path / "work.txt").write_text("work\n", encoding="utf-8")
        _git(path, "add", "work.txt")
        _git(path, "commit", "-q", "-m", "work")
        assert _the_verdict(_collect(main)).keep is KeepReason.UNPUSHED

    def test_a_just_made_worktree_is_kept_young(self, main: Path) -> None:
        _add_worktree(main, "agent-new", age_minutes=0)
        assert _the_verdict(_collect(main)).keep is KeepReason.YOUNG

    def test_a_worktree_a_process_sits_in_is_kept_live(self, main: Path) -> None:
        path = _add_worktree(main, "agent-live")
        reading = collect_verdicts(
            main,
            _CONFIG,
            budget_seconds=60.0,
            process_cwds_fn=lambda: {7: path, 1: Path("/elsewhere")},
        )
        assert _the_verdict(reading).keep is KeepReason.LIVE_PROCESS

    def test_scratch_alone_is_removable_after_an_archive(self, main: Path) -> None:
        path = _add_worktree(main, "agent-scratch")
        # Started and merged: one commit of its own, fast-forwarded into the base.
        _git(path, "commit", "-q", "--allow-empty", "-m", "work")
        _git(main, "merge", "-q", "--ff-only", "agent-scratch")
        scratch = path / "untracked" / "scratch"
        scratch.mkdir(parents=True)
        (scratch / "note.txt").write_text("n\n", encoding="utf-8")
        verdict = _the_verdict(_collect(main))
        assert verdict.kind is VerdictKind.REMOVE
        assert verdict.scratch_first is True

    def test_scratch_in_an_unstarted_branch_is_kept_young(self, main: Path) -> None:
        path = _add_worktree(main, "agent-unstarted")
        scratch = path / "untracked" / "scratch"
        scratch.mkdir(parents=True)
        (scratch / "note.txt").write_text("n\n", encoding="utf-8")
        assert _the_verdict(_collect(main)).keep is KeepReason.YOUNG

    def test_an_unreadable_process_table_is_for_a_human(self, main: Path) -> None:
        _add_worktree(main, "agent-blind")
        reading = collect_verdicts(main, _CONFIG, budget_seconds=60.0, process_cwds_fn=dict)
        assert _the_verdict(reading).kind is VerdictKind.HUMAN


def _classified(main: Path, side: WorktreeSide, foreign: Path) -> tuple[ClassifiedWorktree, ...]:
    main_record = WorktreeRecord(path=main, branch="main", locked=False, prunable=False)
    record = WorktreeRecord(path=foreign, branch="agent-x", locked=False, prunable=True)
    return (ClassifiedWorktree(main_record, WorktreeSide.LIVE), ClassifiedWorktree(record, side))


class TestForeignSide:
    @pytest.mark.parametrize("side", [WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE])
    def test_a_record_only_the_other_side_can_judge_is_never_removable(
        self, main: Path, side: WorktreeSide
    ) -> None:
        reading = collect_verdicts(
            main,
            _CONFIG,
            budget_seconds=60.0,
            process_cwds_fn=_elsewhere,
            classify_fn=lambda _repo: _classified(main, side, Path("/home/other/agent-x")),
        )
        verdict = _the_verdict(reading)
        assert verdict.kind is VerdictKind.HUMAN
        assert verdict.foreign_side is True


class TestEachRecordIsCountedOnce:
    @pytest.mark.parametrize(
        "side",
        [WorktreeSide.TRULY_GONE, WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE],
    )
    def test_a_record_this_side_must_not_act_on_has_one_verdict_not_two(
        self, main: Path, side: WorktreeSide
    ) -> None:
        path = _add_worktree(main, "agent-gone")
        reading = collect_verdicts(
            main,
            _CONFIG,
            budget_seconds=60.0,
            process_cwds_fn=_elsewhere,
            classify_fn=lambda _repo: _classified(main, side, path),
        )
        assert len(reading.verdicts) == 1
        assert reading.verdicts[0].kind is VerdictKind.HUMAN


class TestUnreadableRepository:
    def test_a_failed_listing_is_logged_and_reads_nothing(
        self, main: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        def broken(_repo: Path) -> tuple[ClassifiedWorktree, ...]:
            raise RuntimeError("no git here")

        with caplog.at_level("DEBUG"):
            reading = collect_verdicts(
                main, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere, classify_fn=broken
            )
        assert reading == WorktreeReading((), False)
        assert "no git here" in caplog.text


class _Clock:
    """A clock a git call can push past the deadline."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class TestDeadlineInsideTheRead:
    def test_a_deadline_reached_inside_a_collecting_git_call_stops_the_read(
        self, main: Path
    ) -> None:
        _add_worktree(main, "agent-a")
        _add_worktree(main, "agent-b")
        clock = _Clock()

        def slow(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args[:1] == ("status",):
                clock.now += 100.0
            return run_git(cwd, *args, **kwargs)

        reading = collect_verdicts(
            main,
            _CONFIG,
            budget_seconds=10.0,
            run_fn=slow,
            process_cwds_fn=_elsewhere,
            clock=clock,
        )
        assert reading.incomplete is True
        assert len(reading.verdicts) < 2

    def test_a_git_call_outside_the_budgeted_runner_gets_the_remaining_time_only(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = _add_worktree(main, "agent-scratch", age_minutes=60)
        _git(path, "commit", "-q", "--allow-empty", "-m", "work")
        _git(main, "merge", "-q", "--ff-only", "agent-scratch")
        scratch = path / "untracked" / "scratch"
        scratch.mkdir(parents=True)
        (scratch / "note.txt").write_text("n\n", encoding="utf-8")
        clock = _Clock()
        answers: list[int] = []

        def late(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            clock.now += 100.0
            done = run_git(cwd, *args, **kwargs)
            answers.append(done.returncode)
            return done

        monkeypatch.setattr(worktree_judging, "run_git", late)
        reading = collect_verdicts(
            main, _CONFIG, budget_seconds=10.0, process_cwds_fn=_elsewhere, clock=clock
        )
        assert GIT_TIMED_OUT in answers
        assert reading.incomplete is True


class TestBudget:
    def test_a_spent_budget_is_reported_not_guessed(self, main: Path) -> None:
        _add_worktree(main, "agent-old")
        reading = _collect(main, budget=0.0)
        assert reading.incomplete is True
        assert reading.verdicts == ()

    def test_no_worktree_is_an_empty_complete_reading(self, main: Path) -> None:
        reading = _collect(main)
        assert reading.verdicts == ()
        assert reading.incomplete is False


class TestSummaryLines:
    def test_a_removable_worktree_is_counted_with_its_command(self, main: Path) -> None:
        _add_worktree(main, "agent-old")
        lines = worktree_summary_lines(
            main, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere
        )
        text = "\n".join(lines)
        assert "0 kept, 1 removable, 0 human, 0 foreign-side" in text
        assert "worktree-reap" in text
        assert "--reap" in text

    def test_not_a_repository_is_silent(self, tmp_path: Path) -> None:
        assert worktree_summary_lines(tmp_path, _CONFIG, budget_seconds=5.0) == []
