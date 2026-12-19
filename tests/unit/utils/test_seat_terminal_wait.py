"""Tests for the seat-held terminal-wait verdict (GitHub #843).

A session holding a teamchat seat must not open a tool that waits on a person
at the terminal: nobody watches a seat's terminal. The verdict reuses the seat
resolution ``host_seat_lane_guard`` uses (SeatContextResolver): no team means
no verdict, and a probe that gave no answer stays armed only for a session
that resolved a seat earlier (the resolver reports that as UNRESOLVED).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.utils.seat_terminal_wait import seat_wait_refusal
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandOutcome,
    CommandStatus,
    ProbeReason,
    SeatContext,
    SeatContextResolver,
    SessionSignals,
    parse_whoami,
)
from tests.support import teamchat as fx

RUNTIME = "/tmp/teamchat/run-a"
WORKER = parse_whoami(fx.WORKER_ONLY)
COORDINATOR = parse_whoami(fx.COORDINATOR_ONLY)
MULTI_TEAM = parse_whoami(fx.MULTI_TEAM)
UNRESOLVED = SeatContext.unresolved(ProbeReason.COMMAND_TIMEOUT)
ABSENT = SeatContext.absent(ProbeReason.NO_SESSION)

ASK_HUMAN = "teamchat ask-human"
TO_COORDINATOR = "teamchat say --to-coordinator"


class FakeResolver:
    def __init__(self, context: SeatContext | Exception) -> None:
        self._context = context
        self.calls: list[SessionSignals] = []

    def resolve(self, signals: SessionSignals, **_: Any) -> SeatContext:
        self.calls.append(signals)
        if isinstance(self._context, Exception):
            raise self._context
        return self._context


def event(*, runtime: str = RUNTIME, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"session_id": "s1", **extra}
    if runtime:
        payload[HookInputField.TEAMCHAT_RUNTIME] = runtime
    return payload


def test_no_runtime_means_no_refusal_and_no_probe() -> None:
    resolver = FakeResolver(WORKER)
    assert seat_wait_refusal(event(runtime=""), resolver, waits_on="AskUserQuestion") is None
    assert resolver.calls == []


def test_absent_seat_is_silent() -> None:
    resolver = FakeResolver(ABSENT)
    assert seat_wait_refusal(event(), resolver, waits_on="AskUserQuestion") is None


def test_coordinator_seat_is_pointed_at_ask_human() -> None:
    text = seat_wait_refusal(event(), FakeResolver(COORDINATOR), waits_on="AskUserQuestion")
    assert text is not None
    assert "AskUserQuestion" in text
    assert ASK_HUMAN in text
    assert TO_COORDINATOR not in text


def test_worker_seat_is_pointed_at_the_coordinator() -> None:
    text = seat_wait_refusal(event(), FakeResolver(WORKER), waits_on="EnterPlanMode")
    assert text is not None
    assert TO_COORDINATOR in text
    assert ASK_HUMAN not in text


def test_coordinator_in_any_held_team_wins() -> None:
    text = seat_wait_refusal(event(), FakeResolver(MULTI_TEAM), waits_on="ExitPlanMode")
    assert text is not None
    assert ASK_HUMAN in text


def test_unresolved_context_names_both_routes() -> None:
    text = seat_wait_refusal(event(), FakeResolver(UNRESOLVED), waits_on="AskUserQuestion")
    assert text is not None
    assert ASK_HUMAN in text
    assert TO_COORDINATOR in text


def test_subagent_is_told_to_report_to_its_dispatcher() -> None:
    text = seat_wait_refusal(
        event(agent_id="a1b2c3d4e5f6a7b8c"), FakeResolver(WORKER), waits_on="AskUserQuestion"
    )
    assert text is not None
    assert "dispatcher" in text
    assert TO_COORDINATOR not in text


def test_probe_failure_before_arming_is_silent_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resolver = FakeResolver(RuntimeError("boom"))
    with caplog.at_level("WARNING"):
        assert seat_wait_refusal(event(), resolver, waits_on="AskUserQuestion") is None
    warnings = [
        record
        for record in caplog.records
        if record.name == "claude_code_hooks_daemon.utils.seat_terminal_wait"
        and record.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert "boom" in warnings[0].getMessage()
    assert "no change" in warnings[0].getMessage()


def test_unreadable_role_names_both_routes() -> None:
    conflicting = parse_whoami(fx.CONFLICTING_ROWS)
    text = seat_wait_refusal(event(), FakeResolver(conflicting), waits_on="AskUserQuestion")
    assert text is not None
    assert ASK_HUMAN in text
    assert TO_COORDINATOR in text


class ScriptedRunner:
    """Answers each probe with the next scripted outcome."""

    def __init__(self, *outcomes: CommandOutcome) -> None:
        self._outcomes = list(outcomes)

    def __call__(
        self, args: Sequence[str], env_overlay: Mapping[str, str], timeout: float
    ) -> CommandOutcome:
        return self._outcomes.pop(0)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


TIMEOUT = CommandOutcome(CommandStatus.TIMEOUT)
WORKER_ANSWER = CommandOutcome(CommandStatus.OK, fx.WORKER_ONLY, 0)


def kit_event() -> dict[str, Any]:
    """An event the real resolver can probe: it needs the kit as well as the runtime."""
    return event(**{HookInputField.TEAMCHAT_KIT: "/opt/teamchat-kit"})


def test_real_resolver_probe_stops_answering_after_a_seat_resolved_still_refuses() -> None:
    clock = Clock()
    resolver = SeatContextResolver(
        ttl_seconds=60, clock=clock, runner=ScriptedRunner(WORKER_ANSWER, TIMEOUT)
    )
    assert seat_wait_refusal(kit_event(), resolver, waits_on="AskUserQuestion") is not None
    clock.now += 61
    text = seat_wait_refusal(kit_event(), resolver, waits_on="AskUserQuestion")
    assert text is not None
    assert ASK_HUMAN in text
    assert TO_COORDINATOR in text


def test_real_resolver_probe_never_answering_without_a_seat_is_silent() -> None:
    resolver = SeatContextResolver(ttl_seconds=60, clock=Clock(), runner=ScriptedRunner(TIMEOUT))
    assert seat_wait_refusal(kit_event(), resolver, waits_on="AskUserQuestion") is None
