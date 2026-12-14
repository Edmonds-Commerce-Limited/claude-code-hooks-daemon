"""Tests for DetachedHeadCommitGuardHandler: no authoring on a detached HEAD."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerTag, Priority
from claude_code_hooks_daemon.constants.priority import PriorityRange
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.detached_head_commit_guard import (
    DetachedHeadCommitGuardHandler,
)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "f.txt").write_text("one\n")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-q", "-m", "first")
    return root.resolve()


@pytest.fixture
def detached(repo: Path) -> Path:
    _git(repo, "checkout", "-q", "--detach")
    return repo


@pytest.fixture
def handler() -> DetachedHeadCommitGuardHandler:
    return DetachedHeadCommitGuardHandler()


class TestDetachedCommitRefused:
    @pytest.mark.parametrize(
        "command",
        ["git commit -m x", "git commit -am x", "git commit --amend --no-edit", "git commit -a"],
    )
    def test_commit_on_detached_head_is_denied(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        hook = _bash(command, detached)
        assert handler.matches(hook) is True
        result = handler.handle(hook)
        assert result.decision == Decision.DENY
        assert RuleID.GIT_COMMIT_DETACHED_HEAD in (result.reason or "")
        assert "create a branch" in (result.reason or "")
        assert "pool" in (result.reason or "")

    def test_dash_c_form_resolves_the_target_worktree(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        hook = _bash(f"git -C {detached} commit -m x", elsewhere)
        assert handler.matches(hook) is True

    def test_dash_c_to_a_branch_checkout_is_allowed_from_a_detached_cwd(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", "--detach", str(other))
        hook = _bash(f"git -C {repo} commit -m x", other)
        assert handler.matches(hook) is False

    def test_cd_then_commit(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, tmp_path: Path
    ) -> None:
        hook = _bash(f"cd {detached} && git commit -m x", tmp_path)
        assert handler.matches(hook) is True


class TestBranchCreatedBeforeTheCommit:
    @pytest.mark.parametrize(
        "command",
        [
            "git switch -c w && git commit -m x",
            "git switch --create w && git commit -m x",
            "git checkout -b w && git commit -m x",
            "git checkout -B w && git commit -am x",
            "git switch -c w && git add -A && git commit -m x",
        ],
    )
    def test_creating_and_switching_to_a_branch_first_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x && git switch -c w",
            "git switch -c w; git commit -m x",
            "git switch -c w || git commit -m x",
            "git switch w && git commit -m x",
            "git branch w && git commit -m x",
        ],
    )
    def test_anything_less_than_a_chained_branch_creation_is_still_refused(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is True

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout -fb w && git commit -m x",
            "git checkout -bf w && git commit -m x",
            "git checkout -fB w && git commit -m x",
            "git switch -fc w && git commit -m x",
            "git switch -fC w && git commit -m x",
            "git switch --cr w && git commit -m x",
            "git switch --force-c w && git commit -m x",
        ],
    )
    def test_a_combined_short_flag_that_creates_the_branch_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    def test_a_branch_made_in_another_directory_does_not_cover_this_one(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "other-wt"
        _git(detached, "worktree", "add", "-q", "-b", "side", str(other))
        command = f"git -C {other} switch -c w && git commit -m x"
        assert handler.matches(_bash(command, detached)) is True


class TestRebaseOntoABranchOperand:
    """`git rebase <upstream> <branch>` checks <branch> out first, so its commits land there."""

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main side",
            "git rebase --onto main main side",
            "git rebase -q main side",
            "git rebase --root side",
            "git rebase --ro side",
            "git rebase --root --onto main side",
            "git rebase --root -q side",
        ],
    )
    def test_a_branch_operand_naming_a_local_branch_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        _git(detached, "branch", "side")
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main",
            "git rebase main no-such-branch",
            "git rebase --onto main main",
            "git rebase --root",
            "git rebase --root no-such-branch",
            "git rebase --r side",
        ],
    )
    def test_a_rebase_with_no_local_branch_operand_is_refused(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        _git(detached, "branch", "side")
        assert handler.matches(_bash(command, detached)) is True


class TestUpdateRefNoDeref:
    def test_update_ref_head_is_refused_while_detached(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        assert handler.matches(_bash("git update-ref HEAD main", detached)) is True
        assert handler.matches(_bash("git update-ref --no-deref HEAD main", detached)) is True

    def test_update_ref_no_deref_on_an_attached_head_is_not_refused(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("git update-ref --no-deref HEAD main", repo)) is False

    def test_a_combined_delete_cluster_is_not_a_head_move(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        assert handler.matches(_bash("git update-ref -d HEAD", detached)) is False


class TestExceptions:
    @pytest.mark.parametrize(
        "marker",
        ["rebase-merge", "rebase-apply"],
    )
    def test_rebase_in_progress_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, marker: str
    ) -> None:
        (detached / ".git" / marker).mkdir()
        assert handler.matches(_bash("git commit -m x", detached)) is False

    @pytest.mark.parametrize("marker", ["CHERRY_PICK_HEAD", "REVERT_HEAD", "MERGE_HEAD"])
    def test_other_operation_in_progress_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, marker: str
    ) -> None:
        (detached / ".git" / marker).write_text("0" * 40 + "\n")
        assert handler.matches(_bash("git commit -m x", detached)) is False

    def test_marker_in_a_linked_worktree_git_dir(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path, tmp_path: Path
    ) -> None:
        linked = tmp_path / "linked"
        _git(repo, "worktree", "add", "-q", "--detach", str(linked))
        assert handler.matches(_bash("git commit -m x", linked)) is True
        git_dir = Path(_git(linked, "rev-parse", "--absolute-git-dir"))
        (git_dir / "MERGE_HEAD").write_text("0" * 40 + "\n")
        assert handler.matches(_bash("git commit -m x", linked)) is False


class TestAllowed:
    def test_commit_on_a_branch_allowed(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("git commit -m x", repo)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git status",
            "git log --oneline -3",
            "git diff HEAD",
            "git show HEAD",
            "python -m pytest -q",
            "echo 'git commit is refused'",
            "git commit-tree HEAD^{tree} -m x",
        ],
    )
    def test_read_only_use_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    def test_not_a_repository_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, tmp_path: Path
    ) -> None:
        assert handler.matches(_bash("git commit -m x", tmp_path)) is False

    def test_non_bash_tool_ignored(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        hook = {"tool_name": "Read", "tool_input": {"file_path": "x"}, "cwd": str(detached)}
        assert handler.matches(hook) is False


class TestOnlyTheCommandShapeIsJudged:
    """Text that names a git command never triggers the guard; a git command head does."""

    @pytest.mark.parametrize(
        "command",
        [
            "echo git commit",
            "git status && echo git commit",
            "ls && echo git merge",
            "git status; echo the fix is git commit later",
            "echo git rebase main",
            "printf %s git cherry-pick",
        ],
    )
    def test_unquoted_prose_after_another_command_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x",
            "git merge other",
            "git cherry-pick abc123",
            "git revert abc123",
            "git am p.mbox",
            "git pull origin main",
            "git rebase main",
            "git update-ref HEAD abc123",
            "git -C {repo} commit -m x",
            "sudo git commit -m x",
            "sudo -u root git commit -m x",
            "env X=1 git commit -m x",
            "X=1 git commit -m x",
            "command git commit -m x",
            "nice git commit -m x",
            "nice -n 5 git commit -m x",
            "timeout 30 git commit -m x",
            "nohup git commit -m x",
            "git status && git commit -m x",
            "git status; sudo git merge other",
            "echo hi | git commit -F -",
            "if true; then git commit -m x; fi",
            "bash -c 'git commit -m x'",
            "/usr/bin/git commit -m x",
            "sudo -iu root git commit -m x",
            "sudo -E git commit -m x",
            "watch git commit -m x",
            "doas git commit -m x",
            "doas -u root git commit -m x",
            "exec git commit -m x",
            "env -- git commit -m x",
            "env -i git commit -m x",
            "timeout -s KILL 5 git commit -m x",
            "nice -n5 git commit -m x",
            "time git commit -m x",
        ],
    )
    def test_a_real_git_command_head_is_still_refused(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command.replace("{repo}", str(detached)), detached)) is True


class TestNoCommitIsWritten:
    """Forms of an authoring subcommand that write no commit are not refused."""

    @pytest.mark.parametrize(
        "command",
        [
            "git commit --dry-run",
            "git commit --dry-run -m x",
            "git commit --dry-run -a",
            "git commit -a --dry-run",
            "git commit -n --dry-run",
            "git pull --help",
            "git pull -h",
            "git rebase --help",
            "git rebase -h",
            "git cherry-pick --help",
            "git cherry-pick -h",
            "git merge --help",
            "git commit --help",
        ],
    )
    def test_dry_run_and_help_are_allowed_on_a_detached_head(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -n -m x",
            "git commit -m --help",
            "git commit -m -h",
            "git commit -F --help",
            "git commit -am --dry-run",
            "git commit -am -h",
            "git commit -aF --help",
        ],
    )
    def test_a_message_value_that_looks_like_the_flag_does_not_exempt(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is True


class TestAcceptanceTests:
    def test_the_deny_acceptance_test_really_is_refused_after_its_setup(
        self, handler: DetachedHeadCommitGuardHandler, tmp_path: Path
    ) -> None:
        denying = [
            test
            for test in handler.get_acceptance_tests()
            if test.expected_decision == Decision.DENY
        ]
        assert len(denying) == 1
        test = denying[0]
        for setup in test.setup_commands:
            subprocess.run(["bash", "-c", setup], cwd=tmp_path, check=True, capture_output=True)

        hook = _bash(test.command, tmp_path)
        assert handler.matches(hook) is True
        reason = handler.handle(hook).reason or ""
        assert all(re.search(pattern, reason) for pattern in test.expected_message_patterns)


class TestShape:
    def test_priority_is_in_the_safety_band_after_destructive_git(self) -> None:
        assert (
            PriorityRange.SAFETY_MIN
            <= Priority.DETACHED_HEAD_COMMIT_GUARD
            <= PriorityRange.SAFETY_MAX
        )
        assert Priority.DESTRUCTIVE_GIT < Priority.DETACHED_HEAD_COMMIT_GUARD

    def test_blocking_terminal_default_on(self, handler: DetachedHeadCommitGuardHandler) -> None:
        assert handler.terminal is True
        assert handler.get_default_enabled() is True
        assert HandlerTag.BLOCKING in handler.tags
        assert isinstance(handler.priority, int)
        assert Priority.DETACHED_HEAD_COMMIT_GUARD == handler.priority

    def test_rule_and_guidance(self, handler: DetachedHeadCommitGuardHandler) -> None:
        assert [r.rule_id for r in handler.get_rules()] == [RuleID.GIT_COMMIT_DETACHED_HEAD]
        assert RuleID.GIT_COMMIT_DETACHED_HEAD == "R-GIT-COMMIT-DETACHED-HEAD"
        assert "detached" in (handler.get_claude_md() or "")
        assert handler.get_acceptance_tests()
