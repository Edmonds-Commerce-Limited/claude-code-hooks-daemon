"""CoordinatorConductHandler - conduct and return notes for a coordinator seat (Plan 00636 Task 2.6).

The teamchat:coordinator skill owns the conduct rules (B1, B4, B6, s11); the
daemon restates none of them. At SessionStart a coordinator seat gets a one-line
pointer at the skill, and a resumed or compacted session a one-line return
pointer. Fixed text only: it relays nothing from the bus and names no teamchat
verb. Advisory only: never denies, never terminal. Not on Stop: an ALLOW with
context there makes Claude Code continue (Task 2.4). Same
gate as ``coordinator_board``; the only command it runs is the shared
``whoami`` seat probe.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Protocol

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.utils.team_role_gate import probe_coordinator_advisory_armed
from claude_code_hooks_daemon.utils.teamchat_seat import (
    SeatContext,
    SessionSignals,
    shared_resolver,
)

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import TeamSeatConfig

_SOURCE_FIELD: Final[str] = "source"

#: The SessionStart sources that continue an earlier conversation.
_RETURN_SOURCES: Final[frozenset[str]] = frozenset({"resume", "compact"})


#: The teamchat:coordinator skill is the single source of truth for coordinator
#: conduct; every note here is only a pointer to it, never a restatement.
SKILL: Final[str] = "teamchat:coordinator"


def conduct_note() -> str:
    """One-line pointer at the skill that owns coordinator conduct."""
    return (
        f"COORDINATOR CONDUCT: the {SKILL} skill is the source of truth for how a "
        "coordinator conducts itself (bus, departure, usage pauses); follow it."
    )


def return_note() -> str:
    """One-line pointer at the skill for a resumed or compacted session."""
    return (
        f"COORDINATOR RETURN: this session was resumed or compacted; re-read state as the "
        f"{SKILL} skill directs before you dispatch, reassign or answer."
    )


class _SeatResolver(Protocol):
    def resolve(self, signals: SessionSignals) -> SeatContext: ...


class CoordinatorConductHandler(SessionStartHandlerBase):
    """Tell a coordinator seat its bus conduct, and what to re-read after a compaction."""

    def __init__(self) -> None:
        """Initialise as a non-terminal advisory handler (see the module docstring)."""
        super().__init__(
            handler_id=HandlerID.COORDINATOR_CONDUCT,
            priority=Priority.COORDINATOR_CONDUCT,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.WORKFLOW, HandlerTag.NON_TERMINAL],
        )
        # Injected by the registry from the top-level ``team_seat:`` block.
        self._team_seat: TeamSeatConfig | None = None
        # Seam, not a config option.
        self._resolver: _SeatResolver | None = None

    def get_default_enabled(self) -> bool:
        """On by default; silent off a coordinator seat."""
        return True

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Every SessionStart: the conduct note is due on each; the return note picks its sources."""
        return True

    def _seat_resolver(self) -> _SeatResolver:
        return self._resolver if self._resolver is not None else shared_resolver(self._team_seat)

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Add the conduct note, and the return note on resume or compact, on an armed seat."""
        armed = probe_coordinator_advisory_armed(
            hook_input,
            lambda: self._seat_resolver().resolve(SessionSignals.from_hook_input(hook_input)),
            handler="coordinator_conduct",
        )
        if not armed:
            return AdvisoryResult(decision=Decision.ALLOW, context=[])
        context = [conduct_note()]
        if hook_input.get(_SOURCE_FIELD) in _RETURN_SOURCES:
            context.append(return_note())
        return AdvisoryResult(decision=Decision.ALLOW, context=context)

    def get_claude_md(self) -> str | None:
        """None: the session-start notes are the whole message (see the guidance coverage table)."""
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler.

        Only the silent default is testable: the notes need a teamchat
        coordinator seat, which an acceptance run does not hold.
        """
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Coordinator conduct note is silent without a team seat",
                command='echo "test"',
                description=(
                    "Default state check. A session with no teamchat seat (no"
                    " TEAMCHAT_RUNTIME) must get NO coordinator conduct or return"
                    " note at session start. Verify by starting a session and"
                    " confirming no COORDINATOR CONDUCT line appears in the"
                    " system-reminders."
                ),
                expected_decision=Decision.ALLOW,
                # Deliberately empty: this test asserts that NOTHING is injected.
                expected_message_patterns=[],
                safety_notes=(
                    "Advisory only - never blocks. This test asserts ABSENCE, so"
                    " it fails loudly if the note ever speaks off a team seat."
                ),
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event",
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=True,
            ),
        ]
