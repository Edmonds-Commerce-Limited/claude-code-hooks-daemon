"""The base wires the teamchat open-question reading into the stop decision (Plan 00656 Task 2.6).

The bus and the seat resolver are injected, so no test runs a real teamchat.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import TeamSeatConfig
from claude_code_hooks_daemon.core.branch_stop_gate import StopDecision
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.subagent_stop.branch_subagent_stop_guard import (
    BranchSubagentStopGuardHandler,
)
from claude_code_hooks_daemon.handlers.utils import branch_stop_guard_base
from claude_code_hooks_daemon.handlers.utils.branch_stop_guard_base import BranchStopGuardBase
from claude_code_hooks_daemon.utils.owner_wait_bus import BusUnreadable, WaitingQuestion
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    SessionSignals,
    TeamSeat,
    reset_shared_resolvers,
)

PAYLOAD: dict[str, Any] = {
    "session_id": "s1",
    "teamchat_runtime": "/run/x",
    "teamchat_kit": "/opt/kit",
}


def _context(*teams: str) -> SeatContext:
    seats = tuple(TeamSeat(team, RoleKind.DECLARED, "coordinator") for team in teams)
    return SeatContext(SeatState.RESOLVED, ProbeReason.RESOLVED, seats)


class _Resolver:
    def __init__(self, context: SeatContext) -> None:
        self.context = context

    def resolve(self, signals: SessionSignals) -> SeatContext:
        return self.context


class _BoomResolver:
    def resolve(self, signals: SessionSignals) -> SeatContext:
        raise RuntimeError("boom")


class _Bus:
    def __init__(self, answers: dict[str, tuple[WaitingQuestion, ...] | BusUnreadable]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    def waiting_questions(
        self, team: str, signals: SessionSignals
    ) -> tuple[WaitingQuestion, ...] | BusUnreadable:
        self.asked.append(team)
        return self.answers[team]


def _handler(
    cls: Callable[[], BranchStopGuardBase], resolver: Any, bus: _Bus
) -> BranchStopGuardBase:
    handler = cls()
    handler._resolver = resolver
    handler._bus = bus
    return handler


def _stop(resolver: Any, bus: _Bus) -> BranchStopGuardBase:
    return _handler(BranchStopGuardHandler, resolver, bus)


class TestWaitingHeadlines:
    def test_headlines_of_the_one_team(self) -> None:
        bus = _Bus({"alpha": (WaitingQuestion(1, "a"), WaitingQuestion(2, "b"))})
        assert _stop(_Resolver(_context("alpha")), bus)._waiting_headlines(PAYLOAD) == ("a", "b")

    def test_headlines_of_every_held_team_are_joined(self) -> None:
        bus = _Bus({"alpha": (WaitingQuestion(1, "a"),), "beta": (WaitingQuestion(1, "b"),)})
        handler = _stop(_Resolver(_context("alpha", "beta")), bus)
        assert handler._waiting_headlines(PAYLOAD) == ("a", "b")

    def test_an_unreadable_team_is_skipped_and_the_others_are_read(self) -> None:
        bus = _Bus({"alpha": (WaitingQuestion(1, "a"),), "beta": BusUnreadable("exit 11")})
        handler = _stop(_Resolver(_context("alpha", "beta")), bus)
        assert handler._waiting_headlines(PAYLOAD) == ("a",)

    def test_every_team_unreadable_is_unknown(self) -> None:
        bus = _Bus({"alpha": BusUnreadable("x"), "beta": BusUnreadable("y")})
        handler = _stop(_Resolver(_context("alpha", "beta")), bus)
        assert handler._waiting_headlines(PAYLOAD) is None

    def test_the_project_team_seat_config_reaches_the_shared_resolver(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[object] = []

        def fake_shared(config: object) -> _Resolver:
            seen.append(config)
            return _Resolver(_context("alpha"))

        monkeypatch.setattr(branch_stop_guard_base, "shared_resolver", fake_shared)
        config = TeamSeatConfig(detection="off")
        handler = _stop(None, _Bus({"alpha": ()}))
        handler._team_seat = config
        handler._waiting_headlines(PAYLOAD)
        assert seen == [config]

    def test_detection_disabled_makes_no_teamchat_call(self) -> None:
        reset_shared_resolvers()
        bus = _Bus({"alpha": (WaitingQuestion(1, "a"),)})
        handler = _stop(None, bus)
        handler._team_seat = TeamSeatConfig(detection="off")
        assert handler._waiting_headlines(PAYLOAD) is None
        assert bus.asked == []
        reset_shared_resolvers()

    def test_an_unreadable_bus_is_unknown(self) -> None:
        bus = _Bus({"alpha": BusUnreadable("exit 11")})
        assert _stop(_Resolver(_context("alpha")), bus)._waiting_headlines(PAYLOAD) is None

    def test_no_team_is_unknown_and_asks_nothing(self) -> None:
        bus = _Bus({})
        resolver = _Resolver(SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL))
        assert _stop(resolver, bus)._waiting_headlines({"session_id": "s1"}) is None
        assert bus.asked == []

    def test_an_unresolved_seat_is_unknown(self) -> None:
        bus = _Bus({})
        resolver = _Resolver(SeatContext.unresolved(ProbeReason.COMMAND_FAILED))
        assert _stop(resolver, bus)._waiting_headlines(PAYLOAD) is None
        assert bus.asked == []

    def test_a_raising_resolver_propagates_to_the_gate_which_keeps_the_block(self) -> None:
        with pytest.raises(RuntimeError):
            _stop(_BoomResolver(), _Bus({}))._waiting_headlines(PAYLOAD)


class TestHandlePassesTheReading:
    @pytest.mark.parametrize("cls", [BranchStopGuardHandler, BranchSubagentStopGuardHandler])
    def test_decide_stop_receives_a_lazy_reading(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        cls: Callable[[], BranchStopGuardBase],
    ) -> None:
        seen: dict[str, Any] = {}

        def fake_decide(*args: Any, **kwargs: Any) -> StopDecision:
            seen.update(kwargs)
            return StopDecision(None, ())

        monkeypatch.setattr(branch_stop_guard_base, "decide_stop", fake_decide)
        bus = _Bus({"alpha": (WaitingQuestion(1, "land work-a"),)})
        handler = _handler(cls, _Resolver(_context("alpha")), bus)
        handler._project_root_override = tmp_path
        handler._untracked_override = tmp_path
        handler.handle(PAYLOAD)
        assert bus.asked == []
        assert seen["waiting_headlines"]() == ("land work-a",)
        assert bus.asked == ["alpha"]
