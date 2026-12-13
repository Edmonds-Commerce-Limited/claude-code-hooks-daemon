"""Tests for the branch creator/touch recorder (Plan 00558 Task 4.2 part B)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_records import touched_branches
from claude_code_hooks_daemon.handlers.post_tool_use.branch_touch_recorder import (
    BranchTouchRecorderHandler,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _config(repo: Path, key: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), "config", "--get-all", key],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.split()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


@pytest.fixture
def handler(tmp_path: Path) -> BranchTouchRecorderHandler:
    instance = BranchTouchRecorderHandler()
    instance._untracked_override = tmp_path / "untracked"
    return instance


def _bash(repo: Path, command: str, agent: str | None = "a1") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(repo),
        "session_id": "s1",
    }
    if agent:
        payload["agent_id"] = agent
    return payload


class TestAgentWorktreeBranch:
    """F2: Claude Code's own isolation branch gets a creator record on the agent's first write."""

    def test_an_agent_write_records_it_as_creator(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "agent-ab12cd34ef56")
        payload = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(repo / "x.py")},
            "cwd": str(repo),
            "session_id": "s1",
            "agent_id": "ab12cd34ef56",
        }
        handler.handle(payload)
        assert _config(repo, "branch.agent-ab12cd34ef56.hooksDaemonCreator") == ["s1:ab12cd34ef56"]
        assert _config(repo, "branch.agent-ab12cd34ef56.hooksDaemonRoute") == ["agent_worktree"]


class TestRegistration:
    def test_identity(self, handler: BranchTouchRecorderHandler) -> None:
        assert handler.handler_id == HandlerID.BRANCH_TOUCH_RECORDER
        assert handler.priority == Priority.BRANCH_TOUCH_RECORDER
        assert handler.terminal is False


class TestMatches:
    def test_creation_and_touch_commands_match(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash(repo, "git switch -c feat"))
        assert handler.matches(_bash(repo, "git commit -m x"))

    def test_read_only_git_does_not_match(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        assert not handler.matches(_bash(repo, "git status"))
        assert not handler.matches(_bash(repo, "ls"))

    def test_file_writes_match_and_reads_do_not(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        for tool in ("Write", "Edit"):
            assert handler.matches({"tool_name": tool, "tool_input": {"file_path": "/x/y"}})
        assert handler.matches({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "/n"}})
        assert not handler.matches({"tool_name": "Read", "tool_input": {"file_path": "/x"}})


class TestRecords:
    def test_bash_creation_records_creator_and_route(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "feat")
        result = handler.handle(_bash(repo, "git switch -c feat"))
        assert result.decision == Decision.ALLOW
        assert _config(repo, "branch.feat.hooksDaemonCreator") == ["s1:a1"]
        assert _config(repo, "branch.feat.hooksDaemonRoute") == ["switch"]
        assert touched_branches(repo, "s1", "a1") == ["feat"]

    def test_setup_worktree_script_records_creator_and_route_in_the_scripts_repository(
        self, handler: BranchTouchRecorderHandler, repo: Path, tmp_path: Path
    ) -> None:
        _git(repo, "branch", "worktree-x")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        command = f"{repo}/scripts/setup_worktree.sh worktree-x"
        result = handler.handle(_bash(elsewhere, command))
        assert result.decision == Decision.ALLOW
        assert _config(repo, "branch.worktree-x.hooksDaemonCreator") == ["s1:a1"]
        assert _config(repo, "branch.worktree-x.hooksDaemonRoute") == ["setup-worktree"]

    def test_failed_creation_records_nothing(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        handler.handle(_bash(repo, "git switch -c never-made"))
        assert _config(repo, "branch.never-made.hooksDaemonCreator") == []

    def test_commit_touches_the_checked_out_branch(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        handler.handle(_bash(repo, "git commit --allow-empty -m x", agent=None))
        assert touched_branches(repo, "s1", None) == ["main"]

    def test_git_dash_c_names_the_directory(
        self, handler: BranchTouchRecorderHandler, repo: Path, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        handler.handle(_bash(elsewhere, f"git -C {repo} commit --allow-empty -m x"))
        assert touched_branches(repo, "s1", "a1") == ["main"]

    def test_edit_touches_the_files_branch(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        hook_input = {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(repo / "pkg" / "new.py")},
            "session_id": "s1",
            "agent_id": "a2",
        }
        assert handler.handle(hook_input).decision == Decision.ALLOW
        assert touched_branches(repo, "s1", "a2") == ["main"]

    def test_write_of_a_git_ignored_file_is_not_a_touch(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        # Issue 379: a read-only sub-agent writing one scratch file must not become an
        # author of the main checkout's branch; an ignored file is no part of the branch.
        (repo / ".git" / "info" / "exclude").write_text("untracked/\n")
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(repo / "untracked" / "scratch" / "note.txt")},
            "session_id": "s1",
            "agent_id": "a3",
        }
        assert handler.handle(hook_input).decision == Decision.ALLOW
        assert touched_branches(repo, "s1", "a3") == []

    def test_detached_head_and_no_repo_record_nothing(
        self, handler: BranchTouchRecorderHandler, repo: Path, tmp_path: Path
    ) -> None:
        _git(repo, "switch", "-q", "--detach")
        handler.handle(_bash(repo, "git commit --allow-empty -m x"))
        assert touched_branches(repo, "s1", "a1") == []
        outside = {"tool_name": "Write", "tool_input": {"file_path": "/"}, "session_id": "s1"}
        assert handler.handle(outside).decision == Decision.ALLOW

    def test_no_session_records_nothing(
        self, handler: BranchTouchRecorderHandler, repo: Path
    ) -> None:
        payload = _bash(repo, "git commit --allow-empty -m x")
        del payload["session_id"]
        assert handler.handle(payload).decision == Decision.ALLOW
        assert _config(repo, "branch.main.hooksDaemonTouchedBy") == []


@pytest.fixture
def remote(repo: Path, tmp_path: Path) -> Path:
    """A bare remote with a teammate's branch foo, fetched into the repo."""
    bare = tmp_path / "remote.git"
    _git(repo, "init", "-q", "--bare", str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-q", "origin", "main")
    mate = tmp_path / "mate"
    _git(repo, "clone", "-q", str(bare), str(mate))
    _git(mate, "config", "user.email", "m@example.com")
    _git(mate, "config", "user.name", "m")
    _git(mate, "switch", "-q", "-c", "foo")
    _git(mate, "commit", "-q", "--allow-empty", "-m", "mate work")
    _git(mate, "push", "-q", "origin", "foo")
    _git(repo, "fetch", "-q", "origin")
    return bare


def _created(repo: Path, name: str) -> list[str]:
    return _config(repo, f"branch.{name}.hooksDaemonCreator")


class TestRenameOntoRemoteName:
    """A rename or copy carries the creator record onto the target (Plan 00665 A7)."""

    @pytest.mark.parametrize("flags", ["-m", "-M", "-c", "-C", "--move", "--copy", "-mf"])
    def test_target_a_teammate_holds_loses_the_record(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path, flags: str
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        assert _created(repo, "mine") == ["s1:a1"]
        _git(repo, "branch", flags.replace("-mf", "-M"), "mine", "foo")
        handler.handle(_bash(repo, f"git branch {flags} mine foo"))
        assert _created(repo, "foo") == []
        assert _config(repo, "branch.foo.hooksDaemonRoute") == []
        assert _config(repo, "branch.foo.hooksDaemonCreated") == []

    def test_one_argument_form_renames_the_current_branch(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        _git(repo, "branch", "-m", "foo")
        handler.handle(_bash(repo, "git branch -m foo"))
        assert _created(repo, "foo") == []

    def test_fresh_name_keeps_the_record(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        _git(repo, "branch", "-m", "mine", "fresh")
        handler.handle(_bash(repo, "git branch -m mine fresh"))
        assert _created(repo, "fresh") == ["s1:a1"]

    def test_teammate_push_from_a_worktree_of_the_same_clone_clears_the_record(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path, tmp_path: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        mate = tmp_path / "mate-worktree"
        _git(repo, "worktree", "add", "-q", "-b", "bar", str(mate), "main")
        _git(mate, "commit", "-q", "--allow-empty", "-m", "mate work")
        _git(mate, "push", "-q", "origin", "bar")
        _git(repo, "worktree", "remove", "--force", str(mate))
        _git(repo, "branch", "-D", "bar")
        _git(repo, "branch", "-m", "mine", "bar")
        handler.handle(_bash(repo, "git branch -m mine bar"))
        assert _created(repo, "bar") == []

    def test_own_push_before_the_rename_also_clears_the_record(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        _git(repo, "push", "-q", "origin", "mine:own")
        _git(repo, "branch", "-m", "mine", "own")
        handler.handle(_bash(repo, "git branch -m mine own"))
        assert _created(repo, "own") == []

    def test_failed_rename_clears_nothing(
        self, handler: BranchTouchRecorderHandler, repo: Path, remote: Path
    ) -> None:
        _git(repo, "switch", "-q", "-c", "mine")
        handler.handle(_bash(repo, "git switch -c mine"))
        handler.handle(_bash(repo, "git branch -m mine foo"))
        assert _created(repo, "mine") == ["s1:a1"]

    def test_rename_command_matches(self, handler: BranchTouchRecorderHandler, repo: Path) -> None:
        assert handler.matches(_bash(repo, "git branch -m mine foo"))


class TestDocs:
    def test_guidance_and_acceptance(self, handler: BranchTouchRecorderHandler) -> None:
        assert "hooksDaemonTouchedBy" in (handler.get_claude_md() or "")
        assert handler.get_acceptance_tests()
