"""Stop judgement in single-branch mode (Plan 00654 Task 3.1)."""

from __future__ import annotations

import time
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck
from tests.unit.core.test_branch_stop_guard import (
    AGENT,
    _branch,
    _checks,
    _git,
    _judge,
    _touch,
    repo,
)

__all__ = ["repo"]

_LONG_AGO = 1_000.0


def _single() -> BranchesConfig:
    return BranchesConfig(mode="single-branch", default="main", ephemeral_ttl_hours=2)


def _ephemeral(repo: Path, name: str, *, created: float) -> None:
    _branch(repo, name)
    write_creator(repo, name, identity("sess-1", AGENT), WORKTREE_CREATE_ROUTE, now=created)


class TestMainThread:
    def test_unpushed_default_branch_is_judged(self, repo: Path) -> None:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "ahead")
        _touch(repo, "main")
        assert _checks(_judge(repo, config=_single())) == {("main", StopCheck.UNPUSHED)}

    def test_feature_branch_mode_still_skips_the_default_branch(self, repo: Path) -> None:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "ahead")
        _touch(repo, "main")
        assert _judge(repo, config=BranchesConfig(default="main")).findings == ()

    def test_a_live_ephemeral_branch_a_sub_agent_touched_is_never_pushed(self, repo: Path) -> None:
        _ephemeral(repo, "agent-live", created=time.time())
        _touch(repo, "agent-live", AGENT)
        assert _judge(repo, config=_single()).findings == ()


class TestSubAgent:
    def test_a_live_unlanded_branch_passes(self, repo: Path) -> None:
        _ephemeral(repo, "agent-live", created=time.time())
        _touch(repo, "agent-live", AGENT)
        assert _judge(repo, agent=AGENT, config=_single()).findings == ()

    def test_a_landed_branch_passes(self, repo: Path) -> None:
        _ephemeral(repo, "agent-done", created=_LONG_AGO)
        _git(repo, "merge", "-q", "--ff-only", "agent-done")
        _touch(repo, "agent-done", AGENT)
        assert _judge(repo, agent=AGENT, config=_single()).findings == ()

    def test_an_expired_unlanded_branch_is_held_with_a_landing_not_a_push(self, repo: Path) -> None:
        _ephemeral(repo, "agent-old", created=_LONG_AGO)
        _touch(repo, "agent-old", AGENT)
        judgement = _judge(repo, agent=AGENT, config=_single())
        assert _checks(judgement) == {("agent-old", StopCheck.EPHEMERAL_EXPIRED)}
        (finding,) = judgement.findings
        assert finding.advisory is False
        assert not any("push" in command for command in finding.commands)
        assert any("merge" in command and "agent-old" in command for command in finding.commands)

    def test_feature_branch_mode_still_asks_for_the_push(self, repo: Path) -> None:
        _ephemeral(repo, "agent-live", created=time.time())
        _touch(repo, "agent-live", AGENT)
        judgement = _judge(repo, agent=AGENT, config=BranchesConfig(default="main"))
        assert ("agent-live", StopCheck.UNPUSHED) in _checks(judgement)

    def test_a_hand_made_branch_is_still_asked_to_push(self, repo: Path) -> None:
        _branch(repo, "named")
        _touch(repo, "named", AGENT)
        judgement = _judge(repo, agent=AGENT, config=_single())
        assert ("named", StopCheck.UNPUSHED) in _checks(judgement)
