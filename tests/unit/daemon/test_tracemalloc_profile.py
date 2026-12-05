"""Tests for the opt-in tracemalloc profile (Plan 00648 Task 1.2)."""

from __future__ import annotations

import time
import tracemalloc
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon import tracemalloc_profile as tp


@pytest.fixture(autouse=True)
def _stop_tracing() -> Iterator[None]:
    """Leave tracemalloc as each test found it: off."""
    yield
    if tracemalloc.is_tracing():
        tracemalloc.stop()


class TestOffByDefault:
    """With the variable unset or false the module does nothing at all."""

    def test_unset_returns_none_and_does_not_trace(self, tmp_path: Path) -> None:
        assert tp.start_if_enabled(tmp_path, {}) is None
        assert not tracemalloc.is_tracing()

    @pytest.mark.parametrize("value", ["", "0", "false", "no", "off"])
    def test_falsey_values_stay_off(self, tmp_path: Path, value: str) -> None:
        assert tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: value}) is None
        assert not tracemalloc.is_tracing()

    def test_unrecognised_value_fails_loudly(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match=tp.ENABLE_ENV):
            tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "maybe"})


class TestEnabled:
    """With the variable set the profiler traces and writes snapshots."""

    def test_enabled_starts_tracing_under_the_untracked_dir(self, tmp_path: Path) -> None:
        profiler = tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "1"})
        assert profiler is not None
        assert tracemalloc.is_tracing()
        assert profiler.out_dir == tmp_path / "untracked" / tp.SNAPSHOT_DIRNAME
        profiler.stop()
        assert not tracemalloc.is_tracing()

    def test_dump_writes_a_loadable_snapshot(self, tmp_path: Path) -> None:
        profiler = tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "true"})
        assert profiler is not None
        held = [bytes(1000) for _ in range(50)]
        written = profiler.dump()
        assert held
        assert written.parent == profiler.out_dir
        loaded = tracemalloc.Snapshot.load(str(written))
        assert loaded.statistics("lineno")
        profiler.stop()

    def test_successive_dumps_do_not_overwrite(self, tmp_path: Path) -> None:
        profiler = tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "1"})
        assert profiler is not None
        first = profiler.dump()
        second = profiler.dump()
        assert first != second
        assert first.exists() and second.exists()
        profiler.stop()

    def test_interval_thread_dumps_without_a_request(self, tmp_path: Path) -> None:
        env = {tp.ENABLE_ENV: "1", tp.INTERVAL_ENV: "0.05"}
        profiler = tp.start_if_enabled(tmp_path, env)
        assert profiler is not None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not list(profiler.out_dir.glob("*.snap")):
            time.sleep(0.02)
        profiler.stop()
        assert list(profiler.out_dir.glob("*.snap"))

    @pytest.mark.parametrize("value", ["abc", "-1", "0"])
    def test_bad_interval_fails_loudly(self, tmp_path: Path, value: str) -> None:
        with pytest.raises(ValueError, match=tp.INTERVAL_ENV):
            tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "1", tp.INTERVAL_ENV: value})
        assert not tracemalloc.is_tracing()


class TestBadPath:
    """An unwritable snapshot path fails loudly and never kills the caller."""

    def test_dump_to_a_path_that_is_a_file_raises(self, tmp_path: Path) -> None:
        (tmp_path / "untracked").write_text("not a directory", encoding="utf-8")
        profiler = tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "1"})
        assert profiler is not None
        with pytest.raises(tp.SnapshotDumpError, match="untracked"):
            profiler.dump()
        profiler.stop()

    def test_interval_thread_survives_a_failed_dump(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / "untracked").write_text("not a directory", encoding="utf-8")
        env = {tp.ENABLE_ENV: "1", tp.INTERVAL_ENV: "0.02"}
        profiler = tp.start_if_enabled(tmp_path, env)
        assert profiler is not None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "Snapshot dump failed" not in caplog.text:
            time.sleep(0.02)
        assert profiler.is_running
        profiler.stop()
        assert "Snapshot dump failed" in caplog.text


class TestStop:
    """stop() is safe to call twice."""

    def test_stop_twice(self, tmp_path: Path) -> None:
        profiler = tp.start_if_enabled(tmp_path, {tp.ENABLE_ENV: "1"})
        assert profiler is not None
        profiler.stop()
        profiler.stop()
        assert not profiler.is_running
