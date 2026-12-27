"""The generous-deadline helper lengthens every evaluation deadline, then restores it."""

from __future__ import annotations

import threading
import time

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard
from claude_code_hooks_daemon.utils import link_index, link_reach, recursive_search
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from tests.evaluation_deadlines import (
    _PRODUCTION,
    GENEROUS_DEADLINE_SECONDS,
    JUMP_SECONDS,
    generous_deadlines,
    jump_clock,
    lengthen_deadlines,
    restore_production_deadlines,
)


def _deadlines() -> list[float]:
    return [
        sfm.SCAN_DEADLINE_SECONDS,
        recursive_search.EVALUATION_DEADLINE_SECONDS,
        link_reach.DEADLINE_SECONDS,
        link_index.VERIFY_DEADLINE_SECONDS,
        secret_file_guard._RECHECK_GRACE_SECONDS,
    ]


def test_every_deadline_is_lengthened_inside_and_restored_after() -> None:
    before = _deadlines()
    assert max(before) < GENEROUS_DEADLINE_SECONDS
    with generous_deadlines():
        assert _deadlines() == [GENEROUS_DEADLINE_SECONDS] * len(before)
    assert _deadlines() == before


def test_a_chosen_length_is_used() -> None:
    with generous_deadlines(120.0):
        assert set(_deadlines()) == {120.0}


@pytest.mark.parametrize("seconds", [0.0, -1.0])
def test_a_deadline_that_is_not_positive_is_refused(seconds: float) -> None:
    with pytest.raises(ValueError, match="positive"), generous_deadlines(seconds):
        pass


def test_lengthening_through_monkeypatch_restores_in_order() -> None:
    before = _deadlines()
    with pytest.MonkeyPatch.context() as monkeypatch:
        lengthen_deadlines(monkeypatch)
        assert _deadlines() == [GENEROUS_DEADLINE_SECONDS] * len(before)
        # A test that then sets a deadline itself is undone first, onto the lengthened one.
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        assert sfm.SCAN_DEADLINE_SECONDS == -1.0
    assert _deadlines() == before


def test_lengthening_refuses_a_deadline_that_is_not_positive() -> None:
    with pytest.MonkeyPatch.context() as monkeypatch, pytest.raises(ValueError):
        lengthen_deadlines(monkeypatch, 0.0)


def test_production_deadlines_are_restored_inside_a_lengthened_test() -> None:
    before = _deadlines()
    with pytest.MonkeyPatch.context() as monkeypatch:
        lengthen_deadlines(monkeypatch)
        restore_production_deadlines(monkeypatch)
        assert _deadlines() == list(_PRODUCTION.values())
        assert recursive_search.EVALUATION_DEADLINE_SECONDS == 0.5
    assert _deadlines() == before


def test_the_half_second_read_limit_is_out_of_reach_in_every_test() -> None:
    """No fixture is asked for here: a test that judges a command gets the long limit unasked.

    A file that had to ask for it, and did not, failed on a runner that stalled for half a
    second, whether it called the search itself or reached it through a guard.
    """
    assert recursive_search.EVALUATION_DEADLINE_SECONDS >= 60.0


def test_the_clock_jumps_past_every_deadline_after_the_chosen_readings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = jump_clock(monkeypatch, 2)
    early = [time.monotonic(), time.monotonic()]
    late = time.monotonic()
    assert late - early[1] >= JUMP_SECONDS > GENEROUS_DEADLINE_SECONDS
    assert (clock.readings, clock.readings_after_jump) == (3, 1)


def test_other_threads_neither_count_nor_jump(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = jump_clock(monkeypatch, 0)
    seen: list[float] = []
    worker = threading.Thread(target=lambda: seen.append(time.monotonic()))
    worker.start()
    worker.join()
    assert clock.readings == 0
    assert seen[0] <= clock.real()


def test_a_negative_jump_point_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="negative"):
        jump_clock(monkeypatch, -1)
