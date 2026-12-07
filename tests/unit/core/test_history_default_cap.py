"""The default HandlerHistory cap holds under a long session (Plan 00648 Task 2.2a)."""

from claude_code_hooks_daemon.constants import ToolName
from claude_code_hooks_daemon.core.handler_history import DEFAULT_MAX_SIZE, HandlerHistory


def test_default_cap_is_one_thousand_and_holds() -> None:
    history = HandlerHistory()
    assert DEFAULT_MAX_SIZE == 1000

    for index in range(DEFAULT_MAX_SIZE + 500):
        history.record(
            handler_id=f"handler-{index}",
            event_type="PreToolUse",
            decision="allow",
            tool_name=ToolName.BASH,
        )

    records = history.get_recent(DEFAULT_MAX_SIZE * 2)
    assert len(records) == DEFAULT_MAX_SIZE
    assert history.total_count == DEFAULT_MAX_SIZE + 500
    assert records[0].handler_id == f"handler-{DEFAULT_MAX_SIZE + 499}"
