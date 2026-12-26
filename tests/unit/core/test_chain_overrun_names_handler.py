"""#1067: a PreToolUse chain that overruns its budget names the late handler.

The deny used to read "chain: not judged in time (exceeded its 20.00s dispatch
budget)" with no handler in it, so nobody could tell which gate was slow. The
reason now says which handler was running, for how long, and which blocking
handlers never started. The decision itself is unchanged.

Deterministic: the chain's clock is manual, the slow handler advances it by a
known amount and then blocks, and the dispatcher gives up exactly when that
handler has started -- so the elapsed figure is exact on any host.
"""

import re
import threading
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.tags import HandlerTag
from claude_code_hooks_daemon.core import chain as chain_module
from claude_code_hooks_daemon.core.bounded_dispatch import BoundedDispatcher, DispatchTimeout
from claude_code_hooks_daemon.core.chain import HandlerChain, _ChainProgress
from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from tests.dispatch_timeouts import DispatchTestTimeout
from tests.unit.core.test_chain import MockHandler, _ExpiresInTheCommitDispatcher, _ManualClock

_SAFETY_BLOCKING = [HandlerTag.SAFETY, HandlerTag.BLOCKING]
_BLOCKING = [HandlerTag.BLOCKING]
_ADVISORY = [HandlerTag.ADVISORY]
_BUDGET = 0.01
_RAN_FOR = 0.5


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _ManualClock:
    """The chain's clock, frozen until a handler advances it."""
    manual = _ManualClock()
    monkeypatch.setattr(chain_module, "time", manual)
    return manual


class _SlowHandler(MockHandler):
    """Spends ``_RAN_FOR`` seconds of the manual clock, then blocks until released."""

    def __init__(
        self,
        name: str,
        clock: _ManualClock,
        started: threading.Event,
        release: threading.Event,
        **kwargs: Any,
    ) -> None:
        super().__init__(name, **kwargs)
        self._clock = clock
        self._started = started
        self._release = release

    def handle(self, hook_input: dict[str, Any]) -> HookResult:
        self.handle_called += 1
        self._clock.advance(_RAN_FOR)
        self._started.set()
        self._release.wait(timeout=DispatchTestTimeout.GENEROUS)
        return self._result


class _TakesSeconds(MockHandler):
    """Spends ``seconds`` of the manual clock and returns."""

    def __init__(self, name: str, clock: _ManualClock, seconds: float, priority: int) -> None:
        super().__init__(name, priority=priority, tags=_BLOCKING)
        self._clock = clock
        self._seconds = seconds

    def handle(self, hook_input: dict[str, Any]) -> HookResult:
        self._clock.advance(self._seconds)
        return super().handle(hook_input)


class _GiveUpWhenStarted(BoundedDispatcher[object]):
    """Runs the chain on a thread and times out once the slow handler is running."""

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        super().__init__()
        self._started = started
        self._release = release
        self._worker: threading.Thread | None = None

    def run(self, fn: Any, *, timeout: float, label: str, capacity_exempt: bool = False) -> Any:
        self._worker = threading.Thread(target=fn, daemon=True)
        self._worker.start()
        assert self._started.wait(timeout=DispatchTestTimeout.GENEROUS), "handler never started"
        return DispatchTimeout(waited=timeout)

    def finish(self) -> None:
        self._release.set()
        if self._worker is not None:
            self._worker.join(timeout=DispatchTestTimeout.GENEROUS)


def _overrun(
    clock: _ManualClock, handlers: list[MockHandler | None], budget: float = _BUDGET
) -> HookResult:
    """Run a PreToolUse chain whose ``slow`` handler is where the budget ends.

    ``None`` in ``handlers`` marks where the slow handler sits.
    """
    started = threading.Event()
    release = threading.Event()
    dispatcher = _GiveUpWhenStarted(started, release)
    chain = HandlerChain(event_type="PreToolUse")
    for handler in handlers:
        chain.add(
            handler
            if handler is not None
            else _SlowHandler(
                "slow-guard", clock, started, release, priority=20, tags=_SAFETY_BLOCKING
            )
        )
    try:
        outcome = chain.execute(
            {"tool_name": "Bash"}, deadline_seconds=budget, dispatcher=dispatcher
        )
    finally:
        dispatcher.finish()
    return outcome.result


class TestOverrunNamesTheLateHandler:
    """The deny reason says who was running and who never started."""

    def test_names_the_running_handler_with_its_elapsed_seconds(self, clock: _ManualClock) -> None:
        result = _overrun(clock, [None])

        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith("chain: not judged in time (exceeded its")
        assert "running: slow-guard (0.50s so far)" in result.reason

    def test_lists_blocking_handlers_after_it_as_not_started(self, clock: _ManualClock) -> None:
        result = _overrun(
            clock,
            [
                None,
                MockHandler("later-guard", priority=30, tags=_SAFETY_BLOCKING),
                MockHandler("later-blocker", priority=40, tags=_BLOCKING),
            ],
        )

        assert result.reason is not None
        assert "not started: later-guard, later-blocker" in result.reason

    def test_a_finished_advisory_handler_is_not_listed(self, clock: _ManualClock) -> None:
        result = _overrun(
            clock,
            [MockHandler("early-advisory", priority=10, tags=_ADVISORY), None],
        )

        assert result.reason is not None
        assert "early-advisory" not in result.reason
        assert "not started" not in result.reason

    def test_an_advisory_handler_that_never_started_is_not_listed(
        self, clock: _ManualClock
    ) -> None:
        result = _overrun(
            clock,
            [None, MockHandler("late-advisory", priority=30, tags=_ADVISORY)],
        )

        assert result.reason is not None
        assert "late-advisory" not in result.reason

    def test_the_not_started_list_is_capped_with_a_more_tail(self, clock: _ManualClock) -> None:
        later = [
            MockHandler(f"later-{index}", priority=30 + index, tags=_BLOCKING) for index in range(8)
        ]

        result = _overrun(clock, [None, *later])

        assert result.reason is not None
        match = re.search(r"not started: ([^;)]*)", result.reason)
        assert match is not None
        assert "later-0, later-1, later-2, later-3, later-4" in match.group(1)
        assert "later-5" not in result.reason
        assert "+3 more" in match.group(1)

    def test_the_slowest_finished_handlers_are_named_slowest_first(
        self, clock: _ManualClock
    ) -> None:
        """The one still running is often not the one that used up the time."""
        spent = {"a": 1.0, "b": 9.0, "c": 0.01, "d": 3.0, "e": 2.0}
        early: list[MockHandler | None] = [
            _TakesSeconds(f"early-{name}", clock, seconds, priority)
            for priority, (name, seconds) in enumerate(spent.items(), start=1)
        ]

        result = _overrun(clock, [*early, None], budget=60.0)

        assert result.reason is not None
        assert "running: slow-guard (0.50s so far)" in result.reason
        assert (
            "slowest finished: early-b (9.00s), early-d (3.00s), early-e (2.00s)" in result.reason
        )
        assert "early-a" not in result.reason

    def test_quick_finished_handlers_are_not_named(self, clock: _ManualClock) -> None:
        result = _overrun(clock, [_TakesSeconds("quick", clock, 0.01, 1), None], budget=60.0)

        assert result.reason is not None
        assert "slowest finished" not in result.reason

    def test_the_decision_is_unchanged(self, clock: _ManualClock) -> None:
        result = _overrun(clock, [None])

        assert result.decision == Decision.DENY
        assert len(result.context) == 1
        assert result.context[0].startswith("Chain not judged in time: exceeded its")
        assert "running: slow-guard" in result.context[0]

    def test_an_unknown_running_handler_is_said_not_guessed(self) -> None:
        """A budget that ends before the loop began has no handler to name."""

        class _ImmediateTimeout(BoundedDispatcher[object]):
            def run(
                self, fn: Any, *, timeout: float, label: str, capacity_exempt: bool = False
            ) -> Any:
                return DispatchTimeout(waited=timeout)

        chain = HandlerChain(event_type="PreToolUse")
        chain.add(MockHandler("guard", priority=10, tags=_SAFETY_BLOCKING))

        outcome = chain.execute(
            {"tool_name": "Bash"}, deadline_seconds=5.0, dispatcher=_ImmediateTimeout()
        )

        assert outcome.result.decision == Decision.DENY
        assert outcome.result.reason is not None
        assert outcome.result.reason.startswith("chain: not judged in time (exceeded its")
        assert "running: unknown" in outcome.result.reason

    def test_without_a_safety_blocking_handler_the_outcome_is_still_allow(
        self, clock: _ManualClock
    ) -> None:
        started = threading.Event()
        release = threading.Event()
        dispatcher = _GiveUpWhenStarted(started, release)
        chain = HandlerChain(event_type="PreToolUse")
        chain.add(_SlowHandler("slow-advisory", clock, started, release, tags=_ADVISORY))
        try:
            outcome = chain.execute(
                {"tool_name": "Bash"}, deadline_seconds=_BUDGET, dispatcher=dispatcher
            )
        finally:
            dispatcher.finish()

        assert outcome.result.decision == Decision.ALLOW


def _loop_enters(progress: _ChainProgress, count: int, at: float) -> None:
    """Record, as the handler loop does, that handler ``count`` began at ``at``."""
    progress.current = (count, at)


class _LoopAdvancesAfterTheFirstRead(_ChainProgress):
    """A live progress whose loop moves to the next handler right after a read.

    Models the run's thread entering handler 2 between the reader's reads of
    "which handler" and "when it began".
    """

    def __init__(self) -> None:
        super().__init__()
        self.advanced = False

    def __getattribute__(self, name: str) -> Any:
        value = super().__getattribute__(name)
        if name in ("entered", "current") and not super().__getattribute__("advanced"):
            self.advanced = True
            _loop_enters(self, 2, 9.0)
        return value


class TestOverrunClauseReadsOneEntry:
    """The running handler's name and its start time come from the same entry."""

    def test_the_name_and_elapsed_come_from_the_same_handler(self) -> None:
        progress = _LoopAdvancesAfterTheFirstRead()
        _loop_enters(progress, 1, 1.0)
        handlers: list[Handler] = [
            MockHandler("first-guard", priority=10, tags=_SAFETY_BLOCKING),
            MockHandler("second-guard", priority=20, tags=_SAFETY_BLOCKING),
        ]

        clause = progress.overrun_clause(handlers, 11.0)

        assert clause.startswith("running: first-guard (10.00s so far)")


class TestOverrunAfterTheLoopFinished:
    """A budget that ends in the post-decision commit has no running handler."""

    def test_the_reason_says_no_handler_is_running(self) -> None:
        dispatcher = _ExpiresInTheCommitDispatcher()
        chain = HandlerChain(event_type="PreToolUse")
        chain.add(dispatcher.commit_handler("committer", priority=10, tags=_SAFETY_BLOCKING))

        try:
            outcome = chain.execute(
                {"tool_name": "Bash"}, deadline_seconds=5.0, dispatcher=dispatcher
            )
        finally:
            dispatcher.finish()

        assert outcome.result.decision == Decision.DENY
        assert outcome.result.reason is not None
        assert outcome.result.reason.startswith("chain: not judged in time (exceeded its")
        assert "running: none (handlers done)" in outcome.result.reason
