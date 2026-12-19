"""A stub branch left at its dispatch base is not open work (Plan 00665 G9b).

An isolated agent's stub branch (``agent-<id>-<suffix>``) sits at the dispatch base
(an integration line's tip, say) while the agent works on a branch of its own. With
no commit of its own, past the unstarted grace window, and contained in the
integration line or another counted branch, it holds no work, so the open pool does
not count it. Real repositories throughout.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_creation
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import age_branch_reflog

_CONFIG = BranchesConfig(default="main", unstarted_grace_hours=24, integration_lines=["release/*"])
_STUB = "agent-a1b2c3-x9"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _commit(root, "base")
    _git(root, "switch", "-q", "-c", "release/1")
    _commit(root, "c1")
    _commit(root, "c2")
    _git(root, "switch", "-q", "main")
    return root


def _open(repo: Path) -> set[str]:
    return {name for work in read_pools(repo, _CONFIG).groups[Pool.OPEN] for name in work.names}


def _stub_at(repo: Path, ref: str, *, hours: int = 25) -> None:
    _git(repo, "branch", _STUB, ref)
    age_branch_reflog(repo, _STUB, hours=hours)


class TestStubBranches:
    def test_an_aged_stub_inside_the_integration_line_is_not_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        assert _STUB not in _open(repo)

    def test_a_young_stub_is_still_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1", hours=1)
        assert _STUB in _open(repo)

    def test_a_branch_with_a_commit_of_its_own_is_open(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "-c", _STUB, "release/1")
        _commit(repo, "own")
        _git(repo, "branch", "-f", "release/1", _STUB)
        _git(repo, "switch", "-q", "main")
        age_branch_reflog(repo, _STUB, hours=25)
        assert _STUB in _open(repo)

    def test_a_stub_outside_every_counted_line_is_open(self, repo: Path) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}")
        loose = _git(repo, "commit-tree", tree, "-m", "elsewhere")
        _stub_at(repo, loose)
        assert _STUB in _open(repo)

    def test_a_stub_with_a_dirty_worktree_is_open(self, repo: Path, tmp_path: Path) -> None:
        _stub_at(repo, "release/1~1")
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(tree), _STUB)
        (tree / "scratch.txt").write_text("unsaved\n")
        assert _STUB in _open(repo)

    def test_a_stub_with_a_clean_worktree_is_not_open(self, repo: Path, tmp_path: Path) -> None:
        _stub_at(repo, "release/1~1")
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), _STUB)
        assert _STUB not in _open(repo)

    def test_a_stub_inside_another_counted_branch_is_not_open(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "-c", "feature", "main")
        _commit(repo, "f1")
        _stub_at(repo, "feature")
        _commit(repo, "f2")
        _git(repo, "switch", "-q", "main")
        open_names = _open(repo)
        assert "feature" in open_names
        assert _STUB not in open_names

    def test_two_stubs_at_one_tip_do_not_vouch_for_each_other(self, repo: Path) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}")
        loose = _git(repo, "commit-tree", tree, "-m", "elsewhere")
        _stub_at(repo, loose)
        _git(repo, "branch", "agent-d4e5f6-y1", loose)
        age_branch_reflog(repo, "agent-d4e5f6-y1", hours=25)
        assert {_STUB, "agent-d4e5f6-y1"} <= _open(repo)

    def test_a_branch_with_no_reflog_is_kept_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        (repo / ".git" / "logs" / "refs" / "heads" / _STUB).unlink()
        loose = repo / ".git" / "refs" / "heads" / _STUB
        loose.touch()
        old = loose.stat().st_mtime - 25 * 3600
        os.utime(loose, (old, old))
        assert _STUB in _open(repo)


class TestStubsStayCountedOnDoubt:
    def test_a_stub_rebased_onto_a_newer_tip_is_open(self, repo: Path) -> None:
        _git(repo, "branch", _STUB, "release/1~1")
        _git(repo, "switch", "-q", _STUB)
        _git(repo, "rebase", "-q", "release/1")
        _git(repo, "switch", "-q", "main")
        age_branch_reflog(repo, _STUB, hours=25)
        assert _STUB in _open(repo)

    def test_a_stub_made_from_a_remote_ref_then_advanced_is_open(self, repo: Path) -> None:
        """Advanced to a tip only the LOCAL line holds: no pushed line proves it, so open."""
        _git(repo, "update-ref", "refs/remotes/origin/release/1", "release/1~1")
        _git(repo, "switch", "-q", "-c", _STUB, "origin/release/1")
        _git(repo, "merge", "-q", "--ff-only", "release/1")
        _git(repo, "switch", "-q", "main")
        age_branch_reflog(repo, _STUB, hours=25)
        assert _STUB in _open(repo)

    def test_a_branch_advanced_onto_the_pushed_line_tip_is_finished(self, repo: Path) -> None:
        """Past the unstarted grace, a branch whose tip a pushed line holds is merged work.

        It holds no commit the pushed line lacks, exactly as a branch at the default's
        tip past the grace is merged (owner ruling Q33: a line merge finishes a branch).
        """
        _git(repo, "update-ref", "refs/remotes/origin/release/1", "release/1~1")
        _git(repo, "switch", "-q", "-c", _STUB, "origin/release/1")
        _git(repo, "update-ref", "refs/remotes/origin/release/1", "release/1")
        _git(repo, "merge", "-q", "--ff-only", "origin/release/1")
        _git(repo, "switch", "-q", "main")
        age_branch_reflog(repo, _STUB, hours=25)
        assert _STUB not in _open(repo)

    def test_a_failed_reflog_read_keeps_the_stub_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        real = branch_creation.run_git

        def failing(cwd: Path, *args: str, **kwargs: Any) -> Any:
            if args[:2] == ("log", "-g"):
                return subprocess.CompletedProcess(args, 128, "", "boom")
            return real(cwd, *args, **kwargs)

        with patch.object(branch_creation, "run_git", failing):
            assert _STUB in _open(repo)

    def test_a_failed_worktree_listing_keeps_the_stub_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        with patch.object(branch_creation, "worktrees_by_branch", return_value=None):
            assert _STUB in _open(repo)


class _Clock:
    """A fake monotonic clock that slow git calls advance."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class TestStubTimeBudget:
    def _many_stubs(self, repo: Path, tmp_path: Path) -> list[str]:
        _git(repo, "switch", "-q", "release/1")
        for index in range(8):
            _commit(repo, f"more{index}")
        _git(repo, "switch", "-q", "main")
        stubs = [f"agent-{index:06x}-s" for index in range(6)]
        for index, name in enumerate(stubs):
            _git(repo, "branch", name, f"release/1~{index}")
            age_branch_reflog(repo, name, hours=25)
            _git(repo, "worktree", "add", "-q", str(tmp_path / f"wt{index}"), name)
        return stubs

    def test_a_slow_git_exhausts_the_stub_budget_and_the_rest_stay_counted(
        self, repo: Path, tmp_path: Path
    ) -> None:
        stubs = self._many_stubs(repo, tmp_path)
        clock = _Clock()
        real = branch_creation.run_git
        timeouts: list[float] = []

        def slow(cwd: Path, *args: str, **kwargs: Any) -> Any:
            if args[0] == "status" or args[1].startswith("--contains"):
                timeouts.append(kwargs["timeout"])
                clock.now += 2.0
            return real(cwd, *args, **kwargs)

        started = clock.now
        with (
            patch.object(branch_creation, "_monotonic", clock),
            patch.object(branch_creation, "run_git", slow),
        ):
            open_names = _open(repo)
        assert set(stubs) & open_names, "the slow git must leave some stub counted"
        assert set(stubs) - open_names, "the first stub is judged inside the budget"
        assert clock.now - started <= Timeout.GIT_BRANCH_STUB_BUDGET
        assert all(value <= Timeout.GIT_BRANCH_STUB_BUDGET for value in timeouts)

    def test_an_exhausted_verdict_budget_judges_no_stub(self, repo: Path, tmp_path: Path) -> None:
        stubs = self._many_stubs(repo, tmp_path)
        clock = _Clock()
        spent = clock.now - Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
        with (
            patch.object(branch_creation, "_monotonic", clock),
            patch.object(branch_creation, "_verdict_start", return_value=spent),
        ):
            assert set(stubs) <= _open(repo)

    def test_the_stub_deadline_never_passes_the_verdict_budget(self) -> None:
        clock = _Clock()
        ceiling = Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
        with patch.object(branch_creation, "_monotonic", clock):
            early = branch_creation._StubDeadline(clock.now)
            late = branch_creation._StubDeadline(clock.now - ceiling + 1)
            assert early.timeout() == min(
                Timeout.GIT_BRANCH_STUB_BUDGET, branch_creation.branch_metadata_timeout()
            )
            assert late.timeout() == 1.0
            clock.now += 1.0
            assert late.timeout() is None
