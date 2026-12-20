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

# New work is refused at cap + creation_grace (11 open here), as a branch creation is (#763).
CONFIG = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=1, count_remote=False))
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


def _dispatch_of(handler: BranchCreationGuardHandler, kind: str, **extra: str) -> dict[str, Any]:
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

    def test_an_isolated_reader_dispatch_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        hook_input = _dispatch_of(handler, "code-reviewer", isolation="worktree")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_a_readers_own_branch_creating_command_is_still_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 13)  # past the cap plus its creation grace
        _define_agent(handler, "code-reviewer", "Read, Glob, Grep, Bash")
        assert handler.matches(_dispatch_of(handler, "code-reviewer")) is False
        command = _with_cwd(
            {
                "session_id": "s1",
                "tool_name": "Bash",
                "tool_input": {"command": "git switch -c reviewer-side-branch"},
            },
            handler,
        )
        assert handler.matches(command) is True
        assert handler.handle(command).decision == Decision.DENY


def _record_release(handler: BranchCreationGuardHandler, state: str) -> None:
    root = handler._project_root_override
    assert root is not None
    (root / "untracked").mkdir(exist_ok=True)
    (root / "untracked" / "release-state.json").write_text(state, encoding="utf-8")


class TestAnAuthorisedReleaseIsNeverCappedOnItsDispatches:
    """#780: the release that would relieve the pool must dispatch its own agents."""

    def test_with_no_release_recorded_a_writing_dispatch_is_refused(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_with_a_release_recorded_a_writing_dispatch_passes(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9", "last_completed_step": "8a"}')
        assert handler.matches(_with_cwd(DISPATCH, handler)) is False

    def test_with_a_release_recorded_an_isolated_dispatch_is_still_refused(
        self, tmp_path: Path
    ) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9"}')
        hook_input = _dispatch_of(handler, "general-purpose", isolation="worktree")
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_an_unreadable_release_state_exempts_nothing(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, "{nope")
        assert handler.matches(_with_cwd(DISPATCH, handler)) is True

    def test_a_new_plan_is_still_refused_during_a_release(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        _record_release(handler, '{"version": "9.9.9"}')
        assert handler.matches(_with_cwd(NEW_PLAN, handler)) is True


class TestTheDenyNamesTheReadOnlyRoute:
    """#780: a diagnosis at the cap is told which dispatches still pass."""

    def test_the_deny_names_the_read_only_dispatches_that_pass(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, 11)
        hook_input = _with_cwd(DISPATCH, handler)
        assert handler.matches(hook_input) is True
        reason = handler.handle(hook_input).reason or ""
        assert "claude-code-guide" in reason
        assert "Read, Glob, Grep, WebFetch, WebSearch and Bash" in reason
        assert "isolation" in reason
