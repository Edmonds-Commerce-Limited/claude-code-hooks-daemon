"""The daemon's REPL sighting recorder (Plan 00650 Task 5.3).

Every PreToolUse reaches the daemon, and in Code Mode the script itself
arrives as tool_name "REPL". The recorder keeps the newest sighting in one
small file, off the hot path, and skips the write while the same session is
seen again within a minute (Plan 00652: no new per-call disk writes).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import ToolName
from claude_code_hooks_daemon.constants.timeout import Timeout

NO_WAIT_SECONDS: float = 0.0  # poll once: is the recorder already idle?
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.daemon.repl_sighting import (
    REPL_SIGHTING_REFRESH_SECONDS,
    ReplSightingRecorder,
)
from claude_code_hooks_daemon.utils.code_mode import ReplSighting, read_repl_sighting

_START = 1_800_000_000.0


class _Clock:
    def __init__(self) -> None:
        self.now = _START

    def __call__(self) -> float:
        return self.now


class _Spawner:
    """Runs the background work inline, and counts it."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, work: Callable[[], None]) -> None:
        self.calls += 1
        work()


@pytest.fixture()
def clock() -> _Clock:
    return _Clock()


@pytest.fixture()
def spawner() -> _Spawner:
    return _Spawner()


def _recorder(tmp_path: Path, clock: _Clock, spawner: _Spawner) -> ReplSightingRecorder:
    return ReplSightingRecorder(dir_resolver=lambda: tmp_path, clock=clock, spawn=spawner)


def _repl(recorder: ReplSightingRecorder, session: str = "session-a") -> None:
    recorder.observe(event_type=EventType.PRE_TOOL_USE, tool_name=ToolName.REPL, session_id=session)


class TestWhatIsRecorded:
    def test_a_repl_pre_tool_use_is_recorded(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        _repl(_recorder(tmp_path, clock, spawner))

        assert read_repl_sighting(tmp_path) == ReplSighting(seen_at=_START, session_id="session-a")

    def test_another_tool_is_not_recorded(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        _recorder(tmp_path, clock, spawner).observe(
            event_type=EventType.PRE_TOOL_USE, tool_name=ToolName.BASH, session_id="s"
        )

        assert spawner.calls == 0
        assert read_repl_sighting(tmp_path) is None

    def test_another_event_is_not_recorded(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        _recorder(tmp_path, clock, spawner).observe(
            event_type=EventType.POST_TOOL_USE, tool_name=ToolName.REPL, session_id="s"
        )

        assert spawner.calls == 0

    def test_a_missing_session_id_is_recorded_empty(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        _recorder(tmp_path, clock, spawner).observe(
            event_type=EventType.PRE_TOOL_USE, tool_name=ToolName.REPL, session_id=None
        )

        sighting = read_repl_sighting(tmp_path)
        assert sighting is not None
        assert sighting.session_id == ""


class TestTheWriteIsThrottled:
    def test_the_same_session_within_a_minute_is_not_rewritten(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        recorder = _recorder(tmp_path, clock, spawner)
        _repl(recorder)
        clock.now += REPL_SIGHTING_REFRESH_SECONDS - 1
        _repl(recorder)

        assert spawner.calls == 1
        assert read_repl_sighting(tmp_path) == ReplSighting(seen_at=_START, session_id="session-a")

    def test_the_same_session_after_a_minute_is_rewritten(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        recorder = _recorder(tmp_path, clock, spawner)
        _repl(recorder)
        clock.now += REPL_SIGHTING_REFRESH_SECONDS
        _repl(recorder)

        assert spawner.calls == 2
        sighting = read_repl_sighting(tmp_path)
        assert sighting is not None
        assert sighting.seen_at == clock.now

    def test_a_different_session_is_written_at_once(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        recorder = _recorder(tmp_path, clock, spawner)
        _repl(recorder, "session-a")
        clock.now += 1
        _repl(recorder, "session-b")

        assert spawner.calls == 2
        sighting = read_repl_sighting(tmp_path)
        assert sighting is not None
        assert sighting.session_id == "session-b"


class TestAFailedWriteNeverReachesDispatch:
    def test_an_unresolvable_directory_is_logged(
        self, clock: _Clock, spawner: _Spawner, caplog: pytest.LogCaptureFixture
    ) -> None:
        def _no_context() -> Path:
            raise RuntimeError("ProjectContext not initialised")

        recorder = ReplSightingRecorder(dir_resolver=_no_context, clock=clock, spawn=spawner)
        _repl(recorder)

        assert "REPL sighting" in caplog.text

    def test_an_unwritable_directory_is_logged(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner, caplog: pytest.LogCaptureFixture
    ) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("")
        recorder = ReplSightingRecorder(dir_resolver=lambda: blocker, clock=clock, spawn=spawner)
        _repl(recorder)

        assert "REPL sighting" in caplog.text


class TestAFailedSpawnNeverReachesDispatch:
    def test_a_spawner_that_raises_returns_normally(
        self, tmp_path: Path, clock: _Clock, caplog: pytest.LogCaptureFixture
    ) -> None:
        def _no_threads(work: Callable[[], None]) -> None:
            raise RuntimeError("can't start new thread")

        recorder = ReplSightingRecorder(
            dir_resolver=lambda: tmp_path, clock=clock, spawn=_no_threads
        )
        _repl(recorder)

        assert "REPL sighting" in caplog.text
        assert recorder.wait_idle(timeout=NO_WAIT_SECONDS) is True
        assert read_repl_sighting(tmp_path) is None

    def test_the_next_call_retries_after_a_failed_spawn(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner
    ) -> None:
        fail = [True]

        def _flaky(work: Callable[[], None]) -> None:
            if fail[0]:
                fail[0] = False
                raise RuntimeError("can't start new thread")
            spawner(work)

        recorder = ReplSightingRecorder(dir_resolver=lambda: tmp_path, clock=clock, spawn=_flaky)
        _repl(recorder)
        _repl(recorder)

        assert read_repl_sighting(tmp_path) is not None


class TestAnyResolverFailureIsContained:
    def test_an_unexpected_resolver_error_is_logged_and_retried(
        self, tmp_path: Path, clock: _Clock, spawner: _Spawner, caplog: pytest.LogCaptureFixture
    ) -> None:
        calls = [0]

        def _resolver() -> Path:
            calls[0] += 1
            if calls[0] == 1:
                raise KeyError("boom")
            return tmp_path

        recorder = ReplSightingRecorder(dir_resolver=_resolver, clock=clock, spawn=spawner)
        _repl(recorder)

        assert "REPL sighting" in caplog.text
        assert recorder.wait_idle(timeout=NO_WAIT_SECONDS) is True
        _repl(recorder)
        assert read_repl_sighting(tmp_path) is not None


class TestTheDefaultSpawnIsABackgroundThread:
    def test_the_write_lands(self, tmp_path: Path) -> None:
        recorder = ReplSightingRecorder(dir_resolver=lambda: tmp_path)
        _repl(recorder)
        recorder.wait_idle(timeout=Timeout.REQUEST_DEFAULT)

        assert read_repl_sighting(tmp_path) is not None
