"""A7: a local copy of a remote branch is never recorded as the copier's creation."""

from __future__ import annotations

import shlex
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.post_tool_use.branch_touch_recorder import (
    BranchTouchRecorderHandler,
)
from claude_code_hooks_daemon.utils.git_branch_creation import created_branches


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _creator(repo: Path, name: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), "config", "--get-all", f"branch.{name}.hooksDaemonCreator"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.split()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    teammate = tmp_path / "teammate"
    _git(tmp_path, "clone", "-q", str(remote), str(teammate))
    _git(teammate, "config", "user.email", "m@example.com")
    _git(teammate, "config", "user.name", "m")
    _git(teammate, "switch", "-q", "-c", "foo")
    _git(teammate, "commit", "-q", "--allow-empty", "-m", "teammate")
    _git(teammate, "push", "-q", "origin", "foo")
    _git(root, "fetch", "-q", "origin")
    return root


@pytest.fixture
def handler(tmp_path: Path) -> BranchTouchRecorderHandler:
    instance = BranchTouchRecorderHandler()
    instance._untracked_override = tmp_path / "untracked"
    return instance


def _run(handler: BranchTouchRecorderHandler, repo: Path, command: str) -> None:
    """Run the real git command first (the recorder is a PostToolUse hook), then the hook."""
    words = shlex.split(command)
    assert words[0] == "git"
    _git(repo, *words[1:])
    handler.handle(
        {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(repo),
            "session_id": "s1",
            "agent_id": "a1",
        }
    )


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -q -b foo origin/foo",
        "git switch -q -c foo origin/foo",
        "git switch -q -c foo --track origin/foo",
        "git switch -q -c foo refs/remotes/origin/foo",
        "git branch foo origin/foo",
        "git worktree add -q -b foo ../wt-foo origin/foo",
        "git worktree add -q ../foo",
        "git worktree add -q ../wt/foo",
    ],
)
def test_a_copy_of_a_remote_branch_records_no_creator(
    handler: BranchTouchRecorderHandler, repo: Path, command: str
) -> None:
    _run(handler, repo, command)
    assert _creator(repo, "foo") == []


def test_a_copy_under_another_name_from_a_remote_ref_records_no_creator(
    handler: BranchTouchRecorderHandler, repo: Path
) -> None:
    _run(handler, repo, "git switch -q -c mine origin/foo")
    assert _creator(repo, "mine") == []


def test_a_new_branch_from_a_local_start_is_still_recorded(
    handler: BranchTouchRecorderHandler, repo: Path
) -> None:
    _run(handler, repo, "git switch -q -c fresh main")
    assert _creator(repo, "fresh") == ["s1:a1"]


@pytest.mark.parametrize("command", ["git switch foo", "git checkout foo"])
def test_dwim_switch_and_checkout_are_no_creation_and_record_nothing(
    handler: BranchTouchRecorderHandler, repo: Path, command: str
) -> None:
    assert created_branches(command) == []
    _run(handler, repo, command)
    assert _creator(repo, "foo") == []


@pytest.mark.parametrize(
    ("command", "start"),
    [
        ("git switch -c foo origin/foo", "origin/foo"),
        ("git switch -cfoo origin/foo", "origin/foo"),
        ("git switch --create=foo origin/foo", "origin/foo"),
        ("git checkout -b foo --track origin/foo", "origin/foo"),
        ("git branch foo origin/foo", "origin/foo"),
        ("git worktree add -b foo ../foo origin/foo", "origin/foo"),
        ("git worktree add ../foo", None),
        ("git switch -c foo", None),
    ],
)
def test_the_start_point_is_read(command: str, start: str | None) -> None:
    (creation,) = created_branches(command)
    assert creation.start_point == start


def _run_chain(handler: BranchTouchRecorderHandler, repo: Path, *commands: str) -> None:
    """Run several git commands, then the hook once on their `&&` chain (one Bash call)."""
    for command in commands:
        _git(repo, *shlex.split(command)[1:])
    handler.handle(
        {
            "tool_name": "Bash",
            "tool_input": {"command": " && ".join(commands)},
            "cwd": str(repo),
            "session_id": "s1",
            "agent_id": "a1",
        }
    )


def test_a_branch_created_and_pushed_in_one_command_is_still_recorded(
    handler: BranchTouchRecorderHandler, repo: Path
) -> None:
    _run_chain(handler, repo, "git checkout -q -b mine", "git push -q -u origin mine")
    assert _creator(repo, "mine") == ["s1:a1"]


def test_a_teammates_branch_this_clone_later_pushes_is_still_a_copy(
    handler: BranchTouchRecorderHandler, repo: Path
) -> None:
    _run_chain(handler, repo, "git checkout -q -b foo origin/foo", "git push -q origin foo")
    assert _creator(repo, "foo") == []


def test_a_name_whose_remote_ref_has_no_reflog_is_a_copy(
    handler: BranchTouchRecorderHandler, repo: Path
) -> None:
    _git(repo, "config", "core.logAllRefUpdates", "false")
    _git(repo, "reflog", "delete", "--updateref", "refs/remotes/origin/foo@{0}")
    _run(handler, repo, "git switch -q -c foo main")
    assert _creator(repo, "foo") == []


def test_a_teammates_push_from_another_worktree_of_this_clone_is_still_a_copy(
    handler: BranchTouchRecorderHandler, repo: Path, tmp_path: Path
) -> None:
    """Worktrees share one clone's remote-tracking reflog: a push there is not this agent's."""
    other = tmp_path / "other-wt"
    _git(repo, "worktree", "add", "-q", "-b", "theirs", str(other), "main")
    _git(other, "commit", "-q", "--allow-empty", "-m", "teammate work")
    _git(other, "push", "-q", "-u", "origin", "theirs")
    _git(repo, "worktree", "remove", str(other))
    _git(repo, "branch", "-q", "-D", "theirs")
    time.sleep(1.1)
    _run(handler, repo, "git worktree add -q ../theirs")
    assert _creator(repo, "theirs") == []
