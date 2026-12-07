"""A shutdown does not wait on a client connection past the close grace (Plan 00648 Task 3.1 review).

``Server.wait_closed()`` (Python 3.12+) waits for every open connection with no
deadline, so one client that never hangs up would hold a draining daemon past its
draining marker's life. The daemon aborts what is still open once the grace ends.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys
import tempfile
import time
from pathlib import Path
from typing import cast

import pytest
from tests.load_scaling import scaled_seconds

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.server import close_listeners_within


async def _abort_an_open_connection() -> tuple[int, float]:
    writers: set[asyncio.StreamWriter] = set()
    entered = asyncio.Event()

    async def hold(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers.add(writer)
        entered.set()
        try:
            await reader.read()
        finally:
            writers.discard(writer)
            writer.close()

    with tempfile.TemporaryDirectory(prefix="hd-cl-") as tmp:
        server = await asyncio.start_unix_server(hold, path=str(Path(tmp) / "s.sock"))
        _reader, client = await asyncio.open_unix_connection(str(Path(tmp) / "s.sock"))
        await entered.wait()
        started = time.monotonic()
        aborted = await close_listeners_within([server], writers, 0.2)
        elapsed = time.monotonic() - started
        client.close()
    return aborted, elapsed


@pytest.mark.skipif(
    sys.version_info < (3, 12), reason="wait_closed() waits for connections from 3.12"
)
def test_open_connection_is_aborted_after_the_grace(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        aborted, elapsed = asyncio.run(_abort_an_open_connection())
    assert aborted == 1
    assert elapsed < scaled_seconds(5.0)
    assert "aborted 1" in caplog.text


class _NeverCloses:
    """A listener whose ``wait_closed`` never completes, whatever is aborted."""

    def close(self) -> None:
        return None

    async def wait_closed(self) -> None:
        await asyncio.Event().wait()


def test_the_wait_after_the_abort_is_bounded(caplog: pytest.LogCaptureFixture) -> None:
    """The whole call takes at most the close grace plus the abort wait."""
    grace, abort_wait = 0.2, 0.2
    stuck = cast("asyncio.Server", _NeverCloses())

    async def scenario() -> float:
        started = time.monotonic()
        await close_listeners_within([stuck], set(), grace, abort_wait)
        return time.monotonic() - started

    with caplog.at_level(logging.ERROR):
        elapsed = asyncio.run(scenario())
    assert elapsed < grace + abort_wait + scaled_seconds(1.0)
    assert "still not closed" in caplog.text


def test_the_default_abort_wait_is_the_term_the_drain_bound_counts() -> None:
    default = inspect.signature(close_listeners_within).parameters["abort_wait_seconds"].default
    assert default == Timeout.DAEMON_ABORT_WAIT


def test_no_open_connection_closes_without_abort() -> None:
    async def scenario() -> int:
        with tempfile.TemporaryDirectory(prefix="hd-cl-") as tmp:
            server = await asyncio.start_unix_server(
                lambda r, w: None, path=str(Path(tmp) / "s.sock")
            )
            return await close_listeners_within([server], set(), 0.2)

    assert asyncio.run(scenario()) == 0
