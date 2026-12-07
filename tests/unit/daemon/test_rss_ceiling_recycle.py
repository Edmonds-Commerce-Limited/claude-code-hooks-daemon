"""The RSS ceiling recycles a daemon in a test without dropping a hook call (Plan 00648 Task 3.1).

A real ``HooksDaemon`` serves a real Unix socket. Its RSS reader is injected, so
the ceiling is crossed without growing real memory. The recycle is the ordinary
shutdown: a request in flight when the ceiling is crossed is still answered,
the socket is released, and the next hook call is answered by a fresh daemon on
the same path, which is what the client's lazy start does after any daemon exit.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

from tests.load_scaling import scaled_seconds

from claude_code_hooks_daemon.config.models import DaemonConfig, LogLevel, MemoryConfig
from claude_code_hooks_daemon.daemon.rss_ceiling import read_recycle_record
from claude_code_hooks_daemon.daemon.server import HooksDaemon

CEILING_MIB = 256
OVER_MIB = 900
ALLOW: dict[str, Any] = {
    "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}
}
REQUEST = (
    json.dumps({"event": "PreToolUse", "hook_input": {"tool_name": "Bash", "tool_input": {}}})
    + "\n"
).encode()


class _GatedController:
    """Holds each request until ``release`` is set, so a request can be in flight."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.answered = 0

    def process_request(
        self, request_data: dict[str, Any], *, arrival_time: float | None = None
    ) -> dict[str, Any]:
        self.entered.set()
        assert self.release.wait(timeout=scaled_seconds(20))
        self.answered += 1
        return dict(ALLOW)

    def get_health(self) -> dict[str, Any]:
        return {"status": "healthy", "handlers": {}}

    def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
        return {}

    def get_mode(self) -> dict[str, Any]:
        return {"mode": "default", "custom_message": None}

    def set_mode(self, mode: Any, custom_message: str | None = None) -> bool:
        return True


def _daemon(
    tmp_path: Path,
    controller: _GatedController,
    rss: list[int],
    ceiling: int,
    pid_file: Path | None = None,
) -> HooksDaemon:
    config = DaemonConfig(
        socket_path=tmp_path / "d.sock",
        pid_file_path=pid_file,
        idle_timeout_seconds=600,
        log_level=LogLevel.INFO,
        memory=MemoryConfig(rss_ceiling_mib=ceiling),
    )
    return HooksDaemon(
        config=config,
        controller=controller,
        untracked_dir=tmp_path / "untracked",
        rss_reader=lambda: rss[0],
        rss_check_interval=0.02,
    )


async def _call(socket_path: Path) -> dict[str, Any]:
    reader, writer = await asyncio.open_unix_connection(str(socket_path))
    writer.write(REQUEST)
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), timeout=scaled_seconds(20))
    writer.close()
    response: dict[str, Any] = json.loads(line)
    return response


def test_a_recycle_answers_the_call_in_flight_and_the_next_one_is_served(tmp_path: Path) -> None:
    socket_path = tmp_path / "d.sock"
    controller = _GatedController()
    rss = [CEILING_MIB - 1]

    async def _scenario() -> None:
        first = _daemon(tmp_path, controller, rss, CEILING_MIB)
        first_run = asyncio.create_task(first.start())
        await asyncio.wait_for(first.started_event.wait(), timeout=scaled_seconds(20))

        in_flight = asyncio.create_task(_call(socket_path))
        await asyncio.to_thread(controller.entered.wait, scaled_seconds(20))

        # The ceiling is crossed while the call is still being judged.
        rss[0] = OVER_MIB
        await asyncio.wait_for(_until_shutting_down(first), timeout=scaled_seconds(20))
        assert not first_run.done(), "the daemon must wait for the call in flight"

        controller.release.set()
        assert await in_flight == ALLOW
        await asyncio.wait_for(first_run, timeout=scaled_seconds(20))

        assert not socket_path.exists(), "the recycle releases the socket"
        record = read_recycle_record(tmp_path / "untracked")
        assert record is not None
        assert (record.rss_mib, record.ceiling_mib) == (OVER_MIB, CEILING_MIB)

        # The lazy start the client performs on the next hook call.
        rss[0] = CEILING_MIB - 1
        second = _daemon(tmp_path, controller, rss, CEILING_MIB)
        second_run = asyncio.create_task(second.start())
        await asyncio.wait_for(second.started_event.wait(), timeout=scaled_seconds(20))
        assert await _call(socket_path) == ALLOW
        await second.shutdown()
        await asyncio.wait_for(second_run, timeout=scaled_seconds(20))

    asyncio.run(_scenario())
    assert controller.answered == 2


async def _until_shutting_down(daemon: HooksDaemon) -> None:
    while not daemon._shutdown_requested:
        await asyncio.sleep(0.01)


def test_a_disabled_ceiling_never_recycles(tmp_path: Path) -> None:
    controller = _GatedController()
    controller.release.set()
    rss = [OVER_MIB]

    async def _scenario() -> None:
        daemon = _daemon(tmp_path, controller, rss, 0)
        run = asyncio.create_task(daemon.start())
        await asyncio.wait_for(daemon.started_event.wait(), timeout=scaled_seconds(20))
        await asyncio.sleep(0.2)
        assert not run.done()
        assert await _call(tmp_path / "d.sock") == ALLOW
        await daemon.shutdown()
        await asyncio.wait_for(run, timeout=scaled_seconds(20))

    asyncio.run(_scenario())
    assert read_recycle_record(tmp_path / "untracked") is None


def test_a_recycling_daemon_leaves_the_paths_before_it_drains_so_a_successor_serves(
    tmp_path: Path,
) -> None:
    """The socket and PID file go BEFORE the drain, so no client meets a live PID with no listener.

    Once they are gone, a hook call goes through the lazy start and a successor
    daemon binds the same path while the old one still finishes its request;
    the old daemon's exit must not take the successor's socket or PID file.
    """
    socket_path = tmp_path / "d.sock"
    pid_file = tmp_path / "d.pid"
    old_controller = _GatedController()
    new_controller = _GatedController()
    new_controller.release.set()
    rss = [CEILING_MIB - 1]

    async def _scenario() -> None:
        old = _daemon(tmp_path, old_controller, rss, CEILING_MIB, pid_file)
        old_run = asyncio.create_task(old.start())
        await asyncio.wait_for(old.started_event.wait(), timeout=scaled_seconds(20))
        # The PID file names its owner; both daemons share this process, so the
        # old one owns it by this pid and the successor's "2" is not the old one's.
        pid_file.write_text(str(os.getpid()))

        in_flight = asyncio.create_task(_call(socket_path))
        await asyncio.to_thread(old_controller.entered.wait, scaled_seconds(20))

        rss[0] = OVER_MIB
        await asyncio.wait_for(_until_shutting_down(old), timeout=scaled_seconds(20))
        assert not old_run.done(), "the old daemon is still draining its call"
        assert not socket_path.exists(), "a draining daemon must not be found at the socket"
        assert not pid_file.exists(), "a draining daemon must not be found by its PID file"

        # The lazy start a hook call performs: it gets a daemon, not a refusal.
        rss_new = [CEILING_MIB - 1]
        new = _daemon(tmp_path, new_controller, rss_new, CEILING_MIB, pid_file)
        new_run = asyncio.create_task(new.start())
        await asyncio.wait_for(new.started_event.wait(), timeout=scaled_seconds(20))
        pid_file.write_text("2")
        assert await _call(socket_path) == ALLOW

        old_controller.release.set()
        assert await in_flight == ALLOW
        await asyncio.wait_for(old_run, timeout=scaled_seconds(20))

        assert socket_path.exists(), "the old daemon's exit must not remove its successor's socket"
        assert pid_file.read_text() == "2", "nor its successor's PID file"
        assert await _call(socket_path) == ALLOW
        await new.shutdown()
        await asyncio.wait_for(new_run, timeout=scaled_seconds(20))

    asyncio.run(_scenario())
