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
from claude_code_hooks_daemon.utils import recursive_search, shell_expansion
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


class TestEveryQuarantineGiveUpNamesItsRoute:
    """GitHub #1037: each give-up deny names the route that gave up; a real reach is null.

    Each route is driven, not stubbed at the result, and its cause is compared with the
    label's text, so code that labels the route null fails on the assertion.
    """

    def test_a_real_reach_is_judged_and_stays_null(self) -> None:
        handler = QuarantineArtefactReadGuardHandler()
        result = handler.handle(_bash("cat /p/x-opus-security-DETAIL.md"))
        assert result.decision == Decision.DENY
        assert result.cause is None

    def test_a_link_walk_failed_closed_in_the_scan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _closed(*_args: Any, **_kwargs: Any) -> Any:
            raise guard_module._LinkWalkFailedClosedError("a link loop")

        monkeypatch.setattr(
            QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _closed
        )
        result = QuarantineArtefactReadGuardHandler().handle(_bash("grep -r x ."))
        assert result.decision == Decision.DENY
        assert result.cause == "link-walk-failed-closed"

    def test_a_link_walk_failed_closed_after_a_budget_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _stopped(*_args: Any, **_kwargs: Any) -> Any:
            raise recursive_search.BudgetStoppedSearchError(
                "d", "the walk cap", [recursive_search.Read(root="/p")]
            )

        def _reached(_reads: Any, _index: Any, *, on_stopped: Any, on_fail_closed: Any) -> Any:
            on_fail_closed("a link loop")
            return ("*-opus-security-DETAIL*",)

        monkeypatch.setattr(
            QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _stopped
        )
        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_index", lambda self, p: object())
        monkeypatch.setattr(recursive_search, "protected_reached", _reached)
        result = QuarantineArtefactReadGuardHandler().handle(_bash("grep -r x ."))
        assert result.decision == Decision.DENY
        assert result.cause == "link-walk-failed-closed"

    def test_a_nesting_past_the_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _deep(*_args: Any, **_kwargs: Any) -> Any:
            raise shell_expansion.SpanNestingTooDeepError("deep")

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _deep)
        result = QuarantineArtefactReadGuardHandler().handle(_bash("cat {a,{b,c}}"))
        assert result.decision == Decision.DENY
        assert result.cause == "word-placement-unresolved"

    def test_a_literal_re_check_that_cannot_place_a_word(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _late(*_args: Any, **_kwargs: Any) -> Any:
            raise TimeoutError

        monkeypatch.setattr(QuarantineArtefactReadGuardHandler, "_evaluate_matched_pattern", _late)
        monkeypatch.setattr(guard_module.sfm, "find_protected_mention_strict", _unplaceable)
        result = QuarantineArtefactReadGuardHandler().handle(_bash("cat x"))
        assert result.decision == Decision.DENY
        assert result.cause == "word-placement-unresolved"

    def test_a_give_up_that_sets_no_cause_falls_to_the_generic_label(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A newer give-up route that forgets its cause still never logs null."""
        monkeypatch.setattr(
            QuarantineArtefactReadGuardHandler,
            "_matched_pattern",
            lambda self, hook_input: guard_module._Matched("*-opus-security-DETAIL*", "new"),
        )
        result = QuarantineArtefactReadGuardHandler().handle(_bash("cat x"))
        assert result.decision == Decision.DENY
        assert result.cause == "give-up-unclassified"
