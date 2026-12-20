"""A main-session branch is not an agent branch, and a sub-agent's touch does not claim it (#1005).

The touch recorder writes a creator record for every branch the main thread makes
(``<session>:``, the agent part empty). Only a creator naming a sub-agent
(``<session>:<agent>``), or the harness's ``agent-`` name, makes an agent branch. A
sub-agent touching a main-thread branch rebinds its creator only on the route the rebind
exists for: a WorktreeCreate isolation worktree, made in the main context for the agent.

Real git; nothing outside ``tmp_path`` is touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_records import (
    CREATOR_KEY,
    WORKTREE_CREATE_ROUTE,
    agent_creator,
    is_agent_branch,
    record_touch,
    write_creator,
)
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch
from claude_code_hooks_daemon.utils.git_branch_creation import ROUTE_SWITCH
from tests.unit.core.test_branch_records import _git, _values, repo, untracked
from tests.unit.daemon.test_cli_delete_branch_own_copy_agent import (
    _branch_list,
    _delete_args,
    clone,
)

_ = (clone, repo, untracked)


class TestWhoMakesAnAgentBranch:
    def test_a_main_thread_creator_is_not_an_agent_branch(self, repo: Path) -> None:
        _git(repo, "branch", "feat")
        write_creator(repo, "feat", "s1:", ROUTE_SWITCH, now=1)
        assert agent_creator(repo, "feat") is None
        assert is_agent_branch(repo, "feat") is False

    def test_a_sub_agent_creator_is_an_agent_branch(self, repo: Path) -> None:
        _git(repo, "branch", "feat")
        write_creator(repo, "feat", "s1:a7", ROUTE_SWITCH, now=1)
        assert agent_creator(repo, "feat") == "s1:a7"
        assert is_agent_branch(repo, "feat") is True

    def test_an_unrecognised_creator_value_counts_as_an_agent(self, repo: Path) -> None:
        """Only ``<session>:`` (agent part empty) is a main creator; anything else fails closed."""
        _git(repo, "branch", "feat")
        write_creator(repo, "feat", "legacy-identity", ROUTE_SWITCH, now=1)
        assert agent_creator(repo, "feat") == "legacy-identity"
        assert is_agent_branch(repo, "feat") is True

    def test_an_unrecorded_branch_is_not_an_agent_branch(self, repo: Path) -> None:
        _git(repo, "branch", "feat")
        assert is_agent_branch(repo, "feat") is False


class TestATouchDoesNotClaimAMainBranch:
    def test_a_sub_agent_touch_keeps_a_main_switch_creator(
        self, repo: Path, untracked: Path
    ) -> None:
        _git(repo, "branch", "feat")
        write_creator(repo, "feat", "s1:", ROUTE_SWITCH, now=1)
        record_touch(repo, "feat", session_id="s1", agent_id="a7", untracked=untracked)
        assert _values(repo, "feat", CREATOR_KEY) == ["s1:"]
        assert is_agent_branch(repo, "feat") is False

    def test_a_worktree_create_branch_is_still_rebound_to_its_agent(
        self, repo: Path, untracked: Path
    ) -> None:
        _git(repo, "branch", "w")
        write_creator(repo, "w", "s1:", WORKTREE_CREATE_ROUTE, now=1)
        record_touch(repo, "w", session_id="s1", agent_id="a7", untracked=untracked)
        assert _values(repo, "w", CREATOR_KEY) == ["s1:a7"]


def test_delete_branch_deletes_a_main_session_branch_at_its_own_copy(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The issue's shape end to end: a main-session branch at its own remote copy goes."""
    assert write_creator(clone, "wip", "s1:", ROUTE_SWITCH)
    assert cmd_delete_branch(_delete_args(clone, "wip")) == 0
    assert "own remote copy origin/wip" in capsys.readouterr().out
    assert not _branch_list(clone, "wip")
