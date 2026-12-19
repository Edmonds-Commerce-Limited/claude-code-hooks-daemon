"""A permission prompt is denied, with a bus route, while a teamchat seat is connected (GitHub #843)."""

from __future__ import annotations

from typing import Any

from tests.support import teamchat as fx

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.permission_request.seat_permission_prompt_guard import (
    SeatPermissionPromptGuardHandler,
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


def request(tool: str = "Bash", *, runtime: str = RUNTIME) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "hook_event_name": "PermissionRequest",
        "session_id": "s1",
        HookInputField.TOOL_NAME: tool,
    }
    if runtime:
        payload[HookInputField.TEAMCHAT_RUNTIME] = runtime
    return payload


def make(context: SeatContext) -> SeatPermissionPromptGuardHandler:
    handler = SeatPermissionPromptGuardHandler()
    handler._resolver = FakeResolver(context)
    return handler


def test_prompt_is_denied_for_a_worker_seat() -> None:
    result = make(WORKER).handle(request("Bash"))
    assert result.decision == Decision.DENY
    assert RuleID.SEAT_PERMISSION_PROMPT in (result.reason or "")
    assert "teamchat say --to-coordinator" in (result.reason or "")


def test_prompt_is_denied_for_a_coordinator_seat_with_ask_human() -> None:
    result = make(COORDINATOR).handle(request("Write"))
    assert result.decision == Decision.DENY
    assert "teamchat ask-human" in (result.reason or "")


def test_no_team_never_approves() -> None:
    handler = make(NO_TEAMS)
    assert handler.handle(request()).decision == Decision.CONTINUE


def test_no_team_does_not_match() -> None:
    assert not make(NO_TEAMS).matches(request())


def test_no_runtime_does_not_match() -> None:
    assert not make(WORKER).matches(request(runtime=""))


def test_seat_matches() -> None:
    assert make(WORKER).matches(request())
