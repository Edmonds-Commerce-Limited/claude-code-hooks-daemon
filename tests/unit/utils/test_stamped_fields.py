"""What the daemon adds to a hook input stays out of captures and debug logs (GitHub #986)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.router import EventRouter
from claude_code_hooks_daemon.daemon.payload_capture import capture_payload
from claude_code_hooks_daemon.utils.stamped_fields import STAMPED_FIELDS, as_sent

_SENT = {"session_id": "11111111-1111-1111-1111-111111111111", "tool_name": "Bash"}
_PATH = "/home/somebody/.local/bin:/usr/bin"
_STAMPED = {**_SENT, **dict.fromkeys(STAMPED_FIELDS, _PATH)}


def test_only_the_added_fields_are_left_out() -> None:
    before = dict(_STAMPED)
    assert as_sent(_STAMPED) == _SENT
    assert before == _STAMPED


def test_a_new_field_of_the_daemon_cannot_be_forgotten() -> None:
    """Its own fields carry one of these prefixes; none that Claude Code sends does."""
    fields = [value for name, value in vars(HookInputField).items() if name.isupper()]
    own = {
        field for field in fields if field.startswith(("hooks_daemon_", "teamchat_", "terminal_"))
    }
    assert own == STAMPED_FIELDS


def test_a_capture_holds_what_claude_code_sent(tmp_path: Path) -> None:
    written = capture_payload(
        enabled=True, events=[], capture_dir=tmp_path, event="PreToolUse", hook_input=dict(_STAMPED)
    )
    assert written is not None
    assert json.loads(written.read_text(encoding="utf-8")) == _SENT


def test_the_router_debug_log_does_not_hold_them(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="claude_code_hooks_daemon.core.router"):
        EventRouter().route(EventType.PRE_TOOL_USE, dict(_STAMPED))
    assert "PRE_TOOL_USE hook_input" in caplog.text
    assert "tool_name" in caplog.text
    assert _PATH not in caplog.text
