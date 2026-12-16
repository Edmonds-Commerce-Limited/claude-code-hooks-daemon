"""Over the open cap, starting new work is refused (Plan 00656 R3).

Only a new Agent/Task dispatch and a new plan (``mkplan.bash``) are judged here;
every other tool call passes, and under the cap nothing is refused.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.support.ladder_repo import add_open_branches, init_repo

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

CONFIG = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=2, count_remote=False))
DISPATCH: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Agent",
    "tool_input": {"prompt": "do work", "subagent_type": "general-purpose"},
}
NEW_PLAN: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Bash",
    "tool_input": {"command": 'CLAUDE/Plan/mkplan.bash "new-thing"'},
}
JOURNAL: dict[str, Any] = {
    "session_id": "s1",
    "tool_name": "Bash",
    "tool_input": {"command": "CLAUDE/Plan/mkplan.bash --journal 00656 note"},
}
OTHER: dict[str, Any] = {"session_id": "s1", "tool_name": "Read", "tool_input": {"file_path": "/x"}}


def _handler(tmp_path: Path, open_count: int) -> BranchCreationGuardHandler:
    root = init_repo(tmp_path)
    add_open_branches(root, open_count)
    handler = BranchCreationGuardHandler()
    handler._branches = CONFIG
    handler._project_root_override = root
    return handler


def _with_cwd(hook_input: dict[str, Any], handler: BranchCreationGuardHandler) -> dict[str, Any]:
    return {**hook_input, "cwd": str(handler._project_root_override)}


class TestNewWorkOverTheCap:
    def test_a_dispatch_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert "new work" in (result.reason or "")

    def test_a_new_plan_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(NEW_PLAN, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_at_the_cap_a_dispatch_passes(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 10)
        hook_input = _with_cwd(DISPATCH, handler)
        assert not handler.matches(hook_input) or (
            handler.handle(hook_input).decision == Decision.ALLOW
        )

    def test_a_read_only_dispatch_over_the_cap_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(
            {**DISPATCH, "tool_input": {"prompt": "look", "subagent_type": "claude-code-guide"}},
            handler,
        )
        assert handler.matches(hook_input) is False

    def test_an_isolated_read_only_dispatch_over_the_cap_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        tool_input = {"prompt": "x", "subagent_type": "Explore", "isolation": "worktree"}
        hook_input = _with_cwd({**DISPATCH, "tool_input": tool_input}, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_a_journal_entry_is_not_new_work(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert handler.matches(_with_cwd(JOURNAL, handler)) is False

    def test_any_other_tool_call_is_not_judged(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        assert handler.matches(_with_cwd(OTHER, handler)) is False


def _define_agent(handler: BranchCreationGuardHandler, name: str, tools: str) -> None:
    root = handler._project_root_override
    assert root is not None
    folder = root / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(f"---\nname: {name}\ntools: {tools}\n---\nbody\n")


def _dispatch_of(
    handler: BranchCreationGuardHandler, kind: str, **extra: str
) -> dict[str, Any]:
    tool_input = {"prompt": "review it", "subagent_type": kind, **extra}
    return _with_cwd({**DISPATCH, "tool_input": tool_input}, handler)


class TestPoolReducersAreNeverCapped:
    """An action that can only reduce the open pool is not refused by the cap (#780)."""

    def test_a_reviewer_with_bash_and_no_isolation_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        assert handler.matches(_dispatch_of(handler, "code-reviewer")) is False

    def test_a_writing_agent_with_no_isolation_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "implementer", "Read, Edit, Write, Bash")
        hook_input = _dispatch_of(handler, "implementer")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_an_isolated_vote_defender_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "hooks-daemon-branch-reject-reviewer", "Read, Grep, Glob, Bash")
        hook_input = _dispatch_of(
            handler, "hooks-daemon-branch-reject-reviewer", isolation="worktree"
        )
        assert handler.matches(hook_input) is False

    def test_an_isolated_vote_decider_is_not_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "hooks-daemon-branch-reject-decider", "Read, Grep, Glob, Bash")
        hook_input = _dispatch_of(
            handler, "hooks-daemon-branch-reject-decider", isolation="worktree"
        )
        assert handler.matches(hook_input) is False

    def test_an_isolated_vote_agent_that_can_write_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "hooks-daemon-branch-reject-reviewer", "Read, Write, Bash")
        hook_input = _dispatch_of(
            handler, "hooks-daemon-branch-reject-reviewer", isolation="worktree"
        )
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_an_isolated_reviewer_of_another_type_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        hook_input = _dispatch_of(handler, "code-reviewer", isolation="worktree")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY
