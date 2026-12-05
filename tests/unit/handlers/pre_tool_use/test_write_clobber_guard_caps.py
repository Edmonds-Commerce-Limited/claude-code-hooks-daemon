"""The per-session path set and the session map stay bounded (Plan 00648 Task 2.2a)."""

from __future__ import annotations

from typing import Any

from claude_code_hooks_daemon.handlers.pre_tool_use import write_clobber_guard
from claude_code_hooks_daemon.handlers.pre_tool_use.write_clobber_guard import (
    WriteClobberGuardHandler,
)


def _read(path: str, session: str) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": session,
        "tool_name": "Read",
        "tool_input": {"file_path": path},
    }


def test_paths_per_session_stop_at_the_cap() -> None:
    handler = WriteClobberGuardHandler()
    cap = write_clobber_guard._MAX_PATHS_PER_SESSION
    assert cap == 2_000

    for index in range(cap + 300):
        handler._record(_read(f"/p/{index}", "s1"), f"/p/{index}")

    known = handler._known_paths.get("s1")
    assert known is not None
    assert len(known) == cap


def test_tracked_sessions_stop_at_the_cap() -> None:
    handler = WriteClobberGuardHandler()
    cap = write_clobber_guard._MAX_TRACKED_SESSIONS

    for index in range(cap + 10):
        handler._record(_read("/p/a", f"s{index}"), "/p/a")

    assert len(handler._known_paths) == cap
