"""Plan 00652 Task 2.3: the daemon shows which path each call arrived through.

A silent permanent fallback to the bash forwarder would hide the win of the
relay-direct hook command. The daemon counts every judged call by arrival
path and ``status`` (the health action) reports the share that came through
the forwarder.

Arrival, by what the daemon can see:

- the legacy socket (an enveloped request) is the bash forwarder's own path;
- an event socket whose peer carries ``HOOKS_DAEMON_RELAY_DAEMON_ROOT`` was
  started by the forwarder's relay guard (it is the guard that sets it);
- an event socket whose peer does not carry it was started by a settings
  command calling the relay directly;
- a peer whose environment cannot be read is unclassified, counted on its own.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import DaemonConfig
from claude_code_hooks_daemon.constants.protocol import RELAY_DAEMON_ROOT_ENV
from claude_code_hooks_daemon.daemon import server
from claude_code_hooks_daemon.daemon.arrival_path import (
    ArrivalCounter,
    ArrivalPath,
    classify_event_socket_peer,
    forwarder_share_line,
)
from claude_code_hooks_daemon.daemon.server import HooksDaemon


class TestClassify:
    def test_the_guard_marker_means_forwarder(self) -> None:
        environ = ({RELAY_DAEMON_ROOT_ENV: "/p/.claude/hooks-daemon", "PATH": "/bin"}, None)
        assert classify_event_socket_peer(environ) is ArrivalPath.FORWARDER

    def test_no_marker_means_direct(self) -> None:
        assert classify_event_socket_peer(({"PATH": "/bin"}, None)) is ArrivalPath.DIRECT

    def test_an_empty_marker_is_not_a_marker(self) -> None:
        environ = ({RELAY_DAEMON_ROOT_ENV: ""}, None)
        assert classify_event_socket_peer(environ) is ArrivalPath.DIRECT

    @pytest.mark.parametrize("environ", [None, (None, "cannot read the environment of pid 4")])
    def test_an_unreadable_peer_is_unknown(
        self, environ: tuple[dict[str, str] | None, str | None] | None
    ) -> None:
        assert classify_event_socket_peer(environ) is ArrivalPath.UNKNOWN


class TestCounter:
    def test_starts_empty_with_no_share(self) -> None:
        assert ArrivalCounter().to_dict() == {
            "via_forwarder": 0,
            "direct": 0,
            "unknown": 0,
            "forwarder_share": None,
        }

    def test_counts_each_path_and_reports_the_forwarder_share(self) -> None:
        counter = ArrivalCounter()
        for path in (ArrivalPath.FORWARDER, ArrivalPath.FORWARDER, ArrivalPath.DIRECT):
            counter.record(path)
        counter.record(ArrivalPath.UNKNOWN)
        assert counter.to_dict() == {
            "via_forwarder": 2,
            "direct": 1,
            "unknown": 1,
            "forwarder_share": 0.5,
        }

    def test_share_line_is_none_before_any_call(self) -> None:
        assert forwarder_share_line(ArrivalCounter().to_dict()) is None

    def test_share_line_names_the_count_the_total_and_the_percentage(self) -> None:
        counter = ArrivalCounter()
        for _ in range(3):
            counter.record(ArrivalPath.FORWARDER)
        counter.record(ArrivalPath.DIRECT)
        line = forwarder_share_line(counter.to_dict())
        assert line is not None
        assert "3 of 4" in line and "75%" in line and "forwarder" in line

    def test_share_line_tolerates_an_older_daemon_without_the_field(self) -> None:
        assert forwarder_share_line({}) is None


def _daemon() -> HooksDaemon:
    class _Controller:
        def process_request(
            self, request_data: dict[str, Any], *, arrival_time: float | None = None
        ) -> dict[str, Any]:
            return {"hookSpecificOutput": {"permissionDecision": "allow"}}

        def get_health(self) -> dict[str, Any]:
            return {"status": "healthy", "handlers": {}, "stats": {}}

        def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
            return {}

        def get_mode(self) -> dict[str, Any]:
            return {"mode": "default", "custom_message": None}

        def set_mode(self, mode: Any, custom_message: str | None = None) -> bool:
            return True

    socket_path = Path(tempfile.mkdtemp(prefix="arr-")) / "d.sock"
    return HooksDaemon(config=DaemonConfig(socket_path=socket_path), controller=_Controller())


async def _event_call(daemon: HooksDaemon) -> None:
    socket_path = Path(tempfile.mkdtemp(prefix="arr-")) / "e.sock"

    async def _client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await daemon._handle_event_client("PreToolUse", reader, writer)

    srv = await asyncio.start_unix_server(_client, path=str(socket_path))
    try:
        reader, writer = await asyncio.open_unix_connection(str(socket_path))
        writer.write(json.dumps({"tool_name": "Read", "tool_input": {}}).encode())
        writer.write_eof()
        await reader.read()
        writer.close()
    finally:
        srv.close()
        await srv.wait_closed()


def _arrivals(daemon: HooksDaemon) -> dict[str, Any]:
    response = daemon._handle_system_request({"action": "health"}, None)
    arrivals: dict[str, Any] = response["result"]["arrival_paths"]
    return arrivals


class TestDaemonCountsArrivals:
    @pytest.mark.anyio
    async def test_event_socket_call_from_the_guard_counts_as_forwarder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            server, "process_environ", lambda pid: ({RELAY_DAEMON_ROOT_ENV: "/p"}, None)
        )
        daemon = _daemon()
        await _event_call(daemon)
        assert _arrivals(daemon)["via_forwarder"] == 1
        assert _arrivals(daemon)["forwarder_share"] == 1.0

    @pytest.mark.anyio
    async def test_event_socket_call_without_the_marker_counts_as_direct(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(server, "process_environ", lambda pid: ({"PATH": "/bin"}, None))
        daemon = _daemon()
        await _event_call(daemon)
        arrivals = _arrivals(daemon)
        assert arrivals["direct"] == 1 and arrivals["via_forwarder"] == 0
        assert arrivals["forwarder_share"] == 0.0

    @pytest.mark.anyio
    async def test_unreadable_peer_environment_counts_as_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(server, "process_environ", lambda pid: (None, "unreadable"))
        daemon = _daemon()
        await _event_call(daemon)
        assert _arrivals(daemon)["unknown"] == 1

    @pytest.mark.anyio
    async def test_legacy_socket_call_without_peer_credentials_is_still_counted(self) -> None:
        """SO_PEERCRED failing must not drop the call: the legacy socket is the forwarder's."""
        daemon = _daemon()
        envelope = {"event": "PreToolUse", "hook_input": {"tool_name": "Read", "tool_input": {}}}
        await daemon._process_request(
            json.dumps(envelope), peer=(None, "SO_PEERCRED query failed: boom")
        )
        arrivals = _arrivals(daemon)
        assert arrivals["via_forwarder"] == 1
        assert sum(arrivals[k] for k in ("via_forwarder", "direct", "unknown")) == 1

    @pytest.mark.anyio
    async def test_a_leaked_daemon_root_marker_counts_a_direct_call_as_forwarder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Documented limit: the marker is tested for presence, not compared with the root."""
        monkeypatch.setattr(
            server,
            "process_environ",
            lambda pid: ({RELAY_DAEMON_ROOT_ENV: "/some/other/root"}, None),
        )
        daemon = _daemon()
        await _event_call(daemon)
        assert _arrivals(daemon)["via_forwarder"] == 1

    @pytest.mark.anyio
    async def test_legacy_socket_event_counts_as_forwarder_and_system_calls_do_not(self) -> None:
        daemon = _daemon()
        envelope = {"event": "PreToolUse", "hook_input": {"tool_name": "Read", "tool_input": {}}}
        await daemon._process_request(json.dumps(envelope), peer=(1234, None))
        await daemon._process_request(
            json.dumps({"event": "_system", "hook_input": {"action": "health"}}), peer=(1234, None)
        )
        arrivals = _arrivals(daemon)
        assert arrivals["via_forwarder"] == 1
        assert arrivals["direct"] == 0
