"""AskUserQuestion is denied in EVERY mode while a teamchat seat is connected (GitHub #843)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from tests.support import teamchat as fx

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.ask_user_question_blocker import (
    AskUserQuestionBlockerHandler,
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


@pytest.fixture(autouse=True)
def _reset_data_layer() -> Iterator[None]:
    reset_data_layer()
    yield
    reset_data_layer()


class FakeResolver:
    def __init__(self, context: SeatContext) -> None:
        self._context = context

    def resolve(self, signals: SessionSignals, **_: Any) -> SeatContext:
        return self._context


class ModedHandler(AskUserQuestionBlockerHandler):
    """The handler with its option-injected mode declared, as the registry sets it."""

    def __init__(self, mode: str, context: SeatContext) -> None:
        super().__init__()
        self._mode = mode
        self._resolver = FakeResolver(context)


def ask(question: str, *, runtime: str = RUNTIME) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": "s1",
        HookInputField.TOOL_NAME: "AskUserQuestion",
        HookInputField.TOOL_INPUT: {"questions": [{"question": question}]},
    }
    if runtime:
        payload[HookInputField.TEAMCHAT_RUNTIME] = runtime
    return payload


@pytest.mark.parametrize("mode", ["strict", "advisory", "unattended"])
def test_justified_question_is_denied_for_a_seat_in_every_mode(mode: str) -> None:
    result = ModedHandler(mode, WORKER).handle(ask("ASKING BECAUSE: both valid. A or B?"))
    assert result.decision == Decision.DENY
    assert RuleID.SEAT_ASK_QUESTION in (result.reason or "")
    assert "teamchat say --to-coordinator" in (result.reason or "")


def test_coordinator_seat_is_pointed_at_ask_human() -> None:
    result = ModedHandler("strict", COORDINATOR).handle(ask("ASKING BECAUSE: x. A or B?"))
    assert result.decision == Decision.DENY
    assert "teamchat ask-human" in (result.reason or "")


def test_no_team_leaves_the_existing_behaviour() -> None:
    handler = ModedHandler("strict", NO_TEAMS)
    assert handler.handle(ask("ASKING BECAUSE: x. A or B?")).decision == Decision.ALLOW
    assert handler.handle(ask("Should I continue?")).decision == Decision.DENY


def test_session_without_runtime_leaves_the_existing_behaviour() -> None:
    handler = ModedHandler("strict", WORKER)
    result = handler.handle(ask("ASKING BECAUSE: x. A or B?", runtime=""))
    assert result.decision == Decision.ALLOW


class TestDenyWhileSeatConnectedOption:
    """`deny_while_seat_connected: false` turns off ONLY the seat deny (GitHub #843)."""

    def test_option_false_leaves_the_mode_behaviour_for_a_seat(self) -> None:
        handler = ModedHandler("strict", WORKER)
        handler._deny_while_seat_connected = False
        assert handler.handle(ask("ASKING BECAUSE: x. A or B?")).decision == Decision.ALLOW
        unjustified = handler.handle(ask("Should I continue?"))
        assert unjustified.decision == Decision.DENY
        assert RuleID.SEAT_ASK_QUESTION not in (unjustified.reason or "")

    def test_option_false_keeps_unattended_mode_denying(self) -> None:
        handler = ModedHandler("unattended", WORKER)
        handler._deny_while_seat_connected = False
        result = handler.handle(ask("ASKING BECAUSE: x. A or B?"))
        assert result.decision == Decision.DENY
        assert RuleID.SEAT_ASK_QUESTION not in (result.reason or "")

    @pytest.mark.parametrize("declared", [None, True])
    def test_option_absent_or_true_denies_for_a_seat(self, declared: bool | None) -> None:
        handler = ModedHandler("strict", WORKER)
        if declared is not None:
            handler._deny_while_seat_connected = declared
        result = handler.handle(ask("ASKING BECAUSE: x. A or B?"))
        assert result.decision == Decision.DENY
        assert RuleID.SEAT_ASK_QUESTION in (result.reason or "")
