"""The stop guard names a detached worktree whose commits only its HEAD reflog holds (#677).

``git worktree remove`` deletes the worktree's HEAD reflog with it, so such a commit is
one removal from lost. The worktree has no branch, so no touch record names it and no
ownership can be read: the finding is advisory, on the main thread's stop, and carries
the command that gives the commit a ref.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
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


def _findings(repo: Path, agent_id: str | None = None) -> list[StopFinding]:
    cfg = BranchesConfig()
    judgement = judge_stop(
        repo, build_inventory(repo, cfg), cfg, session_id="s-detached", agent_id=agent_id
    )
    return [f for f in judgement.findings if f.check == StopCheck.DETACHED_REFLOG_ONLY]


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
