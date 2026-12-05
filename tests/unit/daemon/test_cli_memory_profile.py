"""Tests for ``_start_memory_profile`` (Plan 00648 Task 1.2)."""

from __future__ import annotations

import logging
import tracemalloc
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon import tracemalloc_profile as tp


@pytest.fixture(autouse=True)
def _stop_tracing(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(tp.ENABLE_ENV, raising=False)
    monkeypatch.delenv(tp.INTERVAL_ENV, raising=False)
    yield
    if tracemalloc.is_tracing():
        tracemalloc.stop()


def test_unset_starts_nothing(tmp_path: Path) -> None:
    assert cli._start_memory_profile(tmp_path) is None
    assert not tracemalloc.is_tracing()


def test_a_good_value_starts_tracing_and_returns_the_profiler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(tp.ENABLE_ENV, "1")
    profiler = cli._start_memory_profile(tmp_path)
    assert profiler is not None
    assert tracemalloc.is_tracing()
    profiler.finish()


@pytest.mark.parametrize(
    ("name", "value"),
    [(tp.ENABLE_ENV, "maybe"), (tp.INTERVAL_ENV, "abc")],
)
def test_a_bad_value_is_logged_at_error_and_nothing_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(tp.ENABLE_ENV, "1")
    monkeypatch.setenv(name, value)
    with caplog.at_level(logging.ERROR):
        assert cli._start_memory_profile(tmp_path) is None
    assert any(r.levelno == logging.ERROR and name in r.getMessage() for r in caplog.records)
    assert not tracemalloc.is_tracing()
