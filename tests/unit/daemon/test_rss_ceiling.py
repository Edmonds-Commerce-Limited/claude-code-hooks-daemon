"""The RSS ceiling check, its recycle record and its status lines (Plan 00648 Task 3.1)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon import rss_ceiling
from claude_code_hooks_daemon.daemon.rss_ceiling import (
    RECYCLE_RECORD_FILENAME,
    RecycleRecord,
    read_recycle_record,
    rss_ceiling_status_lines,
    watch_rss_ceiling,
    write_recycle_record,
)

CEILING_MIB = 768
QUIET_WINDOW_SECONDS = 0.1


def test_under_or_at_the_ceiling_nothing_is_recycled(tmp_path: Path) -> None:
    recycled: list[RecycleRecord] = []

    async def _recycle(record: RecycleRecord) -> None:
        recycled.append(record)

    async def _run() -> None:
        watch = watch_rss_ceiling(
            CEILING_MIB, lambda: CEILING_MIB, 0.001, _recycle, tmp_path, lambda: "now"
        )
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(watch, timeout=QUIET_WINDOW_SECONDS)

    asyncio.run(_run())
    assert recycled == []
    assert read_recycle_record(tmp_path) is None


def test_current_rss_mib_reads_this_process() -> None:
    value = rss_ceiling.current_rss_mib()
    # Linux CI has /proc; where it is absent the reader says so with None.
    assert value is None or value > 0


def test_the_recycle_record_round_trips(tmp_path: Path) -> None:
    record = RecycleRecord(rss_mib=801, ceiling_mib=CEILING_MIB, recycled_at="2026-12-05T10:00:00Z")
    write_recycle_record(tmp_path, record)
    assert (tmp_path / RECYCLE_RECORD_FILENAME).is_file()
    assert read_recycle_record(tmp_path) == record


def test_no_record_reads_as_none(tmp_path: Path) -> None:
    assert read_recycle_record(tmp_path) is None


def test_a_corrupt_record_is_refused(tmp_path: Path) -> None:
    (tmp_path / RECYCLE_RECORD_FILENAME).write_text("{not json")
    with pytest.raises(ValueError):
        read_recycle_record(tmp_path)


def test_a_record_with_the_wrong_shape_is_refused(tmp_path: Path) -> None:
    (tmp_path / RECYCLE_RECORD_FILENAME).write_text(json.dumps({"rss_mib": "many"}))
    with pytest.raises(ValueError):
        read_recycle_record(tmp_path)


def test_status_lines_say_when_the_record_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / RECYCLE_RECORD_FILENAME).write_text("{not json")
    lines = rss_ceiling_status_lines(CEILING_MIB, tmp_path)
    assert lines[0] == "RSS ceiling: 768 MiB"
    assert lines[1].startswith("Last RSS recycle: record unreadable")


def test_status_lines_show_the_ceiling_and_no_recycle(tmp_path: Path) -> None:
    assert rss_ceiling_status_lines(CEILING_MIB, tmp_path) == ["RSS ceiling: 768 MiB"]


def test_status_lines_show_a_disabled_ceiling(tmp_path: Path) -> None:
    assert rss_ceiling_status_lines(0, tmp_path) == ["RSS ceiling: disabled"]


def test_status_lines_show_the_last_recycle(tmp_path: Path) -> None:
    write_recycle_record(
        tmp_path,
        RecycleRecord(rss_mib=801, ceiling_mib=CEILING_MIB, recycled_at="2026-12-05T10:00:00Z"),
    )
    assert rss_ceiling_status_lines(CEILING_MIB, tmp_path) == [
        "RSS ceiling: 768 MiB",
        "Last RSS recycle: 2026-12-05T10:00:00Z at 801 MiB (ceiling 768 MiB)",
    ]


def test_the_watch_requests_a_recycle_once_over_the_ceiling(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    readings = iter([100, 200, 900])
    recycled: list[RecycleRecord] = []

    async def _recycle(record: RecycleRecord) -> None:
        recycled.append(record)

    async def _run() -> None:
        await watch_rss_ceiling(
            CEILING_MIB, lambda: next(readings), 0.001, _recycle, tmp_path, lambda: "now"
        )

    with caplog.at_level(logging.WARNING, logger=rss_ceiling.logger.name):
        asyncio.run(_run())

    assert recycled == [RecycleRecord(rss_mib=900, ceiling_mib=CEILING_MIB, recycled_at="now")]
    assert read_recycle_record(tmp_path) == recycled[0]
    warning = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert "900" in warning.getMessage() and "768" in warning.getMessage()


def test_a_daemon_already_over_the_ceiling_at_its_first_check_does_not_recycle(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A fresh daemon over the ceiling would only recycle into another one, forever."""
    readings = 0

    def _reader() -> int:
        nonlocal readings
        readings += 1
        return 900

    async def _recycle(record: RecycleRecord) -> None:
        raise AssertionError("a daemon over the ceiling from the start must not recycle")

    async def _run() -> None:
        await watch_rss_ceiling(CEILING_MIB, _reader, 0.001, _recycle, tmp_path, lambda: "now")

    with caplog.at_level(logging.ERROR, logger=rss_ceiling.logger.name):
        asyncio.run(_run())

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "900" in errors[0].getMessage() and "768" in errors[0].getMessage()
    assert readings == 1, "the watch stops instead of polling on"
    assert read_recycle_record(tmp_path) is None


def test_the_watch_is_inert_when_rss_cannot_be_read(caplog: pytest.LogCaptureFixture) -> None:
    async def _recycle(record: RecycleRecord) -> None:
        raise AssertionError("an unreadable RSS must never recycle")

    async def _run() -> None:
        await watch_rss_ceiling(CEILING_MIB, lambda: None, 0.001, _recycle, None, lambda: "now")

    with caplog.at_level(logging.INFO, logger=rss_ceiling.logger.name):
        asyncio.run(_run())

    assert any("inert" in r.getMessage() for r in caplog.records)


def test_the_watch_does_nothing_when_disabled() -> None:
    async def _recycle(record: RecycleRecord) -> None:
        raise AssertionError("a disabled ceiling must never recycle")

    asyncio.run(watch_rss_ceiling(0, lambda: 10**6, 0.001, _recycle, None, lambda: "now"))


def test_status_helper_reports_the_configured_ceiling(tmp_path: Path) -> None:
    from unittest.mock import MagicMock, patch

    from claude_code_hooks_daemon.daemon import cli

    config = MagicMock()
    config.daemon.memory.rss_ceiling_mib = 512
    with (
        patch.object(cli.Config, "find_and_load", return_value=config),
        patch.object(cli, "_daemon_untracked_dir", return_value=tmp_path),
    ):
        assert cli._rss_ceiling_status_lines(tmp_path) == ["RSS ceiling: 512 MiB"]


def test_status_helper_says_so_when_the_config_is_missing(tmp_path: Path) -> None:
    from unittest.mock import patch

    from claude_code_hooks_daemon.daemon import cli

    with patch.object(cli.Config, "find_and_load", side_effect=FileNotFoundError("none")):
        assert cli._rss_ceiling_status_lines(tmp_path) == [
            "RSS ceiling: unknown (config unreadable)"
        ]
