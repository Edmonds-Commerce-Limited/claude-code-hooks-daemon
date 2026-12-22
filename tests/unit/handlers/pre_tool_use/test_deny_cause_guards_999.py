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
from claude_code_hooks_daemon.handlers.pre_tool_use import (
    quarantine_artefact_read_guard as guard_module,
)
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


def test_a_real_quarantine_match_names_the_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub #1037: every deny of this guard names its cause, a real reach included."""
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(
        QuarantineArtefactReadGuardHandler,
        "_matched_pattern",
        lambda self, hook_input: ("*-opus-security-DETAIL*", "*-opus-security-DETAIL*"),
    )
    result = handler.handle(_bash("cat x-opus-security-DETAIL.md"))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.ARTEFACT_REACHED


def test_a_literal_artefact_read_names_the_reach() -> None:
    """Through the real evaluation, not a stub: a literal DETAIL path."""
    result = QuarantineArtefactReadGuardHandler().handle(_bash("cat /p/x-opus-security-DETAIL.md"))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.ARTEFACT_REACHED


def test_a_link_walk_that_failed_closed_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def _closed(*_args: Any, **_kwargs: Any) -> Any:
        raise guard_module._LinkWalkFailedClosedError("a link loop")

    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _closed)
    result = handler.handle(_bash("grep -r x ."))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.LINK_WALK_FAILED_CLOSED


def test_a_give_up_detail_the_guard_does_not_know_still_names_a_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A future give-up route must not log a bare deny: it falls to the generic label."""
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(
        QuarantineArtefactReadGuardHandler,
        "_matched_pattern",
        lambda self, hook_input: ("*-opus-security-DETAIL*", "some new give-up"),
    )
    result = handler.handle(_bash("cat x"))
    assert result.decision == Decision.DENY
    assert result.cause is DenyCause.GIVE_UP_UNCLASSIFIED
