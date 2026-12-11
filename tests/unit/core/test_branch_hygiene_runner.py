"""The automatic hygiene run and its one-line report (Plan 00656 R2)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner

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
