"""At the full cap a branch that joins a stack is made, since the count stays (GitHub #1169)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core import Decision, GatingResult, branch_creation
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

_CAP = 10


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _branch(repo: Path, name: str, start: str) -> None:
    """``name`` with one commit of its own on ``start``."""
    tree = _git(repo, "rev-parse", "main^{tree}")
    sha = _git(repo, "commit-tree", tree, "-p", start, "-m", name)
    _git(repo, "update-ref", f"refs/heads/{name}", sha)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Ten open branches ``w0`` to ``w9``, each its own stream: the cap is full."""
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    for index in range(_CAP):
        _branch(root, f"w{index}", "main")
    return root


def _config() -> BranchesConfig:
    return BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=_CAP, mode="block", creation_grace=0, stack_max_depth=2),
        duplicates=BranchDuplicatesConfig(mode="off"),
    )


def _judge(repo: Path, command: str) -> GatingResult:
    guard = BranchCreationGuardHandler()
    guard._branches = _config()
    guard._project_root_override = repo
    return guard.handle({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)})


def _open(repo: Path) -> int:
    return branch_creation.read_pools(repo, _config()).counts[Pool.OPEN]


@pytest.mark.parametrize(
    "command",
    [
        "git switch -c next w0",
        "git checkout -b next w0",
        "git branch next w0",
        "git worktree add -b next ../wt w0",
        "git fetch -q . && git switch -c next w0",
    ],
)
def test_a_branch_on_a_counted_one_is_made_at_the_cap(repo: Path, command: str) -> None:
    result = _judge(repo, command)
    assert result.decision == Decision.ALLOW
    assert "joins the stack of `w0`" in "\n".join(result.context)


def test_the_count_stays_once_it_has_a_commit(repo: Path) -> None:
    assert _open(repo) == _CAP
    _branch(repo, "next", "w0")
    assert _open(repo) == _CAP


def test_the_checked_out_branch_is_the_start_when_none_is_named(repo: Path) -> None:
    _git(repo, "switch", "-q", "w3")
    assert _judge(repo, "git switch -c next").decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "git switch -c next",
        "git switch -c next main",
        "git switch --orphan next",
        "git switch -c next no-such-start",
        "git switch -q w0 && git switch -c next",
        'git switch -c next "$START"',
    ],
)
def test_a_branch_that_joins_no_stack_is_refused(repo: Path, command: str) -> None:
    result = _judge(repo, command)
    assert result.decision == Decision.DENY
    reason = result.reason or ""
    assert f"Open work branches: {_CAP} (cap {_CAP};" in reason
    assert "cut from the tip of one open branch" in reason
    assert "Valid routes" in reason


def test_one_that_makes_the_stack_three_deep_is_refused(repo: Path) -> None:
    _branch(repo, "second", "w0")
    assert _judge(repo, "git switch -c third second").decision == Decision.DENY


def test_one_beside_the_dependent_branch_is_refused(repo: Path) -> None:
    _branch(repo, "second", "w0")
    assert _judge(repo, "git switch -c other w0").decision == Decision.DENY


def test_one_from_below_the_tip_is_refused(repo: Path) -> None:
    _git(repo, "update-ref", "refs/heads/low", _git(repo, "rev-parse", "w0"))
    _branch(repo, "w0", "w0")
    _git(repo, "update-ref", "-d", "refs/heads/low")
    assert _judge(repo, "git switch -c next w0~1").decision == Decision.DENY


def test_a_second_branch_from_the_same_tip_is_refused(repo: Path) -> None:
    """The first still has its parent's tip, so the two are a fork in the making."""
    _git(repo, "branch", "first", "w0")
    assert _judge(repo, "git branch second w0").decision == Decision.DENY
    assert _judge(repo, "git branch second first").decision == Decision.DENY


@pytest.mark.parametrize("second", ["w0", "w1", "first"])
def test_one_command_makes_one_such_branch(repo: Path, second: str) -> None:
    command = f"git branch first w0 && git branch second {second}"
    assert _judge(repo, command).decision == Decision.DENY


def test_a_branch_on_a_parked_or_unknown_commit_is_refused(repo: Path) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}")
    loose = _git(repo, "commit-tree", tree, "-p", "main", "-m", "loose")
    assert _judge(repo, f"git switch -c next {loose}").decision == Decision.DENY


def test_a_pushed_copy_of_the_parent_is_the_same_branch(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/w0", _git(repo, "rev-parse", "w0"))
    assert _judge(repo, "git switch -c next w0").decision == Decision.ALLOW
