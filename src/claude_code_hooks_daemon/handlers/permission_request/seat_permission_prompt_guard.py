"""SeatPermissionPromptGuardHandler - no permission prompt waits at a seat's terminal (#843).

A PermissionRequest event fires when Claude Code is about to show an approval
dialog. In a session holding a teamchat seat nobody watches that terminal, so
the dialog would lock the seat: the request is denied with the bus route that
reaches a human instead (arming rules: :mod:`utils.seat_terminal_wait`).

It runs AFTER ``auto_approve_reads`` (priority 10), so a read that handler
approves in bypass mode is never denied here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.core.handler_bases import PermissionRequestHandlerBase
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.utils.seat_terminal_wait import (
    SeatResolver,
    seat_wait_acceptance_test,
    seat_wait_near_miss_acceptance_test,
    seat_wait_refusal,
    seat_wait_rule,
)
from claude_code_hooks_daemon.utils.teamchat_seat import TeamOnlyGuidance, shared_resolver

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import TeamSeatConfig


_RULE = seat_wait_rule(RuleID.SEAT_PERMISSION_PROMPT, "a permission prompt")


class SeatPermissionPromptGuardHandler(TeamOnlyGuidance, PermissionRequestHandlerBase):
    """Deny a permission request while a teamchat seat is connected."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SEAT_PERMISSION_PROMPT_GUARD,
            priority=Priority.SEAT_PERMISSION_PROMPT_GUARD,
            terminal=True,
            tags=[HandlerTag.WORKFLOW, HandlerTag.AUTOMATION, HandlerTag.TERMINAL],
        )
        # Injected by the registry from the `team_seat:` block.
        self._team_seat: TeamSeatConfig | None = None
        self._resolver: SeatResolver | None = None

    def _seat_resolver(self) -> SeatResolver:
        return self._resolver if self._resolver is not None else shared_resolver(self._team_seat)

    def _refusal(self, hook_input: dict[str, Any]) -> str | None:
        tool = str(hook_input.get(HookInputField.TOOL_NAME) or "a tool")
        return seat_wait_refusal(
            hook_input, self._seat_resolver(), waits_on=f"The permission prompt for {tool}"
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Only a session holding a seat matches: a match is a refusal, never an approval.

        A PermissionRequest ALLOW would approve the prompt, so the seat test
        happens here and a seatless session never reaches ``handle``.
        """
        return self._refusal(hook_input) is not None

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Deny for a seat-holding session; otherwise say nothing (never approve)."""
        text = self._refusal(hook_input)
        if text is None:
            return BlockingResult(decision=Decision.CONTINUE)
        return BlockingResult(decision=Decision.DENY, reason=text).under_rule(_RULE)

    def get_rules(self) -> list[Rule]:
        """The rule behind the deny."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        """Resident guidance: no approval dialog in a team seat."""
        return (
            "## seat_permission_prompt_guard — no approval dialog in a team seat\n\n"
            "In a session holding a teamchat seat, a permission request that would open "
            "an approval dialog is denied: nobody watches a seat's terminal, so the seat "
            "would lock. Reach a human over the bus instead: `teamchat ask-human` "
            "(coordinator seat) or `teamchat say --to-coordinator` (worker seat). A "
            "session with no team seat is never affected."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """One refusal; arming needs a live teamchat seat (harness-undrivable)."""
        return [
            seat_wait_acceptance_test(
                title="seat permission prompt guard - a permission request is denied for a seat",
                command="Trigger a permission prompt from a session holding a teamchat seat",
                requires_event="PermissionRequest",
                rule_id=RuleID.SEAT_PERMISSION_PROMPT,
            ),
            seat_wait_near_miss_acceptance_test(
                title="seat permission prompt guard - a permission request is left alone with no seat",
                command="Trigger a permission prompt from a session holding no teamchat seat",
                requires_event="PermissionRequest",
            ),
        ]
