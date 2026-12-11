"""``TeamchatOwnerWaitBus.waiting_questions`` (Plan 00656 Task 2.6, R6).

The command is ``teamchat questions --waiting --team <team>``; each stdout line is one
JSON record. A record is waiting only when it is a ``question``, its ``state`` is not
``answered`` or ``closed`` and ``waiting_since_ms`` is non-null (the real Q18 record is
answered with a non-null wait).
Every failure reads as unreadable, which a caller treats as no exit.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

import pytest

from claude_code_hooks_daemon.utils.owner_wait_bus import (
    BusUnreadable,
    TeamchatOwnerWaitBus,
    WaitingQuestion,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandOutcome,
    CommandStatus,
    SessionSignals,
)

SIGNALS = SessionSignals("/run/x", "/opt/kit")


def _record(**fields: object) -> str:
    base: dict[str, object] = {
        "kind": "question",
        "v": 1,
        "team": "alpha",
        "n": 1,
        "state": "open",
        "headline": "h",
        "waiting_since_ms": 1797003846312,
    }
    base.update(fields)
    return json.dumps(base)


class _Runner:
    def __init__(self, outcome: CommandOutcome) -> None:
        self.outcome = outcome
        self.calls: list[tuple[Sequence[str], Mapping[str, str], float]] = []

    def __call__(
        self, args: Sequence[str], env_overlay: Mapping[str, str], timeout: float
    ) -> CommandOutcome:
        self.calls.append((args, env_overlay, timeout))
        return self.outcome


def _ok(*lines: str) -> CommandOutcome:
    return CommandOutcome(CommandStatus.OK, "\n".join(lines) + "\n", 0)


def _read(outcome: CommandOutcome) -> tuple[WaitingQuestion, ...] | BusUnreadable:
    return TeamchatOwnerWaitBus(runner=_Runner(outcome)).waiting_questions("alpha", SIGNALS)


class TestWaitingQuestions:
    def test_returns_number_and_headline_of_each_waiting_question(self) -> None:
        result = _read(_ok(_record(n=18, headline="Release `plan-1`?")))
        assert result == (WaitingQuestion(18, "Release `plan-1`?"),)

    def test_runs_the_waiting_questions_command_for_the_team_with_a_timeout(self) -> None:
        runner = _Runner(_ok())
        TeamchatOwnerWaitBus(runner=runner).waiting_questions("alpha", SIGNALS)
        args, env, timeout = runner.calls[0]
        assert args == ("/opt/kit/bin/teamchat", "questions", "--waiting", "--team", "alpha")
        assert env == {"TEAMCHAT_RUNTIME": "/run/x"}
        assert 0 < timeout <= 10

    def test_no_records_is_an_empty_tuple_not_unreadable(self) -> None:
        assert _read(_ok()) == ()

    def test_other_kinds_are_dropped(self) -> None:
        result = _read(_ok(_record(kind="unattached", n=2), _record(n=3)))
        assert result == (WaitingQuestion(3, "h"),)

    def test_a_question_that_is_not_waiting_is_dropped(self) -> None:
        result = _read(_ok(_record(n=4, waiting_since_ms=None), _record(n=5)))
        assert result == (WaitingQuestion(5, "h"),)

    def test_the_real_answered_record_with_a_non_null_wait_is_not_waiting(self) -> None:
        # The real Q18 record: answered, yet ``waiting_since_ms`` is non-null.
        real = (
            '{"kind":"question","v":1,"team":"hooks-daemon","n":18,"state":"answered",'
            '"id":"$HB4Z","headline":"Release v3.80.0: ...","asked_by":[],"re":[],'
            '"asked_ms":1797003120635,"remind_after_s":null,"unanswered":[],'
            '"unanswered_more":0,"redacted":false,"why":"physical","for":[],'
            '"waiting_since_ms":1797003846312,"retitled":null}'
        )
        assert _read(_ok(real)) == ()

    @pytest.mark.parametrize("state", ["answered", "closed"])
    def test_a_finished_state_is_not_waiting_even_with_a_wait_time(self, state: str) -> None:
        assert _read(_ok(_record(state=state))) == ()

    def test_an_open_state_with_a_wait_time_is_waiting(self) -> None:
        assert _read(_ok(_record(state="open", n=7))) == (WaitingQuestion(7, "h"),)

    def test_an_answered_question_with_a_null_wait_is_excluded(self) -> None:
        assert _read(_ok(_record(state="answered", waiting_since_ms=None))) == ()

    def test_a_redacted_record_is_skipped_not_unreadable(self) -> None:
        result = _read(_ok(_record(n=8, redacted=True, headline=None), _record(n=9)))
        assert result == (WaitingQuestion(9, "h"),)

    def test_a_null_headline_is_skipped_not_unreadable(self) -> None:
        result = _read(_ok(_record(n=8, headline=None), _record(n=9)))
        assert result == (WaitingQuestion(9, "h"),)

    def test_bad_json_is_unreadable(self) -> None:
        assert isinstance(_read(_ok("{not json")), BusUnreadable)

    def test_a_non_object_record_is_unreadable(self) -> None:
        assert isinstance(_read(_ok("[1, 2]")), BusUnreadable)

    def test_a_waiting_question_with_a_non_text_headline_is_unreadable(self) -> None:
        assert isinstance(_read(_ok(_record(headline=5))), BusUnreadable)

    def test_a_non_integer_number_is_unreadable(self) -> None:
        assert isinstance(_read(_ok(_record(n="x"))), BusUnreadable)

    def test_non_zero_exit_is_unreadable(self) -> None:
        assert isinstance(_read(CommandOutcome(CommandStatus.EXITED, exit_code=11)), BusUnreadable)

    def test_timeout_is_unreadable(self) -> None:
        assert isinstance(_read(CommandOutcome(CommandStatus.TIMEOUT)), BusUnreadable)

    def test_missing_binary_is_unreadable(self) -> None:
        assert isinstance(_read(CommandOutcome(CommandStatus.NOT_FOUND)), BusUnreadable)

    def test_a_session_without_a_kit_runs_nothing_and_is_unreadable(self) -> None:
        runner = _Runner(_ok())
        result = TeamchatOwnerWaitBus(runner=runner).waiting_questions("alpha", SessionSignals())
        assert isinstance(result, BusUnreadable)
        assert runner.calls == []
