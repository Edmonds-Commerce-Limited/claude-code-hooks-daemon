"""SeatTerminalWaitGuardHandler - no plan-mode dialog for a session holding a teamchat seat (#843).

``EnterPlanMode`` and ``ExitPlanMode`` end in a plan approval that waits for a
person at the terminal. Nobody watches a seat's terminal, so the call is
denied with the bus route that reaches a human: see
:mod:`claude_code_hooks_daemon.utils.seat_terminal_wait` for the arming rules
(shared with ``ask_user_question_blocker`` and the permission-prompt guard).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.utils.seat_terminal_wait import (
    SEAT_WAIT_RULE,
    SeatResolver,
    seat_wait_acceptance_test,
    seat_wait_refusal,
)
from claude_code_hooks_daemon.utils.teamchat_seat import TeamOnlyGuidance, shared_resolver

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import TeamSeatConfig

_PLAN_MODE_TOOLS: Final[frozenset[str]] = frozenset(
    {ToolName.ENTER_PLAN_MODE, ToolName.EXIT_PLAN_MODE}
)


class SeatTerminalWaitGuardHandler(TeamOnlyGuidance, PreToolUseHandlerBase):
    """Deny EnterPlanMode / ExitPlanMode while a teamchat seat is connected."""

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
        """Plan-mode tool calls only."""
        return hook_input.get(HookInputField.TOOL_NAME) in _PLAN_MODE_TOOLS

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny for a seat-holding session, otherwise allow."""
        tool = str(hook_input.get(HookInputField.TOOL_NAME))
        text = seat_wait_refusal(hook_input, self._seat_resolver(), waits_on=tool)
        if text is None:
            return GatingResult(decision=Decision.ALLOW)
        return GatingResult(decision=Decision.DENY, reason=text).under_rule(SEAT_WAIT_RULE)

    def get_rules(self) -> list[Rule]:
        """The rule behind the deny."""
        return [SEAT_WAIT_RULE]

    def get_claude_md(self) -> str | None:
        """Resident guidance: plan mode is closed to a seat."""
        return (
            "## seat_terminal_wait_guard — no plan mode in a team seat\n\n"
            "In a session holding a teamchat seat, `EnterPlanMode` and `ExitPlanMode` are "
            "denied: plan approval waits for a person at a terminal nobody watches, and "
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
            )
            for tool in (ToolName.ENTER_PLAN_MODE, ToolName.EXIT_PLAN_MODE)
        ]
