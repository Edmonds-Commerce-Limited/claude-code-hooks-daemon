"""Orphaned branches are reported by the command that removed their siblings.

Plan 00352 Task 1.2 decided the surface: `worktree-reap` REPORTS branches with
no worktree, because the moment a human needs to know is the moment they finish
reaping — three branches going quiet is invisible unless the thing that just
removed their siblings says so. Acting on them needs `--reap-branches`, a
separate flag, because widening `--reap` would change what an existing scripted
invocation does without anyone re-reading it.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_reaping
from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_LISTING = """worktree /repo
HEAD aaa
branch refs/heads/main

worktree /repo/.claude/worktrees/agent-attached-1
HEAD bbb
branch refs/heads/agent-attached-1
"""

# Full refs, matching the `--format=%(refname)` the listing asks for. `:short`
# would yield `heads/<name>` for a branch shadowed by a same-named tag — a string
# no git command accepts (Plan 00254).
_ALL_BRANCHES = (
    "refs/heads/agent-attached-1\nrefs/heads/agent-orphan-2\nrefs/heads/agent-orphan-3\n"
)
_MERGED_BRANCHES = "refs/heads/agent-attached-1\nrefs/heads/agent-orphan-2\n"


class _FakeGit:
    """One clean attached worktree, plus a merged and an unmerged orphan."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args[0] == "worktree" and args[1] == "list":
            return subprocess.CompletedProcess([], 0, _LISTING, "")
        if args[0] == "status":
            return subprocess.CompletedProcess([], 0, "", "")
        if args[0] == "rev-list":
            return subprocess.CompletedProcess([], 0, "0\n", "")
        if args[0] == "cherry":
            return subprocess.CompletedProcess([], 0, "", "")
        if args[0] == "branch" and "--merged" in args:
            return subprocess.CompletedProcess([], 0, _MERGED_BRANCHES, "")
        if args[0] == "branch" and "--list" in args:
            return subprocess.CompletedProcess([], 0, _ALL_BRANCHES, "")
        # worktree remove / branch -d
        return subprocess.CompletedProcess([], 0, "", "")

    @property
    def branch_deletions(self) -> list[tuple[str, ...]]:
        return [call for call in self.calls if call[0] == "branch" and "-d" in call]


def _args(**overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "project_root": "/repo",
        "base_branch": "main",
        "reap": False,
        "only": None,
        "reap_branches": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _old_enough(_path: Path) -> float:
    return 999_999.0


def _nobody_home() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def _reap(args: argparse.Namespace, *, run_fn: RunGit) -> int:
    """`cmd_worktree_reap` with Plan 00372's age/process axis held old/empty.

    This file's subject is the orphaned-branch report, not that axis — held
    old/empty by default so it stays silent here, as is the ignored-content check.
    """
    return cmd_worktree_reap(
        args,
        run_fn=run_fn,
        age_fn=_old_enough,
        process_cwds_fn=_nobody_home,
        blockers_fn=lambda _path, _regenerable: (),
    )


@pytest.fixture
def git() -> _FakeGit:
    return _FakeGit()


@pytest.fixture(autouse=True)
def deletions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Branch names handed to the delete engine (real-git behaviour is tested elsewhere)."""
    handed_over: list[str] = []

    def fake(_repo: Path, names: list[str], **_kwargs: object) -> DeletionReport:
        handed_over.extend(names)
        return DeletionReport(deleted=tuple(names))

    monkeypatch.setattr(worktree_reaping, "delete_branches", fake)
    return handed_over


class TestTheReportNamesThem:
    def test_an_orphaned_branch_appears(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(), run_fn=git)
        assert "agent-orphan-2" in capsys.readouterr().out

    def test_a_branch_that_still_has_a_worktree_is_not_called_orphaned(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(), run_fn=git)
        out = capsys.readouterr().out
        orphan_lines = [line for line in out.splitlines() if "ORPHAN" in line]
        assert not any("agent-attached-1" in line for line in orphan_lines)

    def test_the_unmerged_one_is_reported_with_its_reason(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """One that silently vanishes from the report looks handled."""
        _reap(_args(), run_fn=git)
        out = capsys.readouterr().out
        assert "agent-orphan-3" in out
        assert "not fully merged" in out


class TestReapDoesNotTouchBranches:
    def test_the_worktree_flag_alone_deletes_no_standalone_branch(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Widening --reap would change what an existing caller does."""
        _reap(_args(reap=True), run_fn=git)
        deleted = [call[2] for call in git.branch_deletions]
        assert not any("agent-orphan" in target for target in deleted)


class TestActingOnBranchesNeedsItsOwnFlag:
    def test_the_merged_orphan_is_deleted(
        self, git: _FakeGit, deletions: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap_branches=True), run_fn=git)
        assert "agent-orphan-2" in deletions

    def test_the_unmerged_orphan_is_never_handed_to_the_delete(
        self, git: _FakeGit, deletions: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap_branches=True), run_fn=git)
        assert "agent-orphan-3" not in deletions

    def test_no_branch_is_ever_deleted_with_capital_d(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap_branches=True), run_fn=git)
        assert not any("-D" in call for call in git.calls)


class TestNarrowingToOneWorktree:
    def test_only_suppresses_the_branch_report(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """`--only` names a worktree, so branches are not what was asked about."""
        _reap(_args(only=["agent-attached-1"]), run_fn=git)
        assert "ORPHAN" not in capsys.readouterr().out
