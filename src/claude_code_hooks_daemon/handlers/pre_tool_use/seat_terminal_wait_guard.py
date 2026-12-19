"""SeatTerminalWaitGuardHandler - no plan-mode entry for a session holding a teamchat seat (#843).

``EnterPlanMode`` starts a plan-approval flow that waits for a person at the
terminal; ``ExitPlanMode`` is left open. Nobody watches a seat's terminal, so the call is
denied with the bus route that reaches a human: see
:mod:`claude_code_hooks_daemon.utils.seat_terminal_wait` for the arming rules
(shared with ``ask_user_question_blocker`` and the permission-prompt guard).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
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

#: Only entering plan mode is refused: leaving it never opens a dialog that blocks the
#: seat further, and a seat already in plan mode must be able to leave it.
_RULE = seat_wait_rule(RuleID.SEAT_PLAN_MODE, "EnterPlanMode")
_LEAVING_NOTE: Final[str] = (
    "ExitPlanMode stays allowed, so a seat already in plan mode can leave it."
)


class SeatTerminalWaitGuardHandler(TeamOnlyGuidance, PreToolUseHandlerBase):
    """Deny EnterPlanMode while a teamchat seat is connected."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SEAT_TERMINAL_WAIT_GUARD,
            priority=Priority.SEAT_TERMINAL_WAIT_GUARD,
            terminal=True,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        # Injected by the registry from the `team_seat:` block.
        self._team_seat: TeamSeatConfig | None = None
        self._resolver: SeatResolver | None = None

    def _seat_resolver(self) -> SeatResolver:
        return self._resolver if self._resolver is not None else shared_resolver(self._team_seat)

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """EnterPlanMode calls only."""
        return hook_input.get(HookInputField.TOOL_NAME) == ToolName.ENTER_PLAN_MODE

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny for a seat-holding session, otherwise allow."""
        tool = str(hook_input.get(HookInputField.TOOL_NAME))
        text = seat_wait_refusal(hook_input, self._seat_resolver(), waits_on=tool)
        if text is None:
            return GatingResult(decision=Decision.ALLOW)
        return GatingResult(decision=Decision.DENY, reason=f"{text} {_LEAVING_NOTE}").under_rule(
            _RULE
        )

    def get_rules(self) -> list[Rule]:
        """The rule behind the deny."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        """Resident guidance: plan mode is closed to a seat."""
        return (
            "## seat_terminal_wait_guard — no plan mode in a team seat\n\n"
            "In a session holding a teamchat seat, `EnterPlanMode` is "
            "denied (`ExitPlanMode` stays allowed, so a seat already in plan mode can leave it): plan approval waits for a person at a terminal nobody watches, and "
            "the seat locks. Reach a human over the bus instead: `teamchat ask-human` "
            "(coordinator seat) or `teamchat say --to-coordinator` (worker seat). A "
            "session with no team seat is never affected."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """One refusal per tool; arming needs a live teamchat seat (harness-undrivable)."""
        return [
            seat_wait_acceptance_test(
                title=f"seat terminal wait guard - {tool} is denied for a seat",
                command=f"Call {tool} from a session holding a teamchat seat",
                requires_event=f"PreToolUse for {tool}",
                rule_id=RuleID.SEAT_PLAN_MODE,
            )
            for tool in (ToolName.ENTER_PLAN_MODE,)
        ] + [
            seat_wait_near_miss_acceptance_test(
                title="seat terminal wait guard - EnterPlanMode is allowed with no seat",
                command="Call EnterPlanMode from a session holding no teamchat seat",
                requires_event=f"PreToolUse for {ToolName.ENTER_PLAN_MODE}",
            )
        ]
