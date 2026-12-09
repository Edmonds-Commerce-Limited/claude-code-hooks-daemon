"""Plan 00652 H4: the event-socket path hands the decoded envelope over without a round trip.

The per-event socket parsed the payload, re-encoded the envelope, and had
``_process_request`` decode it again. It now passes the decoded envelope; these
tests pin that the decoded form gets exactly the string form's answer, and that
the event socket reads the peer's environment once for every stamp.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import DaemonConfig
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.daemon import server
from claude_code_hooks_daemon.daemon.server import HooksDaemon
from claude_code_hooks_daemon.utils.cron_hosts import HOSTNAME_OVERRIDE_ENV_VARS

_PAYLOAD_DIR = Path(__file__).resolve().parents[3] / "scripts" / "perf" / "payloads"
_PAYLOAD_NAMES = sorted(path.stem for path in _PAYLOAD_DIR.glob("*.json"))
_PEER_HOSTNAME = "peer-host"
_RUNTIME = "/run/teamchat/a"
_KIT = "/opt/teamchat-kit"


class _RecordingController:
    """A new-protocol controller that records each request and answers per tool."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def process_request(
        self, request_data: dict[str, Any], *, arrival_time: float | None = None
    ) -> dict[str, Any]:
        self.requests.append(copy.deepcopy(request_data))
        tool = request_data["hook_input"].get("tool_name")
        decision = "deny" if tool == "Write" else "allow"
        return {"hookSpecificOutput": {"permissionDecision": decision, "tool": tool}}

    def get_health(self) -> dict[str, Any]:
        return {"status": "healthy", "handlers": {}}

    def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
        return {}

    def get_mode(self) -> dict[str, Any]:
        return {"mode": "default", "custom_message": None}

    def set_mode(self, mode: Any, custom_message: str | None = None) -> bool:
        return True


def _daemon(controller: Any) -> HooksDaemon:
    socket_path = Path(tempfile.mkdtemp(prefix="h4-")) / "d.sock"
    return HooksDaemon(config=DaemonConfig(socket_path=socket_path), controller=controller)


def _envelope(name: str) -> dict[str, Any]:
    raw = (_PAYLOAD_DIR / f"{name}.json").read_text().replace("${PROJECT}", "/project")
    envelope: dict[str, Any] = json.loads(raw)
    return envelope


class TestDecodedEnvelopeMatchesString:
    """The decoded form of a request gets exactly the string form's answer."""

    def test_the_standard_payloads_exist(self) -> None:
        assert _PAYLOAD_NAMES

    @pytest.mark.anyio
    @pytest.mark.parametrize("name", _PAYLOAD_NAMES)
    async def test_same_response_and_same_request_seen(self, name: str) -> None:
        envelope = _envelope(name)
        via_string = _RecordingController()
        via_dict = _RecordingController()

        from_string = await _daemon(via_string)._process_request(json.dumps(envelope))
        from_dict = await _daemon(via_dict)._process_request(copy.deepcopy(envelope))

        assert from_dict == from_string
        assert via_dict.requests == via_string.requests

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "envelope",
        [
            {"hook_input": {"tool_name": "Read"}},
            {"event": "PreToolUse"},
            {"event": "PreToolUse", "hook_input": {}, "request_id": "r-1"},
        ],
    )
    async def test_missing_fields_answer_the_same(self, envelope: dict[str, Any]) -> None:
        daemon = _daemon(_RecordingController())

        from_string = await daemon._process_request(json.dumps(envelope))
        from_dict = await daemon._process_request(copy.deepcopy(envelope))

        assert from_dict == from_string
        assert "error" in from_dict

    @pytest.mark.anyio
    async def test_request_id_is_echoed_from_a_decoded_envelope(self) -> None:
        envelope = {**_envelope("read"), "request_id": "req-9"}

        result = await _daemon(_RecordingController())._process_request(envelope)

        assert result["request_id"] == "req-9"


async def _serve_one(daemon: HooksDaemon, body: bytes) -> bytes:
    socket_path = Path(tempfile.mkdtemp(prefix="h4-")) / "e.sock"

    async def _client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await daemon._handle_event_client("PreToolUse", reader, writer)

    srv = await asyncio.start_unix_server(_client, path=str(socket_path))
    try:
        reader, writer = await asyncio.open_unix_connection(str(socket_path))
        writer.write(body)
        writer.write_eof()
        answer = await reader.read()
        writer.close()
        return answer
    finally:
        srv.close()
        await srv.wait_closed()


class TestEventSocketHandsOverTheDecodedEnvelope:
    """The event socket passes ``_process_request`` a dict, stamped from one environ read."""

    @pytest.mark.anyio
    async def test_one_environ_read_and_a_decoded_envelope(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reads: list[int] = []
        handed_over: list[Any] = []

        def _read(pid: int) -> tuple[dict[str, str] | None, str | None]:
            reads.append(pid)
            return {
                HOSTNAME_OVERRIDE_ENV_VARS[0]: _PEER_HOSTNAME,
                server.TEAMCHAT_RUNTIME_ENV_VAR: _RUNTIME,
                server.TEAMCHAT_KIT_ENV_VAR: _KIT,
            }, None

        async def _reply(self: HooksDaemon, request_data: Any, **kwargs: Any) -> dict[str, Any]:
            handed_over.append(request_data)
            return {"hookSpecificOutput": {"permissionDecision": "allow"}}

        monkeypatch.setattr(server, "process_environ", _read)
        monkeypatch.setattr(HooksDaemon, "_process_request", _reply)
        hook_input = _envelope("read")["hook_input"]

        answer = await _serve_one(_daemon(_RecordingController()), json.dumps(hook_input).encode())

        assert json.loads(answer) == {"hookSpecificOutput": {"permissionDecision": "allow"}}
        assert reads == [os.getpid()]
        (request,) = handed_over
        assert isinstance(request, dict)
        assert request["event"] == "PreToolUse"
        stamped = request["hook_input"]
        assert stamped[HookInputField.SESSION_HOSTNAME] == _PEER_HOSTNAME
        assert stamped[HookInputField.TEAMCHAT_RUNTIME] == _RUNTIME
        assert stamped[HookInputField.TEAMCHAT_KIT] == _KIT
        assert stamped[HookInputField.PEER_PID] == os.getpid()
        assert stamped["tool_input"] == hook_input["tool_input"]
