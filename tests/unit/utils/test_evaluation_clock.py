"""The evaluation clock: one deadline a long scan's inner loops check without a parameter."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.evaluation_clock import (
    EvaluationDeadlineError,
    check_evaluation_deadline,
    evaluation_deadline,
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


def test_a_nested_scope_may_shorten_the_deadline() -> None:
    with (
        evaluation_deadline(time.monotonic() + 60.0),
        evaluation_deadline(time.monotonic() - 1.0),
        pytest.raises(EvaluationDeadlineError),
    ):
        check_evaluation_deadline()
