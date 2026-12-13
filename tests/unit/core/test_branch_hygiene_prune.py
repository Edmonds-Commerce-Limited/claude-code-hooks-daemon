"""The automatic hygiene run prunes stale worktree registrations of this side (Plan 00665 B4)."""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_hygiene_runner
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import (
    PRUNE_BUDGET_SECONDS,
    HygieneRunner,
    prune_stale_registrations,
    run_summary,
)
from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult
from claude_code_hooks_daemon.core.worktree_side import PruneOutcome, mark_origin

CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "i",
    )
    return repo


def _listed(repo: Path) -> str:
    return _git(repo, "worktree", "list", "--porcelain")


def _no_scratch(_repo: Path, _session: str | None) -> ScratchApplyResult:
    return ScratchApplyResult()


def _inline(job: Callable[[], None]) -> None:
    job()


class TestPruneStaleRegistrations:
    def test_a_gone_registration_of_this_side_is_pruned_and_named(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        tree = tmp_path / "wt-gone"
        _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        mark_origin(tree, repo)
        shutil.rmtree(tree)
        assert prune_stale_registrations(repo) == (tree,)
        assert str(tree) not in _listed(repo)

    def test_a_registration_without_proof_of_this_side_is_kept(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        tree = tmp_path / "wt-unknown"
        _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        shutil.rmtree(tree)
        assert prune_stale_registrations(repo) == ()
        assert str(tree) in _listed(repo)

    def test_only_the_gone_registration_of_this_side_is_pruned(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        gone = tmp_path / "wt-gone"
        unknown = tmp_path / "wt-unknown"
        for tree in (gone, unknown):
            _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        mark_origin(gone, repo)
        shutil.rmtree(gone)
        shutil.rmtree(unknown)
        assert prune_stale_registrations(repo) == (gone,)
        listed = _listed(repo)
        assert str(gone) not in listed
        assert str(unknown) in listed
        assert "locked" not in listed

    def test_a_live_registration_is_kept(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        tree = tmp_path / "wt-live"
        _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        mark_origin(tree, repo)
        assert prune_stale_registrations(repo) == ()
        assert str(tree) in _listed(repo)

    def test_the_prune_runs_under_a_deadline(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        tree = tmp_path / "wt-gone"
        _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        mark_origin(tree, repo)
        shutil.rmtree(tree)
        seen: dict[str, float | None] = {}
        real = branch_hygiene_runner.prune_sparing_other_side

        def spy(path: Path, *, timeout: float, deadline: float | None = None) -> PruneOutcome:
            seen["deadline"] = deadline
            return real(path, timeout=timeout, deadline=deadline)

        monkeypatch.setattr(branch_hygiene_runner, "prune_sparing_other_side", spy)
        before = time.monotonic()
        assert prune_stale_registrations(repo) == (tree,)
        deadline = seen["deadline"]
        assert deadline is not None
        assert before < deadline <= time.monotonic() + PRUNE_BUDGET_SECONDS

    def test_a_repository_that_cannot_be_read_prunes_nothing(self, tmp_path: Path) -> None:
        assert prune_stale_registrations(tmp_path / "missing") == ()


class TestInTheRun:
    def test_a_real_run_prunes_and_reports_the_gone_tree(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        gone = tmp_path / "wt-gone"
        _git(repo, "worktree", "add", "-q", "--detach", str(gone))
        mark_origin(gone, repo)
        shutil.rmtree(gone)
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=_no_scratch,
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(repo, CONFIG)
        line = runner.take_report(repo)
        assert line is not None
        assert str(gone) in line
        assert str(gone) not in _listed(repo)

    def test_the_pruned_paths_join_the_one_line(self, tmp_path: Path) -> None:
        gone = tmp_path / "wt-a"
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=_no_scratch,
            prune=lambda _r: (gone,),
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert str(gone) in line
        assert "\n" not in line

    def test_a_failing_prune_does_not_stop_the_run(self, tmp_path: Path) -> None:
        def boom(_r: Path) -> tuple[Path, ...]:
            raise RuntimeError("git broke")

        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(local=("feat",)),
            scratch=_no_scratch,
            prune=boom,
            start=_inline,
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "feat" in line

    def test_summary_names_each_pruned_registration(self) -> None:
        line = run_summary(HandoverRemoval(), 0, (Path("/a"), Path("/b")))
        assert line is not None
        assert "2 stale worktree registrations" in line
        assert "/a" in line
        assert "/b" in line
        assert run_summary(HandoverRemoval(), 0, ()) is None
