"""PrePushHookGapCheckerHandler - Warns when the pre-push landing hook cannot run.

Runs on SessionStart. When ``core.hooksPath`` points away from the clone's own
hooks directory the daemon never writes its pre-push hook there, so the push-time
landing check is silently off. Advisory only - warns but does not block.
"""

import logging
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    Priority,
)
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.pre_push_guard import pre_push_hook_gap
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session

logger = logging.getLogger(__name__)


class PrePushHookGapCheckerHandler(SessionStartHandlerBase):
    """Warn when the daemon's pre-push hook is not in the effective hooks directory."""

    def __init__(self) -> None:
        """Initialise the pre-push hook gap checker handler."""
        super().__init__(
            handler_id=HandlerID.PRE_PUSH_HOOK_GAP_CHECKER,
            priority=Priority.PRE_PUSH_HOOK_GAP_CHECKER,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.GIT,
                HandlerTag.NON_TERMINAL,
                HandlerTag.ENVIRONMENT,
            ],
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Only match on new sessions (not resumes)."""
        return not is_resume_session(hook_input)

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Report the gap, or stay silent when the landing hook can run."""
        try:
            root: Path = ProjectContext.project_root()
        except RuntimeError:
            # ProjectContext not initialized (e.g. running without daemon) - use cwd fallback
            logger.debug("ProjectContext not initialized, using cwd for pre-push hook check")
            root = Path.cwd()

        gap = pre_push_hook_gap(root)
        lines: list[str] = []
        if gap is not None:
            lines.append("WARNING: the pre-push landing check will not run")
            lines.append("")
            lines.append(gap)
        return AdvisoryResult(decision=Decision.ALLOW, context=lines)

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="pre-push hook gap checker - warns when core.hooksPath bypasses the hook",
                command='echo "test"',
                description=(
                    "Tests that the handler warns at session start when core.hooksPath "
                    "points at a directory whose pre-push does not run the daemon's "
                    "landing hook, and stays silent otherwise."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"pre-push|core\.hooksPath"],
                safety_notes="Advisory handler - warns but does not block",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session only)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
