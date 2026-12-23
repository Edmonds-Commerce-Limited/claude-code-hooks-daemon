"""The automatic hygiene run and its one-line report (Plan 00656 R2; scratch by Plan 00665 TTL)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult

CONFIG = BranchesConfig()


def _inline(job: Callable[[], None]) -> None:
    job()


def _runner(
    removal: HandoverRemoval,
    calls: list[Path],
    clock: list[float],
) -> HygieneRunner:
    def sweep(repo: Path, config: BranchesConfig) -> HandoverRemoval:
        calls.append(repo)
        return removal

    return HygieneRunner(sweep=sweep, start=_inline, clock=lambda: clock[0], interval=600.0)


class TestHygieneRunner:
    def test_runs_once_per_interval(self, tmp_path: Path) -> None:
        calls: list[Path] = []
        clock = [1000.0]
        runner = _runner(HandoverRemoval(), calls, clock)
        runner.kick(tmp_path, CONFIG)
        runner.kick(tmp_path, CONFIG)
        assert calls == [tmp_path]
        clock[0] += 601.0
        runner.kick(tmp_path, CONFIG)
        assert calls == [tmp_path, tmp_path]

    def test_the_removal_is_reported_once_as_one_line(self, tmp_path: Path) -> None:
        removal = HandoverRemoval(local=("feat",), remote=("origin/feat",))
        runner = _runner(removal, [], [1000.0])
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "feat" in line
        assert "\n" not in line
        assert runner.take_report(tmp_path) is None

    def test_nothing_removed_says_nothing(self, tmp_path: Path) -> None:
        runner = _runner(HandoverRemoval(), [], [1000.0])
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_an_unchanged_kept_only_line_is_said_once(self, tmp_path: Path) -> None:
        """#391: 'removed nothing; kept 8' came back after every interval."""
        clock = [1000.0]
        runner = _runner(HandoverRemoval(kept=("a", "b")), [], clock)
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is not None
        clock[0] += 601.0
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_a_changed_kept_count_is_said(self, tmp_path: Path) -> None:
        clock = [1000.0]
        removal = [HandoverRemoval(kept=("a", "b"))]

        def sweep(repo: Path, config: BranchesConfig) -> HandoverRemoval:
            return removal[0]

        runner = HygieneRunner(sweep=sweep, start=_inline, clock=lambda: clock[0], interval=600.0)
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is not None
        removal[0] = HandoverRemoval(kept=("a",))
        clock[0] += 601.0
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is not None

    def test_a_failed_run_is_silent_and_does_not_raise(self, tmp_path: Path) -> None:
        def sweep(repo: Path, config: BranchesConfig) -> HandoverRemoval:
            raise RuntimeError("git broke")

        runner = HygieneRunner(sweep=sweep, start=_inline, clock=lambda: 0.0, interval=600.0)
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None


def test_linked_worktrees_share_one_run(tmp_path: Path) -> None:
    """A run is keyed by the repository's git common dir, not the worktree path."""
    root = tmp_path / "repo"
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q", str(root)], check=True)
    subprocess.run([*git, "-C", str(root), "commit", "-q", "--allow-empty", "-m", "r"], check=True)
    linked = tmp_path / "linked"
    subprocess.run(
        [*git, "-C", str(root), "worktree", "add", "-q", "-b", "side", str(linked)], check=True
    )
    calls: list[Path] = []

    def sweep(repo: Path, _config: BranchesConfig) -> HandoverRemoval:
        calls.append(repo)
        return HandoverRemoval()

    runner = HygieneRunner(sweep=sweep, start=_inline, clock=lambda: 0.0, interval=600.0)
    runner.kick(root, CONFIG)
    runner.kick(linked, CONFIG)
    assert calls == [root]


def _scratch_result(removed: int = 0, *, notice: str | None = None) -> TtlRunResult:
    return TtlRunResult(removed=removed, notice=notice)


class TestTheAutomaticScratchStepIsTheTtlSweep:
    """Plan 00665 TTL: the prompting session is passed in, the budget is small, nothing turns it off."""

    def _capture(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
        from claude_code_hooks_daemon.core import branch_hygiene_runner

        calls: list[dict[str, object]] = []

        def fake(
            main_scratch: Path, worktree_scratches: tuple[Path, ...], **kwargs: object
        ) -> TtlRunResult:
            calls.append(
                {"main_scratch": main_scratch, "worktree_scratches": worktree_scratches, **kwargs}
            )
            return TtlRunResult()

        monkeypatch.setattr(branch_hygiene_runner, "run_ttl_scratch", fake)
        return calls

    def test_kick_hands_the_prompting_session_to_the_scratch_step(self, tmp_path: Path) -> None:
        seen: list[str | None] = []

        def step(_repo: Path, session_id: str | None) -> TtlRunResult:
            seen.append(session_id)
            return TtlRunResult()

        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=step,
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG, "sess-1")
        assert seen == ["sess-1"]

    def test_the_default_step_sweeps_the_resolved_root_with_the_small_budget(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import (
            TTL_SWEEP_BUDGET_SECONDS,
            sweep_ttl_scratch_quietly,
        )
        from claude_code_hooks_daemon.core.scratch_deletion import EVENTS_FILE_NAME
        from claude_code_hooks_daemon.core.scratch_ttl_runner import RECORD_NAME, SIGHTINGS_NAME

        (tmp_path / "untracked" / "scratch").mkdir(parents=True)
        calls = self._capture(monkeypatch)
        sweep_ttl_scratch_quietly(tmp_path, "sess-1")

        assert len(calls) == 1
        call = calls[0]
        assert call["main_scratch"] == tmp_path / "untracked" / "scratch"
        assert call["session_id"] == "sess-1"
        assert call["budget_seconds"] == TTL_SWEEP_BUDGET_SECONDS
        assert call["record"] == tmp_path / "untracked" / RECORD_NAME
        assert call["events"] == tmp_path / "untracked" / EVENTS_FILE_NAME
        assert call["sightings"] == tmp_path / "untracked" / SIGHTINGS_NAME
        assert TTL_SWEEP_BUDGET_SECONDS <= 5.0

    def test_an_unknown_session_is_passed_as_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_ttl_scratch_quietly

        (tmp_path / "untracked" / "scratch").mkdir(parents=True)
        calls = self._capture(monkeypatch)
        sweep_ttl_scratch_quietly(tmp_path, None)
        assert calls[0]["session_id"] is None

    def test_an_obsolete_auto_apply_false_does_not_turn_the_sweep_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Design 8.09: the time-limit sweep ignores the key; the config loader warns once."""
        from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_ttl_scratch_quietly

        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nscratch:\n  sweep:\n    auto_apply: false\n'
        )
        (tmp_path / "untracked" / "scratch").mkdir(parents=True)
        calls = self._capture(monkeypatch)
        sweep_ttl_scratch_quietly(tmp_path, "sess-1")
        assert len(calls) == 1

    def test_no_scratch_root_means_no_run_and_no_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_ttl_scratch_quietly

        calls = self._capture(monkeypatch)

        assert sweep_ttl_scratch_quietly(tmp_path, "sess-1") == TtlRunResult()
        assert calls == []
        assert not (tmp_path / "untracked").exists()


class TestScratchInTheSameRun:
    """Task 2.8: the scratch step runs in-process and joins the ONE summary line."""

    def test_the_scratch_count_joins_the_one_branch_line(self, tmp_path: Path) -> None:
        removal = HandoverRemoval(local=("feat",), remote=("origin/feat",))
        runner = HygieneRunner(
            sweep=lambda _r, _c: removal,
            scratch=lambda _r, _s: _scratch_result(3),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "feat" in line
        assert "3 expired scratch" in line
        assert "\n" not in line
        assert runner.take_report(tmp_path) is None

    def test_scratch_alone_still_reports_one_line(self, tmp_path: Path) -> None:
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: _scratch_result(1),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "1 expired scratch" in line

    def test_no_scratch_removed_adds_nothing(self, tmp_path: Path) -> None:
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: _scratch_result(),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_a_scratch_failure_does_not_stop_the_branch_part(self, tmp_path: Path) -> None:
        def broken(_repo: Path, _session: str | None) -> TtlRunResult:
            raise RuntimeError("scratch broke")

        removal = HandoverRemoval(local=("feat",), remote=("origin/feat",))
        runner = HygieneRunner(
            sweep=lambda _r, _c: removal, scratch=broken, start=_inline, clock=lambda: 0.0
        )
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "feat" in line
        assert "scratch" not in line

    def test_the_migration_notice_joins_the_line_once_until_it_changes(
        self, tmp_path: Path
    ) -> None:
        notices = ["Scratch migration is set for X.", "Scratch migration is set for X.", "Y."]
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: _scratch_result(notice=notices.pop(0)),
            start=_inline,
            clock=lambda: 0.0,
            interval=0.0,
        )
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) == "Scratch migration is set for X."
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) == "Y."

    def test_the_scratch_step_prints_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: _scratch_result(1),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")

    def test_the_default_step_runs_in_process_and_prints_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """No scratch directory here: the real step does nothing, silently, and nothing breaks."""
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(), start=_inline, clock=lambda: 0.0
        )
        runner.kick(tmp_path, CONFIG)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")
        assert runner.take_report(tmp_path) is None


def _failed_result(*names: str) -> TtlRunResult:
    return TtlRunResult(failed=tuple(Path("/scratch/ttl-24h") / name for name in names))


def _failed_runner(results: list[TtlRunResult]) -> HygieneRunner:
    queue = list(results)
    return HygieneRunner(
        sweep=lambda _r, _c: HandoverRemoval(),
        scratch=lambda _r, _s: queue.pop(0),
        start=_inline,
        clock=lambda: 0.0,
        interval=0.0,
    )


class TestEntriesThatCouldNotBeRemovedAreNamedWithinACapAndOnlyWhenTheSetChanges:
    def test_five_names_then_plus_n_more(self) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import run_summary

        names = tuple(f"e{i}" for i in range(8))
        line = run_summary(HandoverRemoval(), 0, (), names)
        assert line is not None
        assert "8 scratch entries could not be removed" in line
        assert "(e0, e1, e2, e3, e4, +3 more)" in line
        assert "e5" not in line

    def test_the_same_set_twice_is_silent_the_second_time(self, tmp_path: Path) -> None:
        runner = _failed_runner([_failed_result("a", "b"), _failed_result("b", "a")])
        runner.kick(tmp_path, CONFIG)
        first = runner.take_report(tmp_path)
        assert first is not None
        assert "a, b" in first
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_a_changed_set_speaks_again(self, tmp_path: Path) -> None:
        runner = _failed_runner(
            [_failed_result("a"), _failed_result("a", "b"), _failed_result("b")]
        )
        for expected in ("a", "a, b", "b"):
            runner.kick(tmp_path, CONFIG)
            line = runner.take_report(tmp_path)
            assert line is not None
            assert f"({expected})" in line

    def test_empty_after_non_empty_is_silent(self, tmp_path: Path) -> None:
        runner = _failed_runner([_failed_result("a"), _failed_result()])
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is not None
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_the_set_returning_after_a_clear_speaks_again(self, tmp_path: Path) -> None:
        runner = _failed_runner([_failed_result("a"), _failed_result(), _failed_result("a")])
        for spoken in (True, False, True):
            runner.kick(tmp_path, CONFIG)
            assert (runner.take_report(tmp_path) is not None) is spoken
