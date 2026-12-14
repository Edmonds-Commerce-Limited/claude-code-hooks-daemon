"""destructive_git does not run a typed local branch delete: it names `delete-branch`.

Git would delete whatever the branch holds when the command runs, after any earlier
check, and plain `-d` trusts a stale upstream or an unpushed HEAD. Every typed form is
refused with the exact command to run. A delete of a remote-tracking ref (`-dr`) is
judged as before. Real throwaway repositories.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
    names_a_deletion,
)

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
    return result.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with a merged branch ``merged-one`` and a remote-tracking ref."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    _git(tmp_path, "init", "-b", "main", str(work))
    _git(work, "remote", "add", "origin", str(remote))
    (work / "base").write_text("base")
    _git(work, "add", "base")
    _git(work, "commit", "-m", "base")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "branch", "merged-one")
    _git(work, "branch", "merged-two")
    _git(work, "push", "origin", "merged-one")
    _git(work, "fetch", "origin")
    return work


def _result(command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = DestructiveGitHandler()
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "git branch -D merged-one",
        "git branch -d merged-one",
        "git branch --delete merged-one",
        "git branch -d --force merged-one",
        "git branch --delete --force merged-one",
        "git branch -fd merged-one",
        "git --no-pager branch -D merged-one",
        "git update-ref -d refs/heads/merged-one",
        "git update-ref -d refs/heads/merged-one 0000000000000000000000000000000000000000",
    ],
)
def test_each_typed_form_is_denied_with_the_exact_route(repo: Path, command: str) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-one" in reason


@pytest.mark.parametrize(
    "command",
    [
        "git branch --d merged-one",
        "git branch --de merged-one",
        "git branch --d --forc merged-one",
        "git branch --delete --forc merged-one",
        "git branch --de -f merged-one",
    ],
)
def test_any_unique_prefix_of_a_long_option_is_read_as_git_reads_it(
    repo: Path, command: str
) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-one" in reason


@pytest.mark.parametrize(
    ("command", "names_a_delete"),
    [
        ("git branch --d --forc merged-one", True),
        ("git update-ref -d refs/heads/merged-one", True),
        ("git update-ref -d heads/merged-one", False),
        ("git update-ref -d merged-one", False),
    ],
)
def test_update_ref_names_a_branch_only_by_its_full_ref(command: str, names_a_delete: bool) -> None:
    """`update-ref` does not expand `heads/x`: that is a file in the git dir, no branch."""
    assert names_a_deletion(command) is names_a_delete


def test_dash_c_form_is_denied(repo: Path) -> None:
    decision, reason = _result(f"git -C {repo} branch -d merged-one", repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-one" in reason


def test_several_names_each_get_their_command(repo: Path) -> None:
    decision, reason = _result("git branch -d merged-one merged-two", repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-one" in reason
    assert "delete-branch merged-two" in reason


def test_a_commit_then_force_delete_compound_is_denied(repo: Path) -> None:
    command = (
        "git switch merged-two && git commit --allow-empty -m wip && git switch main "
        "&& git branch -D merged-two"
    )
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-two" in reason


def test_a_remote_tracking_delete_is_judged_as_before(repo: Path) -> None:
    decision, _ = _result("git branch -dr origin/merged-one", repo)
    assert decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "git branch -dv merged-one",
        "git branch -d --no-color merged-one",
        "git branch --delete -l merged-one",
        "git branch -vd merged-one",
    ],
)
def test_a_delete_with_an_unknown_flag_is_still_denied_with_the_names(
    repo: Path, command: str
) -> None:
    decision, reason = _result(command, repo)
    assert decision == Decision.DENY
    assert "delete-branch merged-one" in reason


@pytest.mark.parametrize(
    "command",
    [
        "git branch -dr origin/merged-one",
        "git branch -rd origin/merged-one",
        "git branch --delete --remotes origin/merged-one",
    ],
)
def test_every_remote_tracking_spelling_is_still_allowed(repo: Path, command: str) -> None:
    decision, _ = _result(command, repo)
    assert decision == Decision.ALLOW


def test_the_denial_says_a_checked_out_branch_must_be_switched_away_first(repo: Path) -> None:
    _, reason = _result("git branch -d merged-one", repo)
    assert "detaches" not in reason
    assert "switched away from" in reason


def test_the_denial_is_not_a_wording_about_remotes(repo: Path) -> None:
    _, reason = _result("git branch -D merged-one", repo)
    assert "typed local branch delete" in reason
