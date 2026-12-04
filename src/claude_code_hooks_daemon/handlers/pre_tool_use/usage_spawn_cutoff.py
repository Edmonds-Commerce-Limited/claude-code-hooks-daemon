"""UsageSpawnCutoffHandler - no new parallel work near the account usage limit.

Plan 00479 Task 7.1 (#104), a softer tier below the usage pause. Once either
subscription window (5-hour or 7-day) is at or above its spawn cutoff (97% by
default, ``usage_spawn_cutoff`` at the top level or under a ``hosts:`` entry), a
MAIN-thread call that starts new parallel work is denied:

- a sub-agent (``Agent``, or ``Task`` on older Claude Code);
- a ``Workflow``;
- a ``Bash`` call with ``run_in_background: true``.

Foreground ``Bash`` and every other tool are allowed, and the deny does not halt
the turn: the main thread carries on single-threaded and winds up (harvest the
running sub-agents, commit and push, journal). Running sub-agents are never
touched; the handler is main-thread scoped.

Stands down (owner decision, 2026-12-04, SINGLE-THREAD-CUTOFF.md):

- while the owner's override (``usage-pause clear``) covers the session: running
  to the limit is allowed, so nothing holds past it;
- for a window whose host ``usage_ceiling`` is at or below its cutoff: the pause
  owns that window and already refuses every spawn;
- on a stale, expired or absent reading;
- on any failure reading the world, which is logged and allows (fails open, so
  it is BLOCKING without SAFETY: a chain crash must not deny a spawn).
"""

from __future__ import annotations

import math
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.handler_scope import HandlerScope
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.usage_snapshot import FIVE_HOUR_KEY, SEVEN_DAY_KEY
from claude_code_hooks_daemon.core.usage_spawn_cutoff import (
    SPAWN_KIND_BACKGROUND_BASH,
    SpawnCutoff,
    spawn_kind,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
from claude_code_hooks_daemon.utils.usage_spawn_cutoff import (
    SPAWN_CUTOFF_HANDLER_TAGS,
    active_spawn_cutoff,
)

_WINDOW_NAMES: Final[dict[str, str]] = {FIVE_HOUR_KEY: "5-hour", SEVEN_DAY_KEY: "7-day"}


def _rule() -> Rule:
    """The deny rule, built per call so the wrapper name follows the install mode."""
    return Rule(
        rule_id=RuleID.USAGE_SPAWN_CUTOFF,
        blocked=(
            "a main-thread Agent/Task, Workflow or background Bash (`run_in_background`) "
            "while a usage window is at or above its spawn cutoff"
        ),
        why="The account is close to its usage limit; new parallel work would be cut off mid-way",
        fix="Carry on single-threaded and wind up: harvest running sub-agents, commit and push, journal",
        verbose=(
            "WHY BLOCKED:\n"
            "A subscription usage window is at or above its spawn cutoff (Plan 00479,\n"
            "`usage_spawn_cutoff`, 97% by default). New parallel work started now is\n"
            "likely to be cut off by the account limit part-way through.\n\n"
            "DO INSTEAD (wind up):\n"
            "  1. Do not start new sub-agents, workflows or background commands.\n"
            "     Foreground Bash and every other tool still work.\n"
            "  2. Let running sub-agents finish and harvest their results.\n"
            "  3. Commit and push finished work.\n"
            "  4. Journal where things stand, so the next session can resume.\n\n"
            "The cutoff lifts when the window resets. A human can type "
            f"`! {daemon_cli_command_for_docs('usage-pause', 'clear')}`\n"
            "in the session: that override lifts the cutoff too."
        ),
    )


#: The way out for a refused background command (review I1): the long-running guard
#: reads the same cutoff and does not send it back to the background.
_FOREGROUND_WAY_OUT: Final[str] = (
    " Run the command in the foreground instead (bounded with `timeout` if it is long): "
    "long_running_command_guard allows a long foreground command while this cutoff is active."
)


def _describe(cutoff: SpawnCutoff, kind: str) -> str:
    """The specific line: which window, its percent, the threshold and what was refused."""
    window = _WINDOW_NAMES.get(cutoff.window, cutoff.window)
    way_out = _FOREGROUND_WAY_OUT if kind == SPAWN_KIND_BACKGROUND_BASH else ""
    return (
        f"USAGE SPAWN CUTOFF: the {window} usage window is at "
        f"{math.floor(cutoff.used_percent)}% (spawn cutoff {cutoff.threshold:g}%), so "
        f"{kind} is refused.{way_out} Wind up: let running sub-agents finish and harvest "
        "them, commit and push, journal."
    )


class UsageSpawnCutoffHandler(PreToolUseHandlerBase):
    """Deny new sub-agent, workflow and background spawns near the usage limit."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.USAGE_SPAWN_CUTOFF,
            priority=Priority.USAGE_SPAWN_CUTOFF,
            terminal=True,
            scope=HandlerScope.MAIN,
            # One tuple, so the enablement check that reads this config agrees.
            tags=list(SPAWN_CUTOFF_HANDLER_TAGS),
        )
        # The seams the cutoff reads the world through; tests substitute fakes.
        self._env = UsageEnvironment()

    def get_default_enabled(self) -> bool:
        """On by default (owner decision); inert below the cutoff."""
        return True

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """A spawn while the cutoff is active. Cheap first: non-spawns never read usage."""
        kind = spawn_kind(
            hook_input.get(HookInputField.TOOL_NAME), hook_input.get(HookInputField.TOOL_INPUT)
        )
        if kind is None:
            return False
        return active_spawn_cutoff(hook_input, self._env) is not None

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny the spawn, naming the window, its percent and the threshold.

        Re-reads the cutoff: one that cleared since ``matches`` (the override was
        just given) allows.
        """
        kind = spawn_kind(
            hook_input.get(HookInputField.TOOL_NAME), hook_input.get(HookInputField.TOOL_INPUT)
        )
        cutoff = active_spawn_cutoff(hook_input, self._env)
        if kind is None or cutoff is None:
            return GatingResult(decision=Decision.ALLOW)
        reason = f"{_describe(cutoff, kind)}\n\n{RuleFormatter().verbose(_rule())}"
        return GatingResult.deny(reason)

    def get_rules(self) -> list[Rule]:
        """The single Rule backing this handler's deny."""
        return [_rule()]

    def get_claude_md(self) -> str | None:
        """Resident guidance for the active-handler block."""
        return (
            "## usage_spawn_cutoff — no new parallel work near the usage limit\n\n"
            "Once either subscription usage window (5-hour or 7-day) reaches its spawn "
            "cutoff (`usage_spawn_cutoff`, 97% by default, per host under `hosts:`), a "
            "main-thread `Agent`/`Task`, `Workflow` or `Bash` with `run_in_background` is "
            "denied. Foreground Bash and every other tool still work, and running "
            "sub-agents are never touched. When it fires, wind up: let running sub-agents "
            "finish and harvest them, commit and push, journal. The status line shows "
            "`🧵 no spawns 5h 98%` while it is active. It lifts at the window reset or under "
            "the owner's `usage-pause clear` override, stands down for a window whose host "
            "`usage_ceiling` is at or below the cutoff (the pause owns it), and never fires "
            "on a stale or missing usage reading."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A harness-undrivable deny case and an allow near-miss.

        The deny needs a fresh usage snapshot at or above the cutoff, which a probe
        cannot produce without changing the account state it observes.
        """
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="usage spawn cutoff - a sub-agent dispatch is denied near the limit",
                command="Dispatch an Agent while a usage window is at or above 97%",
                description=(
                    "With a fresh usage reading at or above the spawn cutoff, a main-thread "
                    "Agent call is denied with a wind-up instruction; foreground Bash is allowed."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"USAGE SPAWN CUTOFF", r"harvest"],
                safety_notes="Denies only a spawn, only while usage is at the cutoff.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                harness_cannot_produce=(
                    "The deny needs a fresh account usage reading at or above the cutoff, "
                    "which a probe cannot create; below it the handler allows by design. "
                    "Verified by unit tests."
                ),
            ),
            AcceptanceTest(
                title="usage spawn cutoff - a foreground command is never refused",
                command="echo 'a foreground command near the usage limit'",
                description=(
                    "Near-miss: a foreground Bash call is not a spawn, so it is allowed "
                    "whatever the usage reading."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Negative case: only spawns are ever refused.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                dispatch_as_bash=True,
            ),
        ]
