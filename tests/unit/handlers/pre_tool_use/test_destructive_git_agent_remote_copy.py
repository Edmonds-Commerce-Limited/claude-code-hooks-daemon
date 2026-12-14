"""destructive_git refuses a local delete of an unmerged agent branch with a remote copy.

Plan 00665 A3: deleting only the local copy leaves the remote copy with no record, so
`git branch -d/-D` of such a branch is denied naming the no-value vote. Merged branches and
non-agent branches are unaffected. Real throwaway repositories and a real bare remote.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)
AGENT = "agent-abc123-x1"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", name)


def _push_branch(repo: Path, name: str, *, merge: bool = False) -> None:
    _git(repo, "checkout", "-b", name)
    _commit(repo, name)
    _git(repo, "push", "origin", name)
    _git(repo, "checkout", "main")
    if merge:
        _git(repo, "merge", "--no-ff", "-m", f"merge {name}", name)
        _git(repo, "push", "origin", "main")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "work"
    _git(tmp_path, "init", "-b", "main", str(repo))
    _git(repo, "remote", "add", "origin", str(remote))
    _commit(repo, "base")
    _git(repo, "push", "-u", "origin", "main")
    return repo


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _handle(handler: DestructiveGitHandler, command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize("flag", ["-d", "-D", "--delete", "-d -f"])
def test_unmerged_pushed_agent_branch_is_denied_naming_the_vote(
    handler: DestructiveGitHandler, work: Path, flag: str
) -> None:
    _push_branch(work, AGENT)
    decision, reason = _handle(handler, f"git branch {flag} {AGENT}", work)
    assert decision == Decision.DENY
    assert f"branch-reject request {AGENT}" in reason
    assert "R-GIT-BRANCH-FORCE-DELETE" in reason


@pytest.mark.parametrize("flag", ["-d", "-D"])
def test_merged_agent_branch_is_allowed(
    handler: DestructiveGitHandler, work: Path, flag: str
) -> None:
    _push_branch(work, AGENT, merge=True)
    decision, _ = _handle(handler, f"git branch {flag} {AGENT}", work)
    assert decision == Decision.ALLOW


def test_non_agent_branch_plain_delete_is_allowed(
    handler: DestructiveGitHandler, work: Path
) -> None:
    _push_branch(work, "feature-x")
    decision, _ = _handle(handler, "git branch -d feature-x", work)
    assert decision == Decision.ALLOW


def test_agent_branch_without_a_remote_copy_is_allowed_by_this_rule(
    handler: DestructiveGitHandler, work: Path
) -> None:
    _git(work, "checkout", "-b", AGENT)
    _commit(work, "local-only")
    _git(work, "checkout", "main")
    decision, reason = _handle(handler, f"git branch -d {AGENT}", work)
    assert "has a remote copy" not in reason
    assert decision == Decision.ALLOW


def test_plain_delete_with_an_unknown_flag_is_not_judged(
    handler: DestructiveGitHandler, work: Path
) -> None:
    _push_branch(work, AGENT)
    decision, _ = _handle(handler, f"git branch -d -r origin/{AGENT}", work)
    assert decision == Decision.ALLOW


def test_unreadable_creator_record_refuses(
    handler: DestructiveGitHandler, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.core import branch_records

    _push_branch(work, "feature-x")

    def unreadable(repo: Path, name: str, *, timeout: float = 5.0) -> bool:
        raise RuntimeError("config unreadable")

    monkeypatch.setattr(branch_records, "has_creator_record", unreadable)
    decision, reason = _handle(handler, "git branch -d feature-x", work)
    assert decision == Decision.DENY
    assert "branch-reject request feature-x" in reason


def _handle_without_cwd(handler: DestructiveGitHandler, command: str) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


def test_non_agent_plain_delete_without_a_cwd_keeps_its_old_verdict(
    handler: DestructiveGitHandler,
) -> None:
    decision, _ = _handle_without_cwd(handler, "git branch -d merged-feature")
    assert decision == Decision.ALLOW


def test_agent_named_plain_delete_without_a_cwd_is_still_refused(
    handler: DestructiveGitHandler,
) -> None:
    decision, _ = _handle_without_cwd(handler, f"git branch -d {AGENT}")
    assert decision == Decision.DENY


def test_plain_delete_deny_has_its_own_accurate_text(
    handler: DestructiveGitHandler, work: Path
) -> None:
    _push_branch(work, AGENT)
    decision, reason = _handle(handler, f"git branch -d {AGENT}", work)
    assert decision == Decision.DENY
    assert "R-GIT-BRANCH-FORCE-DELETE" in reason
    assert f"branch-reject request {AGENT} --reasons '<why it holds no value>'" in reason
    assert "remote copy" in reason
    for wrong in ("no remote holds", "merge-checked delete", "nothing that survives"):
        assert wrong not in reason


def test_agent_status_is_read_before_any_merge_read(
    handler: DestructiveGitHandler, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git

    _push_branch(work, "feature-x")

    def forbidden(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("merge state read for a non-agent branch")

    # The default branch is read now for the keep rules; the merge proof still is not.
    monkeypatch.setattr(
        destructive_git._ForceRemovalJudge, "_merged_into_protected_line", forbidden
    )
    decision, _ = _handle(handler, "git branch -d feature-x", work)
    assert decision == Decision.ALLOW
