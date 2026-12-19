"""The stop judgement in ``branches.mode: single-branch`` (Plan 00654 Task 3.1).

The main thread's default branch is judged as ``stop_guard.include_default``
judges it: unpushed commits on it hold the stop. A daemon-made sub-agent
branch is judged as landed-or-within-TTL and is never told to push; pool
pressure does not apply. Feature-branch mode is unchanged.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_records import (
    TOUCHED_KEY,
    WORKTREE_CREATE_ROUTE,
    write_creator,
)
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck, StopJudgement, judge_stop
from tests.support.git_fixtures import age_branch_reflog, content_tree

SESSION = "sess-1"
AGENT = "agent-1"
HOUR = 3600

SINGLE = BranchesConfig.model_validate({"mode": "single-branch", "ephemeral_ttl_hours": 24})
FEATURE = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _touch(repo: Path, branch: str, agent: str = "") -> None:
    _git(repo, "config", "--add", f"branch.{branch}.{TOUCHED_KEY}", f"{SESSION}:{agent}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _judge(repo: Path, config: BranchesConfig, agent: str | None = None) -> StopJudgement:
    inventory = build_inventory(repo, config)
    return judge_stop(repo, inventory, config, session_id=SESSION, agent_id=agent)


def _checks(judgement: StopJudgement) -> set[tuple[str, StopCheck]]:
    return {(f.branch, f.check) for f in judgement.findings}


def _commands(judgement: StopJudgement) -> list[str]:
    return [command for f in judgement.findings for command in f.commands]


def _ephemeral(repo: Path, name: str, *, age_hours: float) -> None:
    _git(repo, "branch", name, "main")
    write_creator(
        repo, name, f"{SESSION}:", WORKTREE_CREATE_ROUTE, now=time.time() - age_hours * HOUR
    )
    tree = content_tree(repo, _git(repo, "rev-parse", f"{name}^{{tree}}").strip())
    sha = _git(repo, "commit-tree", tree, "-p", name, "-m", f"work on {name}").strip()
    _git(repo, "update-ref", f"refs/heads/{name}", sha)
    age_branch_reflog(repo, name)


class TestDefaultBranch:
    def test_unpushed_commits_on_the_default_hold_the_stop(self, repo: Path) -> None:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "local only")
        _touch(repo, "main")
        assert ("main", StopCheck.UNPUSHED) in _checks(_judge(repo, SINGLE))

    def test_a_pushed_default_is_clean(self, repo: Path) -> None:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "pushed")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "main")
        assert _checks(_judge(repo, SINGLE)) == set()

    def test_feature_branch_mode_does_not_judge_the_default(self, repo: Path) -> None:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "local only")
        _touch(repo, "main")
        assert ("main", StopCheck.UNPUSHED) not in _checks(_judge(repo, FEATURE))


class TestNamedBranch:
    def test_unpushed_work_is_told_to_land_not_to_push(self, repo: Path) -> None:
        """A push would make the remote branch single-branch mode exists to avoid."""
        _git(repo, "branch", "feat", "main")
        tree = content_tree(repo, _git(repo, "rev-parse", "feat^{tree}").strip())
        sha = _git(repo, "commit-tree", tree, "-p", "feat", "-m", "work").strip()
        _git(repo, "update-ref", "refs/heads/feat", sha)
        age_branch_reflog(repo, "feat")
        _touch(repo, "feat")
        judgement = _judge(repo, SINGLE)
        assert ("feat", StopCheck.UNPUSHED) in _checks(judgement)
        commands = _commands(judgement)
        assert not any("git push -u" in command for command in commands)
        assert not any(command.endswith("git push origin feat") for command in commands)
        assert any("merge --no-ff feat" in command for command in commands)
        assert any(command.endswith("git push origin main") for command in commands)


class TestEphemeralBranch:
    def test_inside_its_ttl_it_is_never_told_to_push(self, repo: Path) -> None:
        _ephemeral(repo, "agent-x", age_hours=2)
        _touch(repo, "agent-x", AGENT)
        judgement = _judge(repo, SINGLE, agent=AGENT)
        assert _checks(judgement) == set()
        assert not any("git push" in command for command in _commands(judgement))

    def test_past_its_ttl_unlanded_it_must_be_landed(self, repo: Path) -> None:
        _ephemeral(repo, "agent-x", age_hours=30)
        _touch(repo, "agent-x", AGENT)
        judgement = _judge(repo, SINGLE, agent=AGENT)
        assert _checks(judgement) == {("agent-x", StopCheck.EPHEMERAL_UNLANDED)}
        assert not any("git push" in command for command in _commands(judgement))
        assert any("merge" in command and "agent-x" in command for command in _commands(judgement))

    def test_the_coordinator_owns_its_agents_overdue_branch(self, repo: Path) -> None:
        _ephemeral(repo, "agent-x", age_hours=30)
        _touch(repo, "agent-x", AGENT)
        assert ("agent-x", StopCheck.EPHEMERAL_UNLANDED) in _checks(_judge(repo, SINGLE))

    def test_feature_branch_mode_still_asks_for_a_push(self, repo: Path) -> None:
        _ephemeral(repo, "agent-x", age_hours=2)
        _touch(repo, "agent-x", AGENT)
        judgement = _judge(repo, FEATURE, agent=AGENT)
        assert ("agent-x", StopCheck.UNPUSHED) in _checks(judgement)
