"""BranchRejectDispatchReleaserHandler - release a review dispatch whose Agent call failed.

GitHub #753. ``branch_reject_dispatch_gate`` records a review nonce as dispatched at
PreToolUse, when it admits the Agent call. If the harness then REJECTS the call (for
example "agent type not found": agent types can drop out of a session part way) no agent
ever runs, yet the nonce stays dispatched: the same prompt is refused as already
dispatched and a fresh request is refused as still pending, so the branch can never be
decided.

Claude Code delivers a failed tool call as PostToolUseFailure, carrying the same
``tool_use_id`` and ``tool_input`` as the call. This handler releases the unbound
dispatch record of a matching failed call through ``core.branch_reject.release_dispatch``,
which refuses to touch a record that is bound to an agent or whose reviewer has stopped:
a dispatch whose agent started keeps the one-agent-per-nonce guarantee.

A silent sensor: it injects nothing and never blocks. A failure to release leaves the
record dispatched, which is the closed state.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import (
    SUBAGENT_DISPATCH_TOOL_NAMES,
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
)
from claude_code_hooks_daemon.core import BlockingResult, Decision, ProjectContext
from claude_code_hooks_daemon.core.handler_bases import PostToolUseFailureHandlerBase
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

_PROMPT_FIELD: Final[str] = "prompt"


def _text(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    return value if isinstance(value, str) else ""


def _nonce(hook_input: dict[str, Any]) -> str | None:
    tool_input = hook_input.get(HookInputField.TOOL_INPUT)
    if not isinstance(tool_input, dict):
        return None
    # Imported here: ``branch_reject_markers`` is read on the daemon's start path only
    # when a review prompt is seen.
    from claude_code_hooks_daemon.core.branch_reject_markers import prompt_nonce

    return prompt_nonce(_text(tool_input, _PROMPT_FIELD))


class BranchRejectDispatchReleaserHandler(PostToolUseFailureHandlerBase):
    """Release a review dispatch record when its Agent call failed before any agent ran."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.BRANCH_REJECT_DISPATCH_RELEASER,
            priority=Priority.BRANCH_REJECT_DISPATCH_RELEASER,
            terminal=False,
            tags=[HandlerTag.WORKFLOW, HandlerTag.NON_TERMINAL],
        )
        # The registry injects the project's own ``branches`` config here.
        self._branches: BranchesConfig = BranchesConfig()

    def get_default_enabled(self) -> bool:
        """Opt-OUT: on by default. Off leaves a failed dispatch recorded (the closed state)."""
        return True

    @staticmethod
    def _project_root() -> Path:
        return ProjectContext.project_root()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """A failed Agent/Task call with a ``tool_use_id`` whose prompt is a review prompt.

        Store-free, so a damaged store never touches an unrelated failure.
        """
        if hook_input.get(HookInputField.TOOL_NAME) not in SUBAGENT_DISPATCH_TOOL_NAMES:
            return False
        if not _text(hook_input, HookInputField.TOOL_USE_ID):
            return False
        return _nonce(hook_input) is not None

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Release the unbound dispatch record of the failed call; always allow."""
        from claude_code_hooks_daemon.core.branch_reject import release_dispatch
        from claude_code_hooks_daemon.core.branch_reject_store import resolve_store

        nonce = _nonce(hook_input)
        if nonce is None:
            return BlockingResult(decision=Decision.ALLOW)
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        prompt = _text(tool_input, _PROMPT_FIELD) if isinstance(tool_input, dict) else ""
        try:
            store = resolve_store(prompt, self._project_root(), self._branches)
            logger.info("branch-reject dispatch releaser: releasing in store %s", store.root)
            release_dispatch(
                store,
                nonce,
                session_id=_text(hook_input, HookInputField.SESSION_ID),
                tool_use_id=_text(hook_input, HookInputField.TOOL_USE_ID),
            )
        except (OSError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="a dispatch left recorded is the closed state; the failure itself is untouched",
                level=logging.WARNING,
            )
        return BlockingResult(decision=Decision.ALLOW)

    def get_claude_md(self) -> str | None:
        """Silent sensor: nothing an agent acts on."""
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """One case: a failed reviewer dispatch is released silently."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="branch-reject dispatch releaser - releases a failed dispatch silently",
                command="Dispatch the branch-reject reviewer with a request's prompt and a missing agent type",
                description=(
                    "The failure is allowed with no message. The release is asserted by "
                    "tests/unit/handlers/post_tool_use_failure/"
                    "test_branch_reject_dispatch_releaser.py."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Removes one unbound dispatch record under the branch-reject state dir.",
                test_type=TestType.CONTEXT,
                recommended_model=RecommendedModel.HAIKU,
                requires_event="PostToolUseFailure event for an Agent call",
            )
        ]
