"""The stop guard names a detached worktree whose commits only its HEAD reflog holds (#677).

``git worktree remove`` deletes the worktree's HEAD reflog with it, so such a commit is
one removal from lost. The worktree has no branch, so no touch record names it and no
ownership can be read: the finding is advisory, on the main thread's stop, and carries
the command that gives the commit a ref.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_stop_guard
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck, StopFinding, judge_stop
from tests.support.git_fixtures import git_setup_timeout


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return done.stdout.strip()


def _findings(
    repo: Path, agent_id: str | None = None, check: StopCheck = StopCheck.DETACHED_REFLOG_ONLY
) -> list[StopFinding]:
    cfg = BranchesConfig()
    judgement = judge_stop(
        repo, build_inventory(repo, cfg), cfg, session_id="s-detached", agent_id=agent_id
    )
    return [f for f in judgement.findings if f.check == check]


@pytest.fixture
def detached(tmp_git_repo: Path, tmp_path: Path) -> tuple[Path, Path, str]:
    """A detached worktree that made a commit, then moved HEAD back onto the base."""
    base = git(tmp_git_repo, "rev-parse", "HEAD")
    tree = tmp_path / "det"
    git(tmp_git_repo, "worktree", "add", "-q", "--detach", str(tree), base)
    (tree / "work.txt").write_text("work\n")
    git(tree, "add", "work.txt")
    git(tree, "commit", "-q", "-m", "work only the reflog will hold")
    lost = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", base)
    return tmp_git_repo, tree, lost


class TestAReflogOnlyCommitIsNamed:
    def test_the_main_thread_stop_names_it_as_advisory(
        self, detached: tuple[Path, Path, str]
    ) -> None:
        repo, tree, lost = detached
        found = _findings(repo)
        assert len(found) == 1
        assert found[0].advisory is True
        assert found[0].tip == lost
        assert found[0].worktree == tree.resolve()

    def test_the_note_names_the_commit_and_the_command_that_keeps_it(
        self, detached: tuple[Path, Path, str]
    ) -> None:
        repo, tree, lost = detached
        note = _findings(repo)[0].note
        assert lost[:12] in note
        assert "HEAD reflog" in note
        assert "branch <name>" in note
        assert str(tree.resolve()) in note

    def test_a_ref_holding_the_commit_clears_it(self, detached: tuple[Path, Path, str]) -> None:
        repo, tree, lost = detached
        git(tree, "branch", "keep-it", lost)
        assert _findings(repo) == []

    def test_a_sub_agent_stop_does_not_scan_the_repository(
        self, detached: tuple[Path, Path, str]
    ) -> None:
        repo, _tree, _lost = detached
        assert _findings(repo, agent_id="agent-1") == []


class TestNothingElseIsNamed:
    def test_a_detached_worktree_that_made_nothing(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        tree = tmp_path / "idle"
        git(tmp_git_repo, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
        assert _findings(tmp_git_repo) == []

    def test_a_detached_head_that_still_carries_its_commit(
        self, detached: tuple[Path, Path, str]
    ) -> None:
        # HEAD itself is a holder: the commit is not reflog-only while HEAD is on it.
        repo, tree, lost = detached
        git(tree, "checkout", "-q", "--detach", lost)
        assert _findings(repo) == []

    def test_no_worktrees_at_all(self, tmp_git_repo: Path) -> None:
        assert _findings(tmp_git_repo) == []


class TestAPrunableWorktreeIsChecked:
    """A worktree whose directory is gone keeps its HEAD in git's record until a prune."""

    def test_its_unheld_head_is_named_with_a_command_run_from_the_repository(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        tree = tmp_path / "gone"
        git(tmp_git_repo, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
        (tree / "work.txt").write_text("work\n")
        git(tree, "add", "work.txt")
        git(tree, "commit", "-q", "-m", "work only the worktree record holds")
        lost = git(tree, "rev-parse", "HEAD")
        shutil.rmtree(tree)
        found = _findings(tmp_git_repo)
        assert len(found) == 1
        assert found[0].advisory is True
        assert found[0].tip == lost
        assert found[0].commands == (f"git -C {tmp_git_repo.resolve()} branch <name> {lost[:12]}",)
        assert "worktree prune" in found[0].note

    def test_a_prunable_worktree_whose_head_a_branch_holds_is_not_named(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        tree = tmp_path / "gone-clean"
        git(tmp_git_repo, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
        shutil.rmtree(tree)
        assert _findings(tmp_git_repo) == []


class TestWhatCannotBeCheckedIsSaid:
    """An unreadable reflog or a spent budget lets the stop through, but says so once."""

    def test_an_unreadable_reflog_gives_one_advisory_naming_the_worktree(
        self, detached: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo, tree, _lost = detached
        monkeypatch.setattr(branch_stop_guard, "unheld_reflog_commit", lambda _run, **_kw: None)
        assert _findings(repo) == []
        unchecked = _findings(repo, check=StopCheck.DETACHED_UNCHECKED)
        assert len(unchecked) == 1
        assert unchecked[0].advisory is True
        assert "could not be checked" in unchecked[0].note
        assert str(tree.resolve()) in unchecked[0].note

    def test_a_spent_budget_leaves_the_judgement_incomplete(self, tmp_git_repo: Path) -> None:
        class Spent:
            def git(self, _cwd: Path, *_args: str) -> None:
                return None

            def spent(self) -> bool:
                return True

        spent = cast("branch_stop_guard._Budget", Spent())
        found, finished = branch_stop_guard._detached_reflog_findings(
            tmp_git_repo, spent, BranchesConfig()
        )
        assert found == ()
        assert finished is False

    def test_a_readable_repository_adds_no_such_advisory(
        self, detached: tuple[Path, Path, str]
    ) -> None:
        repo, _tree, _lost = detached
        assert _findings(repo, check=StopCheck.DETACHED_UNCHECKED) == []
