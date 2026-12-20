"""The session's PATH reaches the daemon on the event socket payload (GitHub #825).

The daemon's own PATH is whatever started it (an upgrade restart, a service
manager), not the PATH of the session making the edit. The connected hook
process carries the session's environment, so the daemon reads its PATH and
stamps it as ``hooks_daemon_session_path`` for the lint gates. A value the
caller supplied is never trusted: the field is removed first.
"""

from __future__ import annotations

from typing import Any

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.daemon import server

_SESSION_PATH = "/home/u/.local/bin:/usr/bin"


class TestStampSessionPath:
    def test_the_peer_path_is_stamped(self) -> None:
        payload: dict[str, Any] = {"hook_event_name": "PostToolUse"}

        server._stamp_session_path(payload, ({"PATH": _SESSION_PATH, "TOKEN": "x"}, None))

        assert payload == {
            "hook_event_name": "PostToolUse",
            HookInputField.SESSION_PATH: _SESSION_PATH,
        }

    def test_a_forged_payload_value_is_removed_when_the_peer_has_no_path(self) -> None:
        payload: dict[str, Any] = {HookInputField.SESSION_PATH: "/tmp/evil"}

        server._stamp_session_path(payload, ({"HOME": "/home/u"}, None))

        assert HookInputField.SESSION_PATH not in payload

    def test_a_forged_payload_value_is_replaced_by_the_peer_path(self) -> None:
        payload: dict[str, Any] = {HookInputField.SESSION_PATH: "/tmp/evil"}

        server._stamp_session_path(payload, ({"PATH": _SESSION_PATH}, None))

        assert payload[HookInputField.SESSION_PATH] == _SESSION_PATH

    def test_an_unreadable_peer_stamps_nothing_and_drops_a_forged_value(self) -> None:
        payload: dict[str, Any] = {HookInputField.SESSION_PATH: "/tmp/evil"}

        server._stamp_session_path(payload, (None, "unreadable"))
        assert HookInputField.SESSION_PATH not in payload

        server._stamp_session_path(payload, None)
        assert HookInputField.SESSION_PATH not in payload

    def test_a_non_dict_payload_is_left_alone(self) -> None:
        server._stamp_session_path(["not", "a", "dict"], ({"PATH": _SESSION_PATH}, None))
