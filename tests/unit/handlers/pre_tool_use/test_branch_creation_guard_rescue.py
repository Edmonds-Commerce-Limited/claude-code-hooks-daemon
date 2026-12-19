"""The creation guard lets a rescue through, in feature-branch and single-branch mode (#821)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)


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


@pytest.fixture
def lost(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.txt").write_text("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-q", "-m", "base")
    for name in ("one", "two"):
        git(repo, "switch", "-q", "-c", name, "main")
        (repo / f"{name}.txt").write_text(name)
        git(repo, "add", f"{name}.txt")
        git(repo, "commit", "-q", "-m", name)
        git(repo, "switch", "-q", "main")
    tree = tmp_path / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    (tree / "w.txt").write_text("w")
    git(tree, "add", "w.txt")
    git(tree, "commit", "-q", "-m", "work")
    sha = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", "main")
    return repo, tree, sha


@pytest.fixture
def lost_head(lost: tuple[Path, Path, str]) -> tuple[Path, Path, str]:
    """The same worktree, detached AT the commit only its reflog and HEAD hold."""
    repo, tree, sha = lost
    git(tree, "checkout", "-q", "--detach", sha)
    return repo, tree, sha


def _guard(repo: Path, **fields: Any) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        default="main", wip=BranchWipConfig(cap=1, creation_grace=0), **fields
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_a_full_open_pool_refuses_a_plain_creation(lost: tuple[Path, Path, str]) -> None:
    repo, tree, _ = lost
    assert _guard(repo).handle(_bash("git switch -c feat", tree)).decision == Decision.DENY


def test_a_full_open_pool_lets_a_rescue_through_and_records_it(
    lost: tuple[Path, Path, str],
) -> None:
    repo, tree, sha = lost
    command = f"git branch rescued {sha}"
    result = _guard(repo).handle(_bash(command, tree))
    assert result.decision == Decision.ALLOW
    assert any("rescue" in line.lower() for line in result.context or [])
    assert git(repo, "config", "--get", "branch.rescued.hooksDaemonRescued") == sha


def test_single_branch_mode_accepts_a_rescue(lost: tuple[Path, Path, str]) -> None:
    repo, tree, sha = lost
    guard = _guard(repo, mode="single-branch")
    assert guard.handle(_bash(f"git branch rescued {sha}", tree)).decision == Decision.ALLOW
    assert guard.handle(_bash("git switch -c feat", tree)).decision == Decision.DENY


class TestACommandThatMovesHeadFirst:
    """The proof is about HEAD as it stands now; an earlier step can make it a different HEAD."""

    @pytest.mark.parametrize(
        "first",
        [
            "git checkout --detach main",
            "git switch --detach main",
            "git reset --soft main",
            "git commit --allow-empty -m x",
            "git merge --ff-only main",
            "git rebase main",
            "git cherry-pick main",
            "git pull",
        ],
    )
    def test_a_rescue_is_refused_when_an_earlier_step_moves_head(
        self, lost_head: tuple[Path, Path, str], first: str
    ) -> None:
        repo, tree, _ = lost_head
        plain = _guard(repo).handle(_bash("git switch -c feature/brand-new", tree))
        assert plain.decision == Decision.ALLOW
        result = _guard(repo).handle(_bash(f"{first} && git switch -c feature/brand-new", tree))
        assert result.decision == Decision.DENY

    def test_the_git_dash_c_form_counts_as_an_earlier_step(
        self, lost_head: tuple[Path, Path, str]
    ) -> None:
        repo, tree, _ = lost_head
        command = f"git -C {tree} checkout --detach main && git -C {tree} branch brand-new"
        assert _guard(repo).handle(_bash(command, repo)).decision == Decision.DENY

    def test_a_named_commit_is_still_a_rescue_after_head_moves(
        self, lost: tuple[Path, Path, str]
    ) -> None:
        repo, tree, sha = lost
        command = f"git checkout --detach main && git branch rescued {sha}"
        assert _guard(repo).handle(_bash(command, tree)).decision == Decision.ALLOW


class TestOneRescuePerCommit:
    def test_three_branches_from_one_commit_in_one_command_are_refused(
        self, lost: tuple[Path, Path, str]
    ) -> None:
        repo, tree, sha = lost
        command = f"git branch a {sha} && git branch b {sha} && git branch c {sha}"
        assert _guard(repo).handle(_bash(command, tree)).decision == Decision.DENY

    def test_single_branch_mode_admits_one_rescue_per_commit(
        self, lost: tuple[Path, Path, str]
    ) -> None:
        repo, tree, sha = lost
        guard = _guard(repo, mode="single-branch")
        result = guard.handle(_bash(f"git branch a {sha} && git branch b {sha}", tree))
        assert result.decision == Decision.DENY


class TestARecordThatCannotBeWritten:
    def test_the_creation_is_refused(
        self, lost: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core.branch_rescue_record import RescueRecordError
        from claude_code_hooks_daemon.handlers.pre_tool_use import branch_creation_guard

        def fail(*_args: object, **_kwargs: object) -> None:
            raise RescueRecordError("config is locked")

        monkeypatch.setattr(branch_creation_guard, "record_rescue", fail)
        repo, tree, sha = lost
        result = _guard(repo).handle(_bash(f"git branch rescued {sha}", tree))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "rescue record could not be written" in result.reason
