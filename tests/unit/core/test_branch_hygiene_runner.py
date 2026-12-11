"""The automatic hygiene run and its one-line report (Plan 00656 R2)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner, scratch_clause

CONFIG = BranchesConfig()


def _inline(job: Callable[[], None]) -> None:
    job()


def _no_scratch(repo: Path) -> str | None:
    return None


def _runner(
    removal: HandoverRemoval,
    calls: list[Path],
    clock: list[float],
    scratch: Callable[[Path], str | None] = _no_scratch,
) -> HygieneRunner:
    def sweep(repo: Path, config: BranchesConfig) -> HandoverRemoval:
        calls.append(repo)
        return removal

    return HygieneRunner(
        sweep=sweep, scratch=scratch, start=_inline, clock=lambda: clock[0], interval=600.0
    )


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

    def test_the_expired_scratch_sweep_rides_in_the_same_one_line(self, tmp_path: Path) -> None:
        removal = HandoverRemoval(local=("feat",))
        runner = _runner(removal, [], [1000.0], scratch=lambda repo: "expired scratch: 2 removed")
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "\n" not in line
        assert "feat" in line and "expired scratch: 2 removed" in line

    def test_scratch_alone_is_reported(self, tmp_path: Path) -> None:
        runner = _runner(HandoverRemoval(), [], [1000.0], scratch=lambda repo: "expired scratch: 1")
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) == "Branch hygiene: expired scratch: 1"

    def test_the_scratch_step_summary_is_read_from_its_first_line(self) -> None:
        out = "scratch-sweep-apply: removed 3 entries, each archived and restorable\n  - x"
        assert scratch_clause(0, out) == "expired scratch: removed 3 entries (archived, restorable)"
        assert scratch_clause(0, "scratch-sweep-apply: removed 0 entries, each archived") is None
        assert scratch_clause(1, "refused") is None

    def test_nothing_removed_says_nothing(self, tmp_path: Path) -> None:
        runner = _runner(HandoverRemoval(), [], [1000.0])
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None

    def test_a_failed_run_is_silent_and_does_not_raise(self, tmp_path: Path) -> None:
        def sweep(repo: Path, config: BranchesConfig) -> HandoverRemoval:
            raise RuntimeError("git broke")

        runner = HygieneRunner(
            sweep=sweep, scratch=_no_scratch, start=_inline, clock=lambda: 0.0, interval=600.0
        )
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

    runner = HygieneRunner(
        sweep=sweep, scratch=_no_scratch, start=_inline, clock=lambda: 0.0, interval=600.0
    )
    runner.kick(root, CONFIG)
    runner.kick(linked, CONFIG)
    assert calls == [root]
