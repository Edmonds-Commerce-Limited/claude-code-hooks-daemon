"""Removing a worktree is denied while its own record is the only holder of a commit.

``git worktree remove`` deletes the worktree's HEAD, its HEAD reflog and its per-worktree refs.
Judging the current HEAD alone lets a commit only the reflog names go silently: made on a
detached HEAD, then left by checking something else out. Real throwaway repositories.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, worktree_side
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Main checkout ``repo`` and a linked worktree ``wt`` on branch ``lane``."""
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(repo))
    (repo / "base.txt").write_text("base")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "base")
    _git(repo, "worktree", "add", "-b", "lane", str(tmp_path / "wt"))
    return repo


@pytest.fixture
def wt(repo: Path) -> Path:
    return repo.parent / "wt"


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _run(handler: DestructiveGitHandler, command: str, cwd: Path) -> GatingResult | None:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    return handler.handle(hook_input) if handler.matches(hook_input) else None


def _reason_denied(handler: DestructiveGitHandler, command: str, cwd: Path) -> str:
    result = _run(handler, command, cwd)
    assert result is not None
    assert result.decision == Decision.DENY, result.reason
    assert result.rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
    return result.reason or ""


def _allowed(handler: DestructiveGitHandler, command: str, cwd: Path) -> bool:
    result = _run(handler, command, cwd)
    return result is None or result.decision != Decision.DENY


def _reflog_only_commit(wt: Path, name: str = "lost.txt") -> str:
    """A commit the worktree visited on a detached HEAD and left; its branch is unchanged."""
    _git(wt, "checkout", "-q", "--detach")
    (wt / name).write_text(name)
    _git(wt, "add", name)
    _git(wt, "commit", "-q", "-m", name)
    sha = _git(wt, "rev-parse", "HEAD")
    _git(wt, "checkout", "-q", "lane")
    return sha


def _vote_away(repo: Path, branch: str, tip: str) -> None:
    """Record the no-value removal of ``branch`` at ``tip`` in the project's ledger."""
    ledger = repo / BranchesConfig().reject.ledger_path
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        json.dumps(
            {
                "schema": 1,
                "branch": branch,
                "tip": tip,
                "default_sha": "0" * 40,
                "verdict_ids": ["v-1"],
                "reviewer_agent_ids": ["a1"],
                "reviewer_models": ["opus"],
                "reply_sha256s": ["0" * 64],
                "reasons": "superseded on main",
                "removed_at": 1.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )


_REMOVALS = ["git worktree remove {wt}", "git worktree remove --force {wt}", "rm -rf {wt}"]


class TestACommitOnlyTheReflogHolds:
    @pytest.mark.parametrize("command", _REMOVALS)
    def test_the_removal_is_denied_naming_the_commit_and_the_ways_to_keep_it(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
    ) -> None:
        sha = _reflog_only_commit(wt)
        reason = _reason_denied(handler, command.format(wt=wt), repo)
        assert sha in reason
        assert "tag --no-sign <name>" in reason
        assert "then push the tag" not in reason, "a local tag already keeps the commit"
        assert "worktree-reap --reap --whole --only wt" in reason
        assert "14 days" in reason

    @pytest.mark.parametrize("held_by", ["reflog", "head", "gone directory"])
    def test_the_printed_tag_command_saves_the_commit_where_tags_are_signed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, held_by: str
    ) -> None:
        """``tag.gpgsign`` makes a plain ``git tag <name>`` fail for want of a message."""
        _git(repo, "config", "tag.gpgsign", "true")
        sha = _reflog_only_commit(wt)
        if held_by == "head":
            _git(wt, "checkout", "-q", "--detach", sha)
        if held_by == "gone directory":
            _git(wt, "checkout", "-q", "--detach", sha)
            shutil.rmtree(wt)
        reason = _reason_denied(handler, f"git worktree remove {wt}", repo)
        printed = re.search(r"`git (-C \S+ tag [^`]+)`", reason)
        assert printed is not None, reason
        command = printed[1].replace("<name>", "kept").replace("<commit>", sha)

        _git(repo, *command.split())

        assert _git(repo, "rev-parse", "refs/tags/kept") == sha
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    @pytest.mark.parametrize("command", _REMOVALS)
    def test_the_same_commit_under_a_tag_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
    ) -> None:
        _git(wt, "tag", "kept", _reflog_only_commit(wt))
        assert _allowed(handler, command.format(wt=wt), repo)

    def test_a_commit_a_recorded_vote_covers_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _vote_away(repo, "lane", _reflog_only_commit(wt))
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_an_older_commit_the_vote_does_not_cover_is_still_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        older = _reflog_only_commit(wt, "older.txt")
        _vote_away(repo, "lane", _reflog_only_commit(wt, "newer.txt"))
        assert older in _reason_denied(handler, f"git worktree remove {wt}", repo)

    def test_a_commit_whose_change_landed_on_main_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(repo, "cherry-pick", _reflog_only_commit(wt))
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_commits_the_head_proof_found_landed_are_not_compared_again(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """One comparison per commit costs several git calls: twice spends the whole deadline."""
        sha = _reflog_only_commit(wt)
        _git(wt, "checkout", "-q", "--detach", sha)
        _git(repo, "commit", "--allow-empty", "-m", "main moves first")
        _git(repo, "cherry-pick", sha)
        compared: list[str] = []

        def compare(_repo: Path, commits: list[str], *_args: object) -> list[str]:
            compared.extend(commits)
            return []

        monkeypatch.setattr(worktree_side, "_unlanded_by_equivalence", compare)
        assert _allowed(handler, f"git worktree remove {wt}", repo)
        assert compared == []

    def test_every_worktree_of_one_command_is_judged(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        clean = repo.parent / "clean"
        _git(repo, "worktree", "add", "-b", "clean", str(clean))
        sha = _reflog_only_commit(wt)
        command = f"git worktree remove {clean} && git worktree remove {wt}"
        assert sha in _reason_denied(handler, command, repo)

    def test_an_unreadable_record_is_denied_never_allowed(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            destructive_git,
            "unique_commit_reason",
            lambda *_args, **_kwargs: "its HEAD, reflog or per-worktree refs could not be read",
        )
        reason = _reason_denied(handler, f"git worktree remove {wt}", repo)
        assert "could not be read" in reason


class TestAWorktreeWhoseDirectoryIsGone:
    def test_a_reflog_only_commit_in_its_record_is_denied_and_named(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        sha = _reflog_only_commit(wt)
        shutil.rmtree(wt)
        assert sha in _reason_denied(handler, f"git worktree remove {wt}", repo)

    def test_the_same_commit_under_a_tag_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "tag", "kept", _reflog_only_commit(wt))
        shutil.rmtree(wt)
        assert _allowed(handler, f"git worktree remove {wt}", repo)
