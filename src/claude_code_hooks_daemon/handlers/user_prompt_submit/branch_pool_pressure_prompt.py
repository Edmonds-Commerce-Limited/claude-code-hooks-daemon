"""Say how full the branch pools are on every prompt (Plan 00619 Task 1.3).

The warning ladder (:mod:`core.branch_ladder`) for the UserPromptSubmit event: the
twin of the PreToolUse advisor. Each level is said once per session and pool, and
again only when the pool's count or branch ledger changes (Plan 00656 R5; the
throttle is shared with the advisor, so one warning is not said twice). Context
only: it never denies and never holds a prompt.

It also starts the automatic branch hygiene run (Plan 00656 R2,
:mod:`core.branch_hygiene_runner`) in the background and carries the ONE line
the last run left saying what it removed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.core.branch_hygiene_runner import HYGIENE_RUNNER, HygieneRunner
from claude_code_hooks_daemon.core.handler_bases import UserPromptSubmitHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.utils.branch_ladder_surface import BranchLadderSurface


class BranchPoolPressurePromptHandler(BranchLadderSurface, UserPromptSubmitHandlerBase):
    """Warn on prompts as a branch pool fills toward the point where creation is refused."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.BRANCH_POOL_PRESSURE_PROMPT,
            priority=Priority.BRANCH_POOL_PRESSURE_PROMPT,
            terminal=False,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.GIT,
                HandlerTag.ADVISORY,
                HandlerTag.NON_TERMINAL,
            ],
        )

    _hygiene: HygieneRunner = HYGIENE_RUNNER

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True when a ladder notice or a hygiene report is due now."""
        due = self.ladder_matches(hook_input)
        root = self._hygiene_root()
        if root is None:
            return due
        session_id = hook_input.get(HookInputField.SESSION_ID)
        self._hygiene.kick(
            root, self._branches, session_id if isinstance(session_id, str) else None
        )
        report = self._hygiene.take_report(root)
        if report is not None:
            self._due = [report, *self._due]
        return due or report is not None

    def _hygiene_root(self) -> Path | None:
        """The project root removal may act on; never a guessed working directory."""
        if self._project_root_override is not None:
            return self._project_root_override
        if not ProjectContext.is_initialized():
            return None
        return ProjectContext.project_root()

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Allow the prompt, with the due ladder lines as context."""
        return BlockingResult(decision=Decision.ALLOW, context=list(self._due))

    def get_claude_md(self) -> str | None:
        """Covered by the guidance of ``branch_pool_pressure_advisor``, its PreToolUse twin."""
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """The trigger is pool fullness, which the harness cannot arrange safely."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="branch pool pressure prompt never holds a prompt",
                command="Send any prompt while a branch pool is at 90 percent of its block point.",
                harness_cannot_produce=(
                    "Filling a branch pool to 90 percent needs real branches in the repository "
                    "under test. Covered by "
                    "tests/unit/handlers/user_prompt_submit/test_branch_pool_pressure_prompt.py."
                ),
                description="At 90 percent of a pool's block point every prompt carries the "
                "very strong ladder warning; the prompt is never held.",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"BRANCH POOL"],
                safety_notes="Advisory only; reads branch refs, changes nothing",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
        ]
