"""The hygiene line names the explicit reap verb when done worktrees can be reaped (Plan 00665).

The prompt path only COUNTS (a dry judging, no moves); removal stays an explicit command.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import (
    HygieneRunner,
    run_summary,
)
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult
from claude_code_hooks_daemon.core.whole_worktree_reap import count_reapable
from claude_code_hooks_daemon.utils.cli_command import whole_reap_command
from tests.support.done_worktree import (
    LATER,
    NAME,
    add_done_worktree,
    git_environment,
    make_repo,
    write,
)

VERB = "bin/hooks-daemon worktree-reap --reap --whole"
CONFIG = BranchesConfig(default="main")


def _no_scratch(_repo: Path, _session: str | None) -> TtlRunResult:
    return TtlRunResult()


class TestTheLineNamesTheVerb:
    def test_one_reapable_worktree_is_named_with_the_verb(self) -> None:
        line = run_summary(HandoverRemoval(), 0, reapable=1)
        assert line is not None
        assert "1 done worktree" in line
        assert VERB in line

    def test_several_are_counted_in_the_plural(self) -> None:
        line = run_summary(HandoverRemoval(), 0, reapable=3)
        assert line is not None
        assert "3 done worktrees" in line
        assert VERB in line

    def test_the_verb_is_spelled_for_this_install(self) -> None:
        """In a client the launcher is under ``.claude/hooks-daemon/``, not at the root."""
        line = run_summary(HandoverRemoval(), 0, reapable=1)
        assert line is not None
        assert f"`{whole_reap_command()}`" in line

    def test_none_adds_nothing(self) -> None:
        assert run_summary(HandoverRemoval(), 0, reapable=0) is None

    def test_a_run_that_sees_reapable_worktrees_leaves_the_line(self, tmp_path: Path) -> None:
        runner = HygieneRunner(
            sweep=lambda repo, config: HandoverRemoval(),
            scratch=_no_scratch,
            prune=lambda repo: (),
            record=lambda repo: None,
            reapable=lambda repo, config, skip: 2,
            start=lambda job: job(),
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        report = runner.take_report(tmp_path)
        assert report is not None
        assert VERB in report

    def test_a_failing_count_never_stops_the_run(self, tmp_path: Path) -> None:
        def broken(_repo: Path, _config: BranchesConfig, _skip: tuple[Path, ...]) -> int:
            raise RuntimeError("git broke")

        runner = HygieneRunner(
            sweep=lambda repo, config: HandoverRemoval(),
            scratch=_no_scratch,
            prune=lambda repo: (),
            record=lambda repo: None,
            reapable=broken,
            start=lambda job: job(),
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        assert runner.take_report(tmp_path) is None


class TestTheDryCount:
    @pytest.fixture(autouse=True)
    def _identity(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        git_environment(monkeypatch, tmp_path)

    def test_a_done_worktree_is_counted_and_nothing_moves(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path)
        path = add_done_worktree(repo)
        write(path / "untracked" / "scratch" / "n.log", "note\n")

        count = count_reapable(repo, CONFIG, now_fn=lambda: time.time() + LATER)

        assert count == 1
        assert path.is_dir()
        assert (path / "untracked" / "scratch" / "n.log").is_file()
        assert not (repo / "untracked" / "scratch" / "ttl-24h").exists()

    def test_a_worktree_inside_its_quiet_period_is_not_counted(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path)
        add_done_worktree(repo)

        assert count_reapable(repo, CONFIG, now_fn=time.time) == 0

    def test_a_worktree_with_uncommitted_work_is_not_counted(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path)
        path = add_done_worktree(repo, NAME)
        write(path / "new.txt")

        assert count_reapable(repo, CONFIG, now_fn=lambda: time.time() + LATER) == 0
