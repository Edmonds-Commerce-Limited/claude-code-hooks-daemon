"""The two guards named in GitHub #999 declare why a give-up deny did not judge the call.

Each denies a command whose words it could not place (a ResolutionFailedError).
That deny now carries ``DenyCause.WORD_PLACEMENT_UNRESOLVED``, which the verdict
log records, so the cause survives the daemon and needs no CLI to read.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.flaggable_content_channel_guard import (
    FlaggableContentChannelGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils.resolution_failure import ResolutionFailedError


def _bash(command: str) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": "/p",
    }


def _unplaceable(*_args: Any, **_kwargs: Any) -> Any:
    raise ResolutionFailedError("unplaceable")


def test_the_flaggable_guard_declares_its_unplaced_deny(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = FlaggableContentChannelGuardHandler()
    handler._flaggable_path_globs = ["firewall/**"]
    monkeypatch.setattr(FlaggableContentChannelGuardHandler, "_revealing_segment", _unplaceable)
    result = handler.handle(_bash("cat $(echo x)"))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.WORD_PLACEMENT_UNRESOLVED


def test_the_quarantine_guard_declares_its_unplaced_deny(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(
        QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _unplaceable
    )
    result = handler.handle(_bash("cd $(echo x) && grep -r x ."))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.WORD_PLACEMENT_UNRESOLVED


def test_a_real_quarantine_match_carries_no_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(
        QuarantineArtefactReadGuardHandler,
        "_matched_pattern",
        lambda self, hook_input: ("*-opus-security-DETAIL*", "*-opus-security-DETAIL*"),
    )
    result = handler.handle(_bash("cat x-opus-security-DETAIL.md"))
    assert result.decision == Decision.DENY
    assert result.cause is None
