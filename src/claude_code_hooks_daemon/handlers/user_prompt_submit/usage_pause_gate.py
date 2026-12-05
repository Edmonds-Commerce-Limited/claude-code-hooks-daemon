"""UsagePauseGateHandler - pause a session at its host usage ceiling (Plan 00479).

The entry, hold and exit of the usage pause, on ``UserPromptSubmit``:

**Entry (Task 4.1).** When a live usage window is at or above the ceiling the
session's host sets, the pause is recorded (``utils.usage_pause``, read by the
ccy supervisor and by every other gate) and the model is directed to replace
all of its crons with ONE recurring resume cron (every ten minutes), then
stop. ``decision: "block"`` reaches the USER only and is never added to the
model's context, so the directive travels as ``additionalContext`` on an
ALLOWED prompt: the one prompt that trips the ceiling is the only one that can
carry it. The directive tells the model not to act on that prompt's request.
The PreToolUse and Stop gates share the same entry (``try_start_pause``), so a
session that never receives a new prompt still pauses.

**Hold.** While the record is live every further prompt -- cron tick,
supervisor message, human -- is blocked before it reaches the model, at zero
token cost, after the ceiling is re-resolved: a host that no longer has a
ceiling, or whose windows are back under it or past their reset, lifts the pause
instead of holding, so a stale record can never lock the owner out. A pause at
the account's HARD limit (Plan 00523 Phase 2b) is held until its resume time
whatever the ceiling says; ``usage-pause clear`` still ends it, and at the resume
time a session still over the ceiling is moved to a ceiling pause. Two other
gates keep the turn itself quiet: the PreToolUse gate refuses every tool but the
cron tools, and the Stop gate accepts a stop only once exactly the resume cron
remains. The one exception here is the resume cron's own tick.

**Exit (Task 4.6).** The resume cron fires every ten minutes whatever the pause's
resume time (no clock time, so no host time zone can misplace it). A tick before
``resume_at`` consults the in-memory usage snapshot (no model turn): a FRESH reading under the
ceiling lifts the pause, a fresh reading still over re-bases the record's resume time silently
when it differs materially, and a stale or missing reading drops the tick. The first tick at or
after ``resume_at`` re-reads usage. This trusts the same host-wide snapshot a held prompt
already does. A window past its
``resets_at`` is absent from the snapshot, so a reading from before the reset
cannot keep the session paused. Below the ceiling the record is cleared and the
model is told to re-establish its declared crons and continue; still over (the
weekly window, say) the record is refreshed and the model is told to stop again with
the same cron in place. A record that cannot be cleared is never
reported as lifted.

**Fail open (Task 4.7).** No ceiling for the host, an unknown hostname, no
snapshot, a snapshot with no windows, no session id, no project context, a
record that cannot be written: none of them pauses a session, and a debug line
says which.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Final

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.core.data_layer import get_data_layer
from claude_code_hooks_daemon.core.handler_bases import UserPromptSubmitHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.session_mode_statement import pending_mode_statement
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot
from claude_code_hooks_daemon.handlers.post_tool_use.recovery_cron_advisor import (
    CANONICAL_CRON_PROMPT,
    declares_failsafe_cron,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.focus_mode_trigger import (
    daemon_is_unattended,
)
from claude_code_hooks_daemon.handlers.utils.initial_thread_exemption import (
    InitialThreadExemption,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.cron_hosts import effective_hostname
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.session_modes import UsagePauseView
from claude_code_hooks_daemon.utils.usage_environment import (
    UsageEnvironment,
    default_usage_loader,
    load_project_config,
)
from claude_code_hooks_daemon.utils.usage_pause import CAUSE_HARD_LIMIT, UsagePause
from claude_code_hooks_daemon.utils.usage_pause_gate import (
    active_usage_pause,
    clear_pause,
    current_breaches,
    fresh_pause_breaches,
    hard_limit_holds,
    is_compaction_prompt,
    is_resume_tick,
    override_notices,
    pause_breaches,
    rebase_pause,
    render_lift_not_recorded_note,
    render_pause_directive,
    render_resume_lifted_directive,
    render_still_over_directive,
    resume_is_due,
    resume_time_text,
    start_pause,
    try_start_pause,
)

logger = logging.getLogger(__name__)

_RECOVERY_ADVISOR_EVENT: Final[str] = "post_tool_use"


def clear_in_session() -> str:
    """The clear command, paste-ready for the paused session's own prompt.

    Claude Code's `!` prefix runs it as a shell command there. Rendered per call
    because the wrapper path differs between a client install and a self-install.
    """
    return f"! {daemon_cli_command_for_docs('usage-pause', 'clear')}"


def _rule() -> Rule:
    """The deny rule, built per call so the wrapper follows the install mode."""
    return Rule(
        rule_id=RuleID.USAGE_PAUSE_PROMPT,
        blocked="A prompt, cron tick or supervisor message while the session is paused on its usage ceiling",
        why="The session stopped taking on work to keep the account under its usage ceiling, and each prompt would cost a full model turn",
        fix=f"Nothing to do -- the session resumes by itself at the window reset; a human can override it by typing `{clear_in_session()}` in the session",
        verbose=(
            "This session is PAUSED (Plan 00479): a usage window reached the ceiling\n"
            "configured for this host. The prompt was dropped before reaching the model,\n"
            "so it cost no turn. The session's crons were replaced by ONE resume cron,\n"
            "which fires after the window resets, re-reads usage, and either resumes the\n"
            "work or pauses again.\n\n"
            "The ceiling is re-checked on every prompt, so the pause lifts by itself as\n"
            "soon as this host has no ceiling (edit `hosts:` in .claude/hooks-daemon.yaml;\n"
            "the daemon reads it on its next config load) or every window is back under\n"
            "it or past its reset. A pause recorded at the account's HARD limit\n"
            "(`cause: hard_limit`) is the exception: it holds until its resume time.\n\n"
            "A human can also type, in this session's prompt:\n\n"
            f"    {clear_in_session()}\n\n"
            "It removes the pause record AND records an override that lasts until the\n"
            "latest reset among the windows over the ceiling (at most 8 days): while the\n"
            "override is valid no pause is started for this session, even though usage is\n"
            "still over the ceiling, EXCEPT that a window at the backstop (95% by default,\n"
            "`usage_backstop` in the config) pauses the session whatever the override says.\n"
            "A `/compact` is never held. The override ends by itself and the ceiling applies\n"
            "again.\n"
            "The `!` makes Claude Code run it as a shell command; without it, run it in a\n"
            "terminal at the project root. `usage-pause status` shows the record. The\n"
            "record also expires on its own an hour after the resume time."
        ),
    )


def _pending_mode_news(
    session_id: str, *, survived: UsagePause | None, renewed: UsagePause
) -> str | None:
    """The session's pending mode news, stated on the still-over resume tick.

    While a pause holds, every other prompt is denied here and never reaches
    ``focus_mode_trigger``, and this tick re-starts the pause with a fresh
    ``paused_at``, so the trigger could never tell that the pause predates a
    daemon restart. The restatement is therefore taken here, from the record as
    it was before this tick; the trigger later in the chain then finds nothing
    left to state.
    """

    def pause_view() -> UsagePauseView | None:
        if survived is None:
            return None
        return UsagePauseView(
            paused_at=survived.paused_at, until=renewed.expires_at, reason=renewed.reason
        )

    try:
        return pending_mode_statement(
            get_data_layer().session_modes,
            session_id,
            usage_pause=pause_view,
            unattended=daemon_is_unattended,
        )
    except (RuntimeError, OSError) as error:
        log_and_continue(
            logger,
            error,
            reason="the session-modes registry could not be used, so the still-over directive goes out with a note in place of the session's pending mode news",
        )
        return (
            f"SESSION MODE: the daemon could not read this session's pending mode news ({error})."
        )


class UsagePauseGateHandler(InitialThreadExemption, UserPromptSubmitHandlerBase):
    """Record and enforce the usage pause on UserPromptSubmit."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.USAGE_PAUSE_GATE,
            priority=Priority.USAGE_PAUSE_GATE,
            # Terminal: a held prompt is a DENY and must reach no later handler
            # (they would act on a prompt the model never sees: the owner-reply
            # handlers clear their markers on it). An ALLOW never ends the chain
            # (core/chain.py, tests/integration/test_allow_never_ends_the_chain.py),
            # so the entry and lift directives, which ride on ALLOWs, are unaffected.
            terminal=True,
            tags=[HandlerTag.SAFETY, HandlerTag.WORKFLOW, HandlerTag.BLOCKING],
        )
        # Injectable seams (tests substitute fakes). None are config options.
        self._clock: Callable[[], float] = time.time
        self._config_loader: Callable[[], Config] = load_project_config
        self._usage_loader: Callable[[float], UsageSnapshot | None] = default_usage_loader

    def get_default_enabled(self) -> bool:
        """On by default; inert for a host with no usage ceiling."""
        return True

    def _env(self) -> UsageEnvironment:
        return UsageEnvironment(self._clock, self._config_loader, self._usage_loader)

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Every prompt: the ceiling check is cheap and each skip logs its reason."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Hold, resume or enter the pause for this prompt.

        A prompt with no session id never pauses and is never held: every other
        reader of the record fails open on an empty id.
        """
        session_id = str(hook_input.get(HookInputField.SESSION_ID) or "")
        if not session_id:
            logger.debug("usage_pause_gate: no session id on the prompt, not judging it")
            return BlockingResult(decision=Decision.ALLOW)
        env = self._env()
        if is_resume_tick(hook_input):
            return self._resume(hook_input, session_id, env)
        if is_compaction_prompt(hook_input):
            # A held session must still compact, and a compaction due before the limit
            # arrives before any pause: neither is refused, and neither starts a pause (the
            # next prompt or tool call does).
            logger.info("usage_pause_gate: letting a compaction through")
            return BlockingResult(decision=Decision.ALLOW)
        held = active_usage_pause(session_id, now=env.clock())
        if held is not None:
            return self._hold_or_lift(hook_input, session_id, held, env)
        pause = try_start_pause(hook_input, env)
        if pause is None:
            return BlockingResult(
                decision=Decision.ALLOW, context=override_notices(hook_input, env)
            )
        return BlockingResult(decision=Decision.ALLOW, context=[render_pause_directive(pause)])

    def _hold_or_lift(
        self, hook_input: dict[str, Any], session_id: str, held: UsagePause, env: UsageEnvironment
    ) -> BlockingResult:
        """Re-resolve the ceiling for a held prompt: lift if it no longer applies.

        A hard-limit pause (:func:`hard_limit_holds`) is not re-resolved before its
        resume time: no ceiling reading says anything about the account's hard limit.
        """
        if hard_limit_holds(held, now=env.clock()):
            until = resume_time_text(held.resume_at)
            logger.info("usage_pause_gate: dropping a prompt at the hard limit until %s", until)
            return BlockingResult(
                decision=Decision.DENY,
                reason=(
                    f"{RuleFormatter().verbose(_rule())}\n\nPaused at the account's hard "
                    f"limit: {held.reason}. Every request fails until the reset, so the "
                    f"ceiling re-check does not apply; the pause lifts at {until}."
                ),
            )
        breaches = pause_breaches(hook_input, env)
        if not breaches:
            logger.warning("usage_pause_gate: the ceiling no longer applies, lifting the pause")
            return self._lift(hook_input, session_id, held, env, verified_under_ceiling=True)
        if held.cause == CAUSE_HARD_LIMIT:
            # Past its resume time but over the ceiling: a ceiling pause takes over, and its
            # directive sets up the resume cron the stop gate requires of every pause.
            renewed = start_pause(session_id, breaches, env)
            if renewed is not None:
                return BlockingResult(
                    decision=Decision.ALLOW, context=[render_pause_directive(renewed)]
                )
            # No ceiling pause could be kept (the owner's override, or the record could not
            # be written and read back): lift as _resume does, never deny on a past resume time.
            return self._lift(hook_input, session_id, held, env, verified_under_ceiling=False)
        until = resume_time_text(held.resume_at)
        reason = f"{RuleFormatter().verbose(_rule())}\n\nPaused on: {held.reason}. Resumes about {until}."
        logger.info("usage_pause_gate: dropping a prompt while paused until %s", until)
        return BlockingResult(decision=Decision.DENY, reason=reason)

    def _resume(
        self, hook_input: dict[str, Any], session_id: str, env: UsageEnvironment
    ) -> BlockingResult:
        """The resume cron fired: drop it if early, else pause again if still over, else lift.

        The cron fires every ten minutes whatever the pause's resume time. A tick before
        ``resume_at`` is judged by :meth:`_early_tick`; it costs the model no turn either way
        unless it lifts the pause.
        """
        record = active_usage_pause(session_id, now=env.clock())
        if record is not None and not resume_is_due(record, now=env.clock()):
            return self._early_tick(hook_input, session_id, record, env)
        breaches = pause_breaches(hook_input, env)
        if not breaches:
            return self._lift(hook_input, session_id, record, env, verified_under_ceiling=True)
        pause = start_pause(session_id, breaches, env)
        if pause is not None:
            logger.warning("usage_pause_gate: still over the ceiling: %s", pause.reason)
            context = [render_still_over_directive(pause)]
            news = _pending_mode_news(session_id, survived=record, renewed=pause)
            if news is not None:
                context.append(news)
            return BlockingResult(decision=Decision.ALLOW, context=context)
        # Still over, but no new pause could be kept (the owner's override, or the record
        # could not be written and read back): the pause ends without a fresh reading
        # showing usage under the ceiling, and the text must not say it does.
        return self._lift(hook_input, session_id, record, env, verified_under_ceiling=False)

    def _early_tick(
        self,
        hook_input: dict[str, Any],
        session_id: str,
        record: UsagePause,
        env: UsageEnvironment,
    ) -> BlockingResult:
        """A resume tick before ``resume_at``: consult the snapshot, which costs no model turn.

        A fresh reading under the ceiling lifts the pause (the recorded window may belong to
        another account than the one the session runs on). A fresh reading still over re-bases the
        record's resume time silently when it differs materially, and the tick is dropped
        either way. A stale or missing reading drops the tick unread. A hard-limit pause
        is not read at all: no reading lifts or re-bases it before its resume time.
        """
        breaches = (
            None
            if hard_limit_holds(record, now=env.clock())
            else fresh_pause_breaches(hook_input, env)
        )
        if breaches is not None and not breaches:
            logger.warning("usage_pause_gate: a fresh reading is under the ceiling, lifting early")
            return self._lift(hook_input, session_id, record, env, verified_under_ceiling=True)
        if breaches:
            rebase_pause(record, breaches, env)
        until = resume_time_text(record.resume_at)
        logger.info("usage_pause_gate: dropping an early resume tick, paused until %s", until)
        return BlockingResult(
            decision=Decision.DENY,
            reason=f"Usage pause: the resume cron fired before {until}; the pause holds.",
        ).under_rule(_rule(), blocked="a resume cron tick that fired before the pause is due")

    def _lift(
        self,
        hook_input: dict[str, Any],
        session_id: str,
        record: UsagePause | None,
        env: UsageEnvironment,
        *,
        verified_under_ceiling: bool,
    ) -> BlockingResult:
        """Clear the record and tell the model; never claim a lift that was not recorded.

        Under the owner's override the pause lifts when usage is below the BACKSTOP, which can
        still be over the ceiling: the directive then does not claim usage is under it, and
        carries the suppression notice (Task 6.1) the next ordinary prompt would carry.
        """
        if not clear_pause(session_id):
            expires = record.expires_at if record is not None else env.clock()
            return BlockingResult(
                decision=Decision.ALLOW,
                context=[render_lift_not_recorded_note(expires_at=expires)],
            )
        under_ceiling = verified_under_ceiling and not current_breaches(hook_input, env)
        return BlockingResult(
            decision=Decision.ALLOW,
            context=[
                self._lifted_directive(hook_input, under_ceiling),
                *override_notices(hook_input, env),
            ],
        )

    def _lifted_directive(self, hook_input: dict[str, Any], verified_under_ceiling: bool) -> str:
        """The lift directive naming the crons this host declares."""
        config = self._config_loader()
        hostname = effective_hostname(hook_input)
        crons = config.persistent_crons
        # A thread opened later in the session holds none (Plan 00470 Task 6.4).
        jobs = self._jobs_held_by_session(hook_input, crons, crons.active_jobs(hostname))
        recovery_on = config.get_handler_config(
            _RECOVERY_ADVISOR_EVENT, HandlerID.RECOVERY_CRON_ADVISOR.config_key
        ).enabled
        failsafe = (
            CANONICAL_CRON_PROMPT
            if recovery_on and not declares_failsafe_cron(config, hostname)
            else None
        )
        return render_resume_lifted_directive(
            jobs=jobs, failsafe_prompt=failsafe, verified_under_ceiling=verified_under_ceiling
        )

    def get_rules(self) -> list[Rule]:
        """The Rule backing the held-prompt block."""
        return [_rule()]

    def get_claude_md(self) -> str | None:
        """Resident guidance for the active-handler block."""
        return (
            "## usage_pause_gate — a session pauses at its host usage ceiling\n\n"
            "When `hosts:` gives this host a `usage_ceiling` and a live usage window "
            "reaches it, the session PAUSES (it does not end). The prompt that trips it "
            "carries a directive: `CronList`, `CronDelete` every cron, `CronCreate` ONE "
            "recurring resume cron (the exact expression is given; it names no clock time), "
            "then stop. **Do not act on that prompt's request.** The cron tools are "
            "deferred: load them with `ToolSearch` if their schemas are not loaded.\n\n"
            "While paused every other prompt is dropped before it reaches you "
            "(`R-USAGE-PAUSE-PROMPT`, no turn spent), every tool except `CronList`, "
            "`CronDelete`, `CronCreate`, `ToolSearch`, `SendMessage` and `TaskStop` is "
            "denied and halts the turn (running subagents are never denied: they finish) "
            "(`usage_pause_tool_gate`; the one call that starts a pause is only refused, "
            "not halted, so you can act on the directive), and a stop is accepted only once exactly the one "
            "resume cron remains, on its schedule (`usage_pause_stop_gate`).\n\n"
            "The resume cron's prompt starts `[tick:usage-resume]`; paste it verbatim. "
            "When it fires usage is re-read: below the ceiling you are told to "
            "re-establish the declared crons (and `CronDelete` the resume cron) and continue; "
            "still over, to stay paused and stop again (the resume cron stays in place). "
            "A tick before the resume time costs no turn: a fresh usage reading under "
            "the ceiling lifts the pause at once (the session may be on a different "
            "account than the one that paused), otherwise the tick is dropped.\n\n"
            "The ceiling is re-checked on every held prompt, so the pause lifts by itself "
            "when it no longer applies; the exception is a pause recorded at the account's "
            "HARD limit (`cause: hard_limit`), which holds until its resume time because "
            "every request fails until the reset. A human can type "
            f"`{clear_in_session()}` in the session: it removes the record and records an "
            "override until the latest reset among the windows over the ceiling (at most "
            "8 days), during which no pause is started for the session below the BACKSTOP "
            "(95% of either window by default, `usage_backstop`): at the backstop the session "
            "is paused whatever the override says. Each prompt under an override carries a "
            "`USAGE CEILING SUPPRESSED` line while a window is over its ceiling. A `/compact` "
            "prompt is never held, so a paused session can still compact. "
            "No ceiling, no usage data or an unknown host never pauses anything."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """One safe-default case: with no ceiling configured a prompt is allowed through."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="usage pause gate - a prompt while the session is usage-paused is blocked",
                command='echo "a prompt while usage-paused"',
                description=(
                    "With a live usage pause for the session, every prompt except the resume "
                    "cron's own tick is blocked before it reaches the model."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"PAUSED"],
                safety_notes="Blocks only while a usage pause record is live for the session.",
                test_type=TestType.CONTEXT,
                requires_event="UserPromptSubmit event (cannot be triggered by subagent)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
                harness_cannot_produce=(
                    "The block needs a live usage-pause record for the probe's session, and a "
                    "probe cannot create one without altering the state it observes; with none "
                    "the gate allows by design. Verified by unit tests and the Plan 00479 "
                    "Task 4.8 live probe."
                ),
            ),
            AcceptanceTest(
                title="usage pause gate - no ceiling for the host allows the prompt",
                command='echo "test"',
                description=(
                    "With no `hosts:` usage ceiling for this host (the default), or no "
                    "usage data, a prompt is allowed through unchanged."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Asserts the SAFE default: missing data or configuration never pauses "
                    "a session."
                ),
                test_type=TestType.CONTEXT,
                requires_event="UserPromptSubmit event (cannot be triggered by subagent)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
