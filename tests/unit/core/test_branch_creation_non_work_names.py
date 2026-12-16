"""Only the default branch is a free name to create; every other name counts toward the cap.

`git branch -f main main` in a checkout with no local `main` (a CI pull-request
checkout is detached) creates `refs/heads/main`: denying it blocked the
playbook's own probe whenever the repository sat at the cap. An exempt, line,
bot-owned or protected name an agent creates is counted like any other (a release
authorisation, applied by the creation guard, is the one exemption).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import creation_verdict


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo_at_cap(tmp_path: Path, cap: int) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "f").write_text("x", encoding="utf-8")
    _git(repo, "add", "f")
    _git(repo, "commit", "-q", "-m", "init")
    for index in range(cap):
        _git(repo, "checkout", "-q", "-b", f"work-{index}")
        (repo / f"w{index}").write_text(str(index), encoding="utf-8")
        _git(repo, "add", f"w{index}")
        _git(repo, "commit", "-q", "-m", f"w{index}")
    _git(repo, "checkout", "-q", "--detach")
    _git(repo, "branch", "-D", "main")
    return repo


def _config(cap: int) -> BranchesConfig:
    return BranchesConfig.model_validate(
        {"wip": {"cap": cap, "creation_grace": 0}, "default": "main"}
    )


def test_creating_the_default_branch_at_the_cap_is_allowed(tmp_path: Path) -> None:
    repo = _repo_at_cap(tmp_path, cap=2)
    verdict = creation_verdict(repo, _config(2), "main")
    assert verdict.decision == "allow", verdict


def test_a_work_branch_at_the_cap_is_still_denied(tmp_path: Path) -> None:
    repo = _repo_at_cap(tmp_path, cap=2)
    verdict = creation_verdict(repo, _config(2), "feature-x")
    assert verdict.decision == "deny", verdict


@pytest.mark.parametrize(
    "extra, name",
    [
        ({"exempt": ["users/*"]}, "users/me"),
        ({"integration_lines": ["epic/*"]}, "epic/big"),
        ({"bot_owned": ["dependabot/*"]}, "dependabot/npm"),
        ({}, "develop"),
        ({}, "trunk"),
    ],
)
def test_a_never_work_name_an_agent_creates_at_the_cap_is_denied(
    tmp_path: Path, extra: dict[str, list[str]], name: str
) -> None:
    """Creating an exempt, line, bot-owned or protected name is counted, not a free pass."""
    repo = _repo_at_cap(tmp_path, cap=2)
    config = BranchesConfig.model_validate(
        {"wip": {"cap": 2, "creation_grace": 0}, "default": "main", **extra}
    )
    assert creation_verdict(repo, config, name).decision == "deny"
