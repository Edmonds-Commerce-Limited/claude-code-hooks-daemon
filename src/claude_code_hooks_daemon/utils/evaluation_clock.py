"""One deadline a long scan's inner loops check, bound for the duration of an evaluation.

A guard that must answer within a budget cannot thread a deadline through every
shared parser it calls (the heredoc scanner, the statement splitter, the word
walkers). The guard binds one with :func:`evaluation_deadline`, and those loops
call :func:`check_evaluation_deadline` at strided points: past the deadline it
raises :class:`EvaluationDeadlineError`, a :class:`TimeoutError`, which the guard
denies. With nothing bound the check does nothing, so every other caller of the
shared parsers keeps its behaviour.

The clock is read as ``time.monotonic()`` at each check, so a test that moves
that clock moves this one too.
"""

from __future__ import annotations

import contextvars
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

#: How many loop steps a strided caller takes between two checks of the clock.
CHECK_STRIDE: Final[int] = 1024

_deadline: Final[contextvars.ContextVar[float | None]] = contextvars.ContextVar(
    "evaluation_deadline", default=None
)


class EvaluationDeadlineError(TimeoutError):
    """The evaluation in progress ran past the deadline bound for it."""


@contextmanager
def evaluation_deadline(deadline: float) -> Iterator[None]:
    """Bind ``deadline`` (a ``time.monotonic()`` reading) for the code run inside.

    A nested scope never extends the deadline already bound: the earlier wins.
    """
    bound = _deadline.get()
    token = _deadline.set(deadline if bound is None else min(bound, deadline))
    try:
        yield
    finally:
        _deadline.reset(token)


def deadline_within(seconds: float) -> float:
    """A ``time.monotonic()`` deadline ``seconds`` from now, never past the bound one.

    A step that keeps a deadline of its own (a walk, a re-check) takes it from
    here, so it ends with the evaluation it runs in rather than outlasting it.
    """
    local = time.monotonic() + seconds
    bound = _deadline.get()
    return local if bound is None else min(local, bound)


def evaluation_deadline_passed() -> bool:
    """Has the bound deadline passed? False with nothing bound."""
    deadline = _deadline.get()
    return deadline is not None and time.monotonic() > deadline


def check_evaluation_deadline() -> None:
    """Raise :class:`EvaluationDeadlineError` once the bound deadline has passed."""
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() > deadline:
        raise EvaluationDeadlineError("the evaluation ran past its deadline")
