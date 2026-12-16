"""The evaluation clock: one deadline a long scan's inner loops check without a parameter."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.evaluation_clock import (
    EvaluationDeadlineError,
    check_evaluation_deadline,
    deadline_within,
    evaluation_deadline,
    evaluation_deadline_passed,
)


def test_no_deadline_bound_never_raises() -> None:
    check_evaluation_deadline()


def test_a_deadline_not_yet_passed_does_not_raise() -> None:
    with evaluation_deadline(time.monotonic() + 60.0):
        check_evaluation_deadline()


def test_a_passed_deadline_raises_a_timeout_error() -> None:
    with evaluation_deadline(time.monotonic() - 1.0), pytest.raises(EvaluationDeadlineError):
        check_evaluation_deadline()
    assert issubclass(EvaluationDeadlineError, TimeoutError)


def test_the_deadline_is_unbound_when_the_scope_ends() -> None:
    with evaluation_deadline(time.monotonic() - 1.0):
        pass
    check_evaluation_deadline()


def test_a_nested_scope_never_extends_the_outer_deadline() -> None:
    with (
        evaluation_deadline(time.monotonic() - 1.0),
        evaluation_deadline(time.monotonic() + 60.0),
        pytest.raises(EvaluationDeadlineError),
    ):
        check_evaluation_deadline()


def test_a_local_deadline_with_nothing_bound_is_its_own_budget() -> None:
    before = time.monotonic()
    assert before + 5.0 <= deadline_within(5.0) <= time.monotonic() + 5.0


def test_a_local_deadline_never_outlasts_the_bound_one() -> None:
    bound = time.monotonic() + 1.0
    with evaluation_deadline(bound):
        assert deadline_within(5.0) == bound


def test_a_local_deadline_may_end_before_the_bound_one() -> None:
    with evaluation_deadline(time.monotonic() + 60.0):
        assert deadline_within(1.0) <= time.monotonic() + 1.0


def test_whether_the_deadline_passed_is_told_without_raising() -> None:
    assert evaluation_deadline_passed() is False
    with evaluation_deadline(time.monotonic() + 60.0):
        assert evaluation_deadline_passed() is False
    with evaluation_deadline(time.monotonic() - 1.0):
        assert evaluation_deadline_passed() is True


def test_a_nested_scope_may_shorten_the_deadline() -> None:
    with (
        evaluation_deadline(time.monotonic() + 60.0),
        evaluation_deadline(time.monotonic() - 1.0),
        pytest.raises(EvaluationDeadlineError),
    ):
        check_evaluation_deadline()
