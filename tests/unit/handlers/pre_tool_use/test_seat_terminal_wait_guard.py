"""EnterPlanMode / ExitPlanMode are denied while a teamchat seat is connected (GitHub #843)."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support import teamchat as fx

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.seat_terminal_wait_guard import (
    SeatTerminalWaitGuardHandler,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    SeatContext,
    SessionSignals,
    parse_whoami,
)

RUNTIME = "/tmp/teamchat/run-a"
WORKER = parse_whoami(fx.WORKER_ONLY)
COORDINATOR = parse_whoami(fx.COORDINATOR_ONLY)
NO_TEAMS = parse_whoami(fx.NO_TEAMS)


class FakeResolver:
    def __init__(self, context: SeatContext) -> None:
        self._context = context

    def resolve(self, signals: SessionSignals, **_: Any) -> SeatContext:
        return self._context


def call(tool: str, *, runtime: str = RUNTIME) -> dict[str, Any]:
    payload: dict[str, Any] = {"session_id": "s1", HookInputField.TOOL_NAME: tool}
    if runtime:
        payload[HookInputField.TEAMCHAT_RUNTIME] = runtime
    return payload


def make(context: SeatContext) -> SeatTerminalWaitGuardHandler:
    handler = SeatTerminalWaitGuardHandler()
    handler._resolver = FakeResolver(context)
    return handler


@pytest.mark.parametrize("tool", ["EnterPlanMode"])
def test_plan_mode_is_denied_for_a_seat(tool: str) -> None:
    handler = make(WORKER)
    assert handler.matches(call(tool))
    result = handler.handle(call(tool))
    assert result.decision == Decision.DENY
    assert RuleID.SEAT_PLAN_MODE in (result.reason or "")
    assert tool in (result.reason or "")
    assert "teamchat say --to-coordinator" in (result.reason or "")


def test_coordinator_seat_is_pointed_at_ask_human() -> None:
    result = make(COORDINATOR).handle(call("EnterPlanMode"))
    assert "teamchat ask-human" in (result.reason or "")


@pytest.mark.parametrize("tool", ["Bash", "AskUserQuestion", "Read", "ExitPlanMode"])
def test_other_tools_do_not_match(tool: str) -> None:
    assert not make(WORKER).matches(call(tool))


def test_no_team_allows() -> None:
    handler = make(NO_TEAMS)
    assert handler.handle(call("EnterPlanMode")).decision == Decision.ALLOW


def test_no_runtime_allows() -> None:
    handler = make(WORKER)
    assert handler.handle(call("EnterPlanMode", runtime="")).decision == Decision.ALLOW


def test_declares_one_rule() -> None:
    assert [rule.rule_id for rule in make(WORKER).get_rules()] == [RuleID.SEAT_PLAN_MODE]


def test_leaving_plan_mode_is_never_denied() -> None:
    """A seat already in plan mode must be able to leave it."""
    handler = make(WORKER)
    assert not handler.matches(call("ExitPlanMode"))


def test_deny_text_says_leaving_plan_mode_stays_open() -> None:
    result = make(WORKER).handle(call("EnterPlanMode"))
    assert "ExitPlanMode" in (result.reason or "")
    assert "ExitPlanMode" in (make(WORKER).get_claude_md() or "")
