"""Whether a tool that waits on a person at the terminal is refused for a seat (GitHub #843).

Nobody watches the terminal of a session holding a teamchat seat, so a dialog
(a question, plan approval, a permission prompt) locks the seat until someone
happens to look. The refusal names the bus route that reaches a human without
blocking the seat.

Arming reuses the seat resolution ``host_seat_lane_guard`` uses
(:class:`SeatContextResolver`), with the same semantics:

- no teamchat runtime, or a seat context that is ABSENT (no team, no seats):
  no refusal, and no probe is run without a runtime;
- a held seat (RESOLVED): refused, on the main thread and in a sub-agent
  alike, because a sub-agent's dialog blocks the seat's terminal too;
- a probe that gave no answer (UNRESOLVED) is refused only for a session that
  resolved a seat earlier: the resolver turns it into ABSENT for any other
  session, so an unreadable probe never disarms a seat proven to be in a team;
- a probe that raises before a seat is known leaves the tool alone (logged): a
  session with no team must see no change.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final, Protocol

from claude_code_hooks_daemon.core.handler_scope import acts_as_main_thread
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ROLE_COORDINATOR,
    RoleKind,
    SeatContext,
    SeatState,
    SessionSignals,
)

logger = logging.getLogger(__name__)

ASK_HUMAN_ROUTE: Final[str] = (
    "Reach a human through the bus instead: `teamchat ask-human` (the questions room)."
)
COORDINATOR_ROUTE: Final[str] = (
    "Message the team coordinator instead: `teamchat say --to-coordinator`; it can reach a human."
)
BOTH_ROUTES: Final[str] = (
    "The teamchat probe gave no answer, so the role is unknown. A coordinator seat uses "
    "`teamchat ask-human`; a worker seat uses `teamchat say --to-coordinator`."
)
UNKNOWN_ROLE_ROUTES: Final[str] = (
    "Your role on this seat could not be read: if you are the coordinator use "
    "`teamchat ask-human`, otherwise use `teamchat say --to-coordinator`."
)
DISPATCHER_ROUTE: Final[str] = (
    "You are a sub-agent of a seat: report the question back to your dispatcher in your "
    "final message instead."
)


def seat_wait_rule(rule_id: str, blocked: str) -> Rule:
    """One handler's rule for a seat refusal: shared why/fix/verbose, its own ID and subject."""
    return Rule(
        rule_id=rule_id,
        blocked=f"{blocked} in a session holding a teamchat seat",
        why="Nobody watches a seat's terminal, so the dialog locks the seat until someone looks",
        fix=(
            "Reach a human over the bus: `teamchat ask-human` (coordinator seat) or "
            "`teamchat say --to-coordinator` (worker seat)"
        ),
        verbose=(
            "WHY BLOCKED:\n"
            "This session holds a teamchat seat. A dialog opened at its terminal waits for a\n"
            "person nobody is watching for, and the seat's queued messages go unread "
            "meanwhile.\n\n"
            "DO INSTEAD:\n"
            "  Coordinator seat: `teamchat ask-human` (the questions room).\n"
            "  Worker seat: `teamchat say --to-coordinator`.\n"
            "  Sub-agent: report back to your dispatcher.\n"
            "Then carry on with work that does not depend on the answer."
        ),
    )


class SeatResolver(Protocol):
    """Anything that resolves a session's seat context."""

    def resolve(self, signals: SessionSignals) -> SeatContext: ...


def _route(context: SeatContext, hook_input: Mapping[str, Any]) -> str:
    if not acts_as_main_thread(hook_input):
        return DISPATCHER_ROUTE
    if context.state is SeatState.UNRESOLVED:
        return BOTH_ROUTES
    roles = [context.role_for_team(team) for team in context.teams_held()]
    if any(role.holds_role(ROLE_COORDINATOR) for role in roles):
        return ASK_HUMAN_ROUTE
    if any(role.kind is RoleKind.UNKNOWN for role in roles):
        return UNKNOWN_ROLE_ROUTES
    return COORDINATOR_ROUTE


def seat_wait_refusal(
    hook_input: Mapping[str, Any], resolver: SeatResolver, *, waits_on: str
) -> str | None:
    """The refusal text when ``waits_on`` must not open for this session, else None.

    Args:
        hook_input: The event payload (carries the teamchat runtime stamp).
        resolver: Resolves the session's seat context (the shared, TTL-cached one).
        waits_on: What would wait on a person, named in the text.

    Returns:
        The refusal text naming the bus route, or None when the session holds no
        seat. Never raises.
    """
    signals = SessionSignals.from_hook_input(hook_input)
    if not signals.runtime:
        return None
    try:
        context = resolver.resolve(signals)
    except Exception as exc:  # the seat probe is a boundary; a seatless session must see no change
        log_and_continue(
            logger,
            exc,
            reason="a probe failure before a seat is known leaves the tool alone: a session with no team must see no change",
            level=logging.WARNING,
        )
        return None
    if context.state is SeatState.ABSENT:
        return None
    return (
        f"{waits_on} waits for a person at this terminal, and this session holds a "
        "teamchat seat: nobody watches a seat's terminal, so it would lock the seat. "
        f"{_route(context, hook_input)}"
    )


#: Why no harness session can drive a seat refusal.
HARNESS_CANNOT_PRODUCE: Final[str] = (
    "Arming needs a live teamchat runtime and a held seat; the harness session holds "
    "no team seat, so the guard stays silent there."
)


def seat_wait_acceptance_test(
    *, title: str, command: str, requires_event: str, rule_id: str
) -> Any:
    """One refusal acceptance test; harness-undrivable, as arming needs a live seat."""
    from claude_code_hooks_daemon.core import (
        AcceptanceTest,
        Decision,
        RecommendedModel,
        TestType,
    )

    return AcceptanceTest(
        title=title,
        command=command,
        description="A session holding a teamchat seat is denied, with the bus route named.",
        expected_decision=Decision.DENY,
        expected_message_patterns=[rule_id, r"teamchat"],
        safety_notes="Never opens the dialog: the call is denied before it starts.",
        test_type=TestType.BLOCKING,
        requires_event=requires_event,
        recommended_model=RecommendedModel.HAIKU,
        harness_cannot_produce=HARNESS_CANNOT_PRODUCE,
    )


#: Why the near-miss allow cannot be driven either.
NEAR_MISS_CANNOT_PRODUCE: Final[str] = (
    "The allow case is the SAME call from a session holding no team seat; it opens the "
    "very dialog the guard exists to refuse, so no unattended harness session can run it."
)


def seat_wait_near_miss_acceptance_test(*, title: str, command: str, requires_event: str) -> Any:
    """The near-miss ALLOW case: the same call from a session holding no team seat."""
    from claude_code_hooks_daemon.core import (
        AcceptanceTest,
        Decision,
        RecommendedModel,
        TestType,
    )

    return AcceptanceTest(
        title=title,
        command=command,
        description="A session holding no teamchat seat is not refused.",
        expected_decision=Decision.ALLOW,
        expected_message_patterns=[],
        safety_notes="Describes a seatless session; nothing is executed.",
        test_type=TestType.BLOCKING,
        requires_event=requires_event,
        recommended_model=RecommendedModel.HAIKU,
        harness_cannot_produce=NEAR_MISS_CANNOT_PRODUCE,
    )
