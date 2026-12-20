"""Both transports strip a caller-supplied session PATH and stamp the peer's (GitHub #825 review).

The legacy socket only called ``_set_peer_pid``, so on a host without a relay
the field was never stamped and a hand-made value reached the lint gates. The
stamp now sits in ``_process_request`` for a known peer, and the event-socket
handler is shown to be wired to it, not just the helper.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import DaemonConfig
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.daemon import server
from claude_code_hooks_daemon.daemon.server import HooksDaemon

_PEER_PATH = "/home/u/.sdkman/bin:/usr/bin"
_FORGED = "/tmp/evil"


class _Controller:
    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def process_request(
        self, request_data: dict[str, Any], *, arrival_time: float | None = None
    ) -> dict[str, Any]:
        self.seen.append(request_data["hook_input"])
        return {"hookSpecificOutput": {"permissionDecision": "allow"}}

    def get_health(self) -> dict[str, Any]:
        return {"status": "healthy", "handlers": {}, "stats": {}}

    def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
        return {}

    def get_mode(self) -> dict[str, Any]:
        return {"mode": "default", "custom_message": None}

    def set_mode(self, mode: Any, custom_message: str | None = None) -> bool:
        return True


def _daemon() -> tuple[HooksDaemon, _Controller]:
    controller = _Controller()
    socket_path = Path(tempfile.mkdtemp(prefix="spt-")) / "d.sock"
    daemon = HooksDaemon(config=DaemonConfig(socket_path=socket_path), controller=controller)
    return daemon, controller


def _payload() -> dict[str, Any]:
    return {
        "tool_name": "Read",
        "tool_input": {},
        HookInputField.SESSION_PATH: _FORGED,
    }


class TestLegacyTransport:
    @pytest.mark.anyio
    async def test_the_forged_value_is_removed_and_the_peer_path_stamped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(server, "process_environ", lambda pid: ({"PATH": _PEER_PATH}, None))
        daemon, controller = _daemon()
        envelope = {"event": "PreToolUse", "hook_input": _payload()}

        await daemon._process_request(json.dumps(envelope), peer=(1234, None))

        assert controller.seen[0][HookInputField.SESSION_PATH] == _PEER_PATH

    @pytest.mark.anyio
    async def test_an_unreadable_peer_leaves_no_forged_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(server, "process_environ", lambda pid: (None, "unreadable"))
        daemon, controller = _daemon()
        envelope = {"event": "PreToolUse", "hook_input": _payload()}

        await daemon._process_request(json.dumps(envelope), peer=(1234, None))

        assert HookInputField.SESSION_PATH not in controller.seen[0]

    @pytest.mark.anyio
    async def test_an_unknown_peer_pid_leaves_no_forged_value(self) -> None:
        daemon, controller = _daemon()
        envelope = {"event": "PreToolUse", "hook_input": _payload()}

        await daemon._process_request(json.dumps(envelope), peer=(None, "SO_PEERCRED failed"))

        assert HookInputField.SESSION_PATH not in controller.seen[0]


class TestEventSocketTransport:
    @pytest.mark.anyio
    async def test_the_handler_is_wired_to_the_stamp(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(server, "process_environ", lambda pid: ({"PATH": _PEER_PATH}, None))
        daemon, controller = _daemon()
        socket_path = Path(tempfile.mkdtemp(prefix="spt-")) / "e.sock"

        async def _client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await daemon._handle_event_client("PreToolUse", reader, writer)

        srv = await asyncio.start_unix_server(_client, path=str(socket_path))
        try:
            reader, writer = await asyncio.open_unix_connection(str(socket_path))
            writer.write(json.dumps(_payload()).encode())
            writer.write_eof()
            await reader.read()
            writer.close()
        finally:
            srv.close()
            await srv.wait_closed()

        assert controller.seen[0][HookInputField.SESSION_PATH] == _PEER_PATH
