"""Every deadline the secret guard's Bash evaluation keeps, set beyond any host's reach.

A test that pins an ALLOW, or compares two runs' verdicts, must not depend on how
fast the host is: crossing one of these deadlines is a fail-closed deny, so on a
loaded host the same command flips to DENY. Such a test runs under
:func:`generous_deadlines`, and a test about a deadline being hit injects the
clock (or a passed deadline) instead of relying on real slowness.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Final
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard
from claude_code_hooks_daemon.utils import link_index, link_reach, recursive_search
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

#: Far past what any judgement in the suite takes, even on a host loaded many times over.
GENEROUS_DEADLINE_SECONDS: Final[float] = 600.0

#: (module, attribute) of each deadline one Bash evaluation can cross.
_DEADLINES: Final[tuple[tuple[object, str], ...]] = (
    (sfm, "SCAN_DEADLINE_SECONDS"),
    (recursive_search, "EVALUATION_DEADLINE_SECONDS"),
    (link_reach, "DEADLINE_SECONDS"),
    (link_index, "VERIFY_DEADLINE_SECONDS"),
    # The re-check's grace is private to the guard, and is one of the deadlines a
    # judgement can cross, so it is lengthened with the rest.
    (secret_file_guard, "_RECHECK_GRACE_SECONDS"),
)


#: Each deadline's production value, read when this module is first imported.
_PRODUCTION: Final[dict[tuple[int, str], float]] = {
    (id(owner), name): getattr(owner, name) for owner, name in _DEADLINES
}


def restore_production_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set every evaluation deadline back to its production value for the rest of the test.

    For a hang guard that asserts no verdict, only that the real deadlines end the
    judgement in time, run inside a fixture that lengthened them.
    """
    for owner, name in _DEADLINES:
        monkeypatch.setattr(owner, name, _PRODUCTION[(id(owner), name)])


def _require_positive(seconds: float) -> None:
    if seconds <= 0:
        raise ValueError(f"seconds must be positive, got {seconds}")


def lengthen_deadlines(
    monkeypatch: pytest.MonkeyPatch, seconds: float = GENEROUS_DEADLINE_SECONDS
) -> None:
    """Set every evaluation deadline to ``seconds`` for the rest of the test.

    For a fixture: going through the test's own ``monkeypatch`` keeps one undo
    stack, so a test that then sets a deadline itself is restored in the right order.

    Raises:
        ValueError: If ``seconds`` is not positive.
    """
    _require_positive(seconds)
    for owner, name in _DEADLINES:
        # raising=True (the default): a renamed deadline fails here.
        monkeypatch.setattr(owner, name, seconds)


@contextmanager
def generous_deadlines(seconds: float = GENEROUS_DEADLINE_SECONDS) -> Iterator[None]:
    """Run the enclosed judgements with every evaluation deadline set to ``seconds``.

    Raises:
        ValueError: If ``seconds`` is not positive.
    """
    _require_positive(seconds)
    with ExitStack() as stack:
        for owner, name in _DEADLINES:
            # A renamed deadline fails here: patch.object refuses an absent attribute.
            stack.enter_context(patch.object(owner, name, seconds))
        yield


#: How far :class:`JumpingClock` moves: past every deadline, generous ones included.
JUMP_SECONDS: Final[float] = 10 * GENEROUS_DEADLINE_SECONDS


@dataclass
class JumpingClock:
    """``time.monotonic`` that moves past every deadline after ``jump_after`` readings.

    Stands in for an evaluation that ran out of time part way through, at a point
    the test chooses rather than one the host's speed does. Only readings on the
    thread that installed it count and jump, so a background thread cannot move it.
    A deadline already bound before the jump has passed after it; a step that keeps
    a deadline of its own, taken from the clock after the jump, has not, and so is
    the step that keeps reading the clock: :attr:`readings_after_jump` counts them.
    """

    jump_after: int
    real: Callable[[], float]
    thread: int
    readings: int = 0
    readings_after_jump: int = 0

    def __call__(self) -> float:
        if threading.get_ident() != self.thread:
            return self.real()
        self.readings += 1
        if self.readings <= self.jump_after:
            return self.real()
        self.readings_after_jump += 1
        return self.real() + JUMP_SECONDS


def jump_clock(monkeypatch: pytest.MonkeyPatch, jump_after: int) -> JumpingClock:
    """Install a :class:`JumpingClock` as ``time.monotonic`` for the rest of the test.

    Raises:
        ValueError: If ``jump_after`` is negative.
    """
    if jump_after < 0:
        raise ValueError(f"jump_after must not be negative, got {jump_after}")
    clock = JumpingClock(jump_after=jump_after, real=time.monotonic, thread=threading.get_ident())
    monkeypatch.setattr(time, "monotonic", clock)
    return clock
