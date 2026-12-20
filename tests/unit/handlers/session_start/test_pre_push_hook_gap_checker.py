"""Tests for the pre-push hook gap checker (SessionStart advisory, issue 919)."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants import HandlerIDMeta, HandlerTag, HookInputField
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.session_start.pre_push_hook_gap_checker import (
    PrePushHookGapCheckerHandler,
)

_GAP_FUNCTION = (
    "claude_code_hooks_daemon.handlers.session_start.pre_push_hook_gap_checker.pre_push_hook_gap"
)
_GAP_MESSAGE = "core.hooksPath is /shared/hooks and its pre-push does not run the daemon hook"


def _new_session() -> dict[str, Any]:
    return {HookInputField.HOOK_EVENT_NAME: "SessionStart"}


@pytest.fixture()
def handler() -> PrePushHookGapCheckerHandler:
    return PrePushHookGapCheckerHandler()


class TestInit:
    def test_config_key(self, handler: PrePushHookGapCheckerHandler) -> None:
        assert isinstance(handler.handler_id, HandlerIDMeta)
        assert handler.handler_id.config_key == "pre_push_hook_gap_checker"

    def test_non_terminal_advisory(self, handler: PrePushHookGapCheckerHandler) -> None:
        assert handler.terminal is False
        assert HandlerTag.ADVISORY in handler.tags

    def test_priority(self, handler: PrePushHookGapCheckerHandler) -> None:
        assert handler.priority == 53


class TestMatches:
    def test_new_session_matches(self, handler: PrePushHookGapCheckerHandler) -> None:
        assert handler.matches(_new_session()) is True

    def test_resume_is_skipped(
        self, handler: PrePushHookGapCheckerHandler, tmp_path: Path
    ) -> None:
        transcript = tmp_path / "t.jsonl"
        transcript.write_text("x" * 200)
        hook_input = {**_new_session(), HookInputField.TRANSCRIPT_PATH: str(transcript)}
        assert handler.matches(hook_input) is False


class TestHandle:
    def test_silent_when_there_is_no_gap(self, handler: PrePushHookGapCheckerHandler) -> None:
        with patch(_GAP_FUNCTION, return_value=None):
            result = handler.handle(_new_session())
        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_warns_with_the_gap_message(self, handler: PrePushHookGapCheckerHandler) -> None:
        with patch(_GAP_FUNCTION, return_value=_GAP_MESSAGE):
            result = handler.handle(_new_session())
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "WARNING" in text
        assert _GAP_MESSAGE in text

    def test_acceptance_tests_present(self, handler: PrePushHookGapCheckerHandler) -> None:
        assert handler.get_acceptance_tests()
