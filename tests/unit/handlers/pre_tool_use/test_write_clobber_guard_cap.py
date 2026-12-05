"""The per-session path set and the decision history hold their caps (Plan 00648 Task 2.2).

The replayed session of 5,000 events plateaus in RSS once these two structures
are full, so the plateau depends on the caps staying in force.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.handler_history import DEFAULT_MAX_SIZE, HandlerHistory
from claude_code_hooks_daemon.handlers.pre_tool_use import write_clobber_guard
from claude_code_hooks_daemon.handlers.pre_tool_use.write_clobber_guard import (
    WriteClobberGuardHandler,
)

_SESSION = "cap-session"
_EXTRA = 50


@pytest.fixture(autouse=True)
def _reset_data_layer() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _read(path: str) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": _SESSION,
        "tool_name": "Read",
        "tool_input": {"file_path": path},
    }


class TestPathSetCap:
    def test_a_session_remembers_no_more_than_the_cap(self) -> None:
        handler = WriteClobberGuardHandler()
        cap = write_clobber_guard._MAX_PATHS_PER_SESSION
        for index in range(cap + _EXTRA):
            hook_input = _read(f"/nowhere/file_{index}.py")
            if handler.matches(hook_input):
                handler.handle(hook_input)
        known = handler._known_paths.get(_SESSION)
        assert known is not None
        assert len(known) == cap


class TestHistoryCap:
    def test_the_decision_history_keeps_only_its_default_size(self) -> None:
        history = HandlerHistory()
        for index in range(DEFAULT_MAX_SIZE + _EXTRA):
            history.record(
                handler_id=f"h{index}",
                event_type="PreToolUse",
                decision="allow",
                tool_name="Bash",
            )
        assert len(history._records) == DEFAULT_MAX_SIZE
