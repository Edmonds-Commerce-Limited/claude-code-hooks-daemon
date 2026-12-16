"""A branch created under a reserved name is ledgered as active wip (Plan 00665, 3-1).

A protected, line or exempt name is never counted by the inventory, so the creation
guard records it in the active-wip ledger with one fixed neutral reason. It then
fills ``branches.wip.cap`` like an ordinary branch. Real git and a bare origin.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_creation
from claude_code_hooks_daemon.core.active_wip import ActiveWipError, active_wip_entries
from claude_code_hooks_daemon.core.branch_creation import (
    RESERVED_NAME_REASON,
    ledger_reserved_creation,
)
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "origin", "main")
    return root


def _guard(repo: Path, **extra: Any) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=3, mode="block", creation_grace=0),
        exempt=["users/*"],
        integration_lines=["epic/*"],
        protected_names=["main", "develop", "release/*"],
        **extra,
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _decision(guard: BranchCreationGuardHandler, command: str, repo: Path) -> Decision:
    hook_input = _bash(command, repo)
    assert guard.matches(hook_input)
    return guard.handle(hook_input).decision


def test_three_reserved_names_fill_the_cap_and_the_fourth_is_refused(repo: Path) -> None:
    guard = _guard(repo)
    for name in ("develop", "users/me", "epic/big"):
        assert _decision(guard, f"git branch {name}", repo) == Decision.ALLOW
        _git(repo, "branch", name)
    entries = {entry.branch: entry for entry in active_wip_entries(repo, remote="origin")}
    assert set(entries) == {"develop", "users/me", "epic/big"}
    assert {entry.reason for entry in entries.values()} == {RESERVED_NAME_REASON}
    assert _decision(guard, "git branch ordinary", repo) == Decision.DENY


def test_an_authorised_release_is_not_ledgered(repo: Path) -> None:
    (repo / "untracked").mkdir()
    (repo / "untracked/release-state.json").write_text('{"version": "3.80.0"}')
    guard = _guard(repo)
    assert _decision(guard, "git switch -c release/3.80.0", repo) == Decision.ALLOW
    assert active_wip_entries(repo, remote="origin") == []


def test_a_release_name_is_open_work_not_a_ledger_entry(repo: Path) -> None:
    # ``release/*`` in protected_names means "kept until merged", so the inventory counts
    # the branch as ordinary open work and the ledger is not needed for it.
    guard = _guard(repo)
    assert _decision(guard, "git switch -c release/3.81.0", repo) == Decision.ALLOW
    assert active_wip_entries(repo, remote="origin") == []


def test_a_failed_ledger_write_refuses_the_creation(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise ActiveWipError("the ledger ref is locked")

    monkeypatch.setattr(branch_creation, "add_active_wip", refuse)
    guard = _guard(repo)
    hook_input = _bash("git branch develop", repo)
    assert guard.matches(hook_input)
    result = guard.handle(hook_input)
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert "the ledger write failed" in result.reason
    assert "locked" in result.reason


def test_an_ordinary_name_is_not_ledgered(repo: Path) -> None:
    assert ledger_reserved_creation(repo, _guard(repo)._branches, "feature-x") is None
    assert active_wip_entries(repo, remote="origin") == []


def test_a_local_copy_of_an_existing_remote_line_is_not_ledgered(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "main:develop")
    guard = _guard(repo)
    assert _decision(guard, "git switch -c develop --track origin/develop", repo) == Decision.ALLOW
    assert active_wip_entries(repo, remote="origin") == []
    assert ledger_reserved_creation(repo, guard._branches, "develop") is None
    assert active_wip_entries(repo, remote="origin") == []


def test_a_new_reserved_name_absent_from_the_remote_is_ledgered(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "main:develop")
    assert ledger_reserved_creation(repo, _guard(repo)._branches, "epic/new") is None
    assert [entry.branch for entry in active_wip_entries(repo, remote="origin")] == ["epic/new"]


def test_a_plain_switch_or_checkout_of_a_remote_line_is_not_a_creation() -> None:
    from claude_code_hooks_daemon.utils.git_branch_creation import created_branches

    assert created_branches("git switch develop") == []
    assert created_branches("git checkout develop") == []


def test_the_pre_tool_use_remote_read_uses_the_hook_time_timeout(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[float] = []
    real = branch_creation.read_live_remote

    def recording(directory: Path, remote: str, *, timeout: float) -> object:
        seen.append(timeout)
        return real(directory, remote, timeout=timeout)

    monkeypatch.setattr(branch_creation, "read_live_remote", recording)
    ledger_reserved_creation(repo, _guard(repo)._branches, "epic/new")
    assert seen == [Timeout.GIT_HOOK_LS_REMOTE]


def test_an_existing_reserved_name_is_not_ledgered(repo: Path) -> None:
    _git(repo, "branch", "develop")
    assert ledger_reserved_creation(repo, _guard(repo)._branches, "develop") is None
    assert active_wip_entries(repo, remote="origin") == []
