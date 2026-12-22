"""The automatic hygiene run and its one-line report (Plan 00656 R2)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult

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


def _scratch_result(*names: str, errors: tuple[str, ...] = ()) -> ScratchApplyResult:
    return ScratchApplyResult(removed=names, deleted=len(names), freed_bytes=10, errors=errors)


class TestTheAutomaticScratchStepIsBoundedAndSessionAware:
    """Review r1: the prompting session is passed in, the budget is small, a switch turns it off."""

    def _capture(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
        from claude_code_hooks_daemon.core import branch_hygiene_runner

        calls: list[dict[str, object]] = []

        def fake(repo: Path, **kwargs: object) -> ScratchApplyResult:
            calls.append({"repo": repo, **kwargs})
            return ScratchApplyResult()

        monkeypatch.setattr(branch_hygiene_runner, "apply_expired_scratch", fake)
        return calls

    def test_kick_hands_the_prompting_session_to_the_scratch_step(self, tmp_path: Path) -> None:
        seen: list[str | None] = []

        def step(_repo: Path, session_id: str | None) -> ScratchApplyResult:
            seen.append(session_id)
            return ScratchApplyResult()

        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=step,
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG, "sess-1")
        assert seen == ["sess-1"]

    def test_the_default_step_passes_the_session_and_the_small_budget(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import (
            apply_expired_scratch_quietly,
        )
        from claude_code_hooks_daemon.core.scratch_apply import (
            SCRATCH_AUTO_APPLY_ENTRY_SHARE,
            SCRATCH_AUTO_APPLY_MAX_INODES,
            SCRATCH_AUTO_APPLY_SECONDS,
        )

        calls = self._capture(monkeypatch)
        apply_expired_scratch_quietly(tmp_path, "sess-1")
        assert calls == [
            {
                "repo": tmp_path,
                "own_session": "sess-1",
                "budget_seconds": SCRATCH_AUTO_APPLY_SECONDS,
                "max_inodes": SCRATCH_AUTO_APPLY_MAX_INODES,
                "entry_share": SCRATCH_AUTO_APPLY_ENTRY_SHARE,
                "include_worktrees": False,
            }
        ]

    def test_an_unknown_session_is_passed_as_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import (
            apply_expired_scratch_quietly,
        )

        calls = self._capture(monkeypatch)
        apply_expired_scratch_quietly(tmp_path, None)
        assert calls[0]["own_session"] is None

    def test_the_switch_turns_the_automatic_delete_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import (
            apply_expired_scratch_quietly,
        )

        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nscratch:\n  sweep:\n    auto_apply: false\n'
        )
        calls = self._capture(monkeypatch)
        result = apply_expired_scratch_quietly(tmp_path, "sess-1")
        assert calls == []
        assert result == ScratchApplyResult()

    def test_an_unreadable_config_is_logged_and_the_step_stays_enabled(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from claude_code_hooks_daemon.core import branch_hygiene_runner

        def unreadable(_repo: Path) -> object:
            raise ValueError("bad yaml")

        monkeypatch.setattr(branch_hygiene_runner, "project_config", unreadable)
        calls = self._capture(monkeypatch)
        with caplog.at_level("WARNING"):
            branch_hygiene_runner.apply_expired_scratch_quietly(tmp_path, "sess-1")
        assert len(calls) == 1
        assert "config could not be read" in caplog.text

    def test_the_switch_defaults_on(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import (
            apply_expired_scratch_quietly,
        )

        calls = self._capture(monkeypatch)
        apply_expired_scratch_quietly(tmp_path, "sess-1")
        assert len(calls) == 1


class TestScratchInTheSameRun:
    """Task 2.8: the expired-scratch apply runs in-process and joins the ONE summary line."""

    def test_the_scratch_count_joins_the_one_branch_line(self, tmp_path: Path) -> None:
        removal = HandoverRemoval(local=("feat",), remote=("origin/feat",))
        runner = HygieneRunner(
            sweep=lambda _r, _c: removal,
            scratch=lambda _r, _s: _scratch_result("a", "b", "c"),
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
            scratch=lambda _r, _s: _scratch_result("a"),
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
        def broken(_repo: Path, _session: str | None) -> ScratchApplyResult:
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

    def test_a_scratch_refusal_is_logged_and_the_branch_part_still_reports(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        refused = ScratchApplyResult(refusal="the config could not be read")
        removal = HandoverRemoval(local=("feat",), remote=("origin/feat",))
        runner = HygieneRunner(
            sweep=lambda _r, _c: removal,
            scratch=lambda _r, _s: refused,
            start=_inline,
            clock=lambda: 0.0,
        )
        with caplog.at_level("WARNING"):
            runner.kick(tmp_path, CONFIG)
        assert "the config could not be read" in caplog.text
        assert runner.take_report(tmp_path) is not None

    def test_the_scratch_step_prints_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: _scratch_result("a"),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")

    def test_the_default_step_runs_the_real_apply_in_process_and_prints_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """No scratch directory here: the real core refuses, silently, and nothing breaks."""
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(), start=_inline, clock=lambda: 0.0
        )
        runner.kick(tmp_path, CONFIG)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")
        assert runner.take_report(tmp_path) is None

    def test_the_automatic_path_reads_processes_with_the_checkout_owners(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#647: removal is permanent, so a checkout owner's process is never skipped."""
        from claude_code_hooks_daemon.core import scratch_liveness

        (tmp_path / "untracked" / "scratch").mkdir(parents=True)
        seen: list[frozenset[int]] = []

        def spy(**kwargs: object) -> scratch_liveness.ProcessCwdReading:
            owners = kwargs["checkout_owners"]
            assert isinstance(owners, frozenset)
            seen.append(owners)
            return scratch_liveness.ProcessCwdReading({}, ())

        monkeypatch.setattr(scratch_liveness, "read_process_cwds", spy)
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(), start=_inline, clock=lambda: 0.0
        )
        runner.kick(tmp_path, CONFIG)
        assert seen
        assert seen[0] == frozenset({tmp_path.stat().st_uid})


def _stuck_result(*names: str) -> ScratchApplyResult:
    return ScratchApplyResult(stuck=tuple((name, "walk capped") for name in names))


def _stuck_runner(results: list[ScratchApplyResult]) -> HygieneRunner:
    queue = list(results)
    return HygieneRunner(
        sweep=lambda _r, _c: HandoverRemoval(),
        scratch=lambda _r, _s: queue.pop(0),
        start=_inline,
        clock=lambda: 0.0,
        interval=0.0,
    )


class TestStuckEntriesAreNamedWithinACapAndOnlyWhenTheSetChanges:
    def test_five_names_then_plus_n_more(self) -> None:
        from claude_code_hooks_daemon.core.branch_hygiene_runner import run_summary

        names = tuple(f"e{i}" for i in range(8))
        line = run_summary(HandoverRemoval(), 0, (), names)
        assert line is not None
        assert "8 scratch entries" in line
        assert "(e0, e1, e2, e3, e4, +3 more)" in line
        assert "e5" not in line

    def test_the_same_set_twice_is_silent_the_second_time(self, tmp_path: Path) -> None:
        runner = _stuck_runner([_stuck_result("a", "b"), _stuck_result("b", "a")])
        runner.kick(tmp_path, CONFIG)
        first = runner.take_report(tmp_path)
        assert first is not None
        assert "a, b" in first
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_a_changed_set_speaks_again(self, tmp_path: Path) -> None:
        runner = _stuck_runner(
            [_stuck_result("a"), _stuck_result("a", "b"), _stuck_result("b")]
        )
        for expected in ("a", "a, b", "b"):
            runner.kick(tmp_path, CONFIG)
            line = runner.take_report(tmp_path)
            assert line is not None
            assert f"({expected})" in line

    def test_empty_after_non_empty_is_silent(self, tmp_path: Path) -> None:
        runner = _stuck_runner([_stuck_result("a"), _stuck_result()])
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is not None
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_the_set_returning_after_a_clear_speaks_again(self, tmp_path: Path) -> None:
        runner = _stuck_runner([_stuck_result("a"), _stuck_result(), _stuck_result("a")])
        for spoken in (True, False, True):
            runner.kick(tmp_path, CONFIG)
            assert (runner.take_report(tmp_path) is not None) is spoken
