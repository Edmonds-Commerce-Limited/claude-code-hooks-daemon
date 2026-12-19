"""AskUserQuestionBlockerHandler — nuanced prefix-positive policy.

Plan 00108. The handler mirrors the Stop handler's `STOPPING BECAUSE:`
convention: questions are only allowed through to the user when the agent
explicitly declares why it cannot decide autonomously, by prefixing each
`question` string with `ASKING BECAUSE:`. Without that prefix the call is
denied with guidance to state the assumed answer in plain text and proceed,
leaving an audit trail for the watching user to interrupt if the assumption
is wrong.

Three modes:
  * ``strict`` (default): DENY when any question lacks the prefix.
  * ``advisory``: ALLOW with a context warning so projects can dogfood the
    convention before turning on hard blocking.
  * ``unattended``: DENY every question, prefix or not.

``unattended`` exists because strict mode's rationale — "the user is watching
and will interrupt if the assumption is wrong" — is conditional on a user
being there. In a cron tick, in CI, or in a ``claude -p`` run, nobody is, and
a perfectly justified question is then exactly as fatal as a tautological one:
both wait for an answer that never arrives. Strict mode has no way to express
that, and rewards the well-behaved agent — the one that declines to guess and
uses the documented escape hatch — with a hung run.

The mode must be DECLARED. No hook event carries a headless or
non-interactive signal, so the daemon cannot detect it: ``PreToolUse`` gets
``session_id``, ``transcript_path``, ``cwd``, ``permission_mode`` and
``scratchpad_dir``, none of which distinguishes an attended session from an
unattended one.

The declaration describes the project, not the moment. A genuine human prompt
received in this session within ``human_presence_minutes`` (default 30; 0
disables) proves a human is present, so the session is attended for that window
and a question is judged by the strict-mode rules (``ASKING BECAUSE:`` prefix).
Cron ticks, supervisor lines, teammate messages and task notifications are not
human prompts (see ``utils.human_presence``).

Claude Code's own launcher flags (``--permission-prompts none``,
``--permission-mode dontAsk``) solve this for a genuinely headless process and
should be preferred where they apply. They do NOT cover a ``CronCreate`` job,
which fires into an already-running interactive session: that session has a
TTY and the flag was decided when it launched, so at 3am the question is
displayed to a terminal nobody is reading. This mode is the lever for that
case.

Enabled by default (Plan 00117; opt-out — on unless a project explicitly
disables it). Disable in ``hooks-daemon.yaml`` for a fully unattended
workflow that needs every question auto-dismissed::

    pre_tool_use:
      handlers:
        ask_user_question_blocker:
          enabled: false
          options:
            mode: strict             # or "advisory"
            required_prefix: "ASKING BECAUSE:"
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.utils.human_presence import (
    HUMAN_PRESENCE_WINDOW_SECONDS,
    human_prompt_within,
)
from claude_code_hooks_daemon.utils.seat_terminal_wait import (
    SeatResolver,
    seat_wait_refusal,
    seat_wait_rule,
)
from claude_code_hooks_daemon.utils.teamchat_seat import shared_resolver

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import TeamSeatConfig

# Defaults / option keys — no magic strings
DEFAULT_REQUIRED_PREFIX = "ASKING BECAUSE:"
SECONDS_PER_MINUTE = 60
DEFAULT_HUMAN_PRESENCE_MINUTES = HUMAN_PRESENCE_WINDOW_SECONDS / SECONDS_PER_MINUTE
MODE_STRICT = "strict"
MODE_ADVISORY = "advisory"
MODE_UNATTENDED = "unattended"

# Unattended mode denies every question, justified or not, and the reason has
# to differ from strict mode's in SUBSTANCE rather than tone. Strict mode's fix
# is "retry with the prefix", which is the one thing that cannot work here: the
# prefix declares why the agent could not decide, and unattended there is
# nobody to decide instead. Repeating that advice would send the agent round a
# loop whose exit does not exist.
_UNATTENDED_VERBOSE = (
    "This project is running UNATTENDED: no human is reading this session, so "
    "a question waits for an answer that never arrives. Every AskUserQuestion "
    "is denied here while no human prompt has arrived recently, including a "
    "properly justified one -- the justification is not in doubt, the "
    "ANSWERER is.\n\n"
    "Do NOT retry with a prefix. There is no prefix that makes a question "
    "answerable when nobody is present.\n\n"
    "WHAT TO DO INSTEAD:\n"
    "1. Choose the option you would have recommended. If one option is the "
    "safe or reversible one, choose that.\n"
    "2. State the question and the answer you assumed, in your output text, "
    "so the transcript records the decision for whoever reads it later.\n"
    "3. Continue working. A recorded assumption is recoverable; a hung "
    "session is not.\n\n"
    "If the decision is genuinely too consequential to assume -- it is "
    "irreversible, or destroys data -- do not guess it. Stop, and say plainly "
    "what you needed decided and why you would not assume it."
)

# Appended to the unattended deny so the agent (and the owner reading the
# transcript) can see what was judged, not just the verdict.
_UNATTENDED_JUDGED = (
    "Judged: mode is unattended, and there is no genuine human prompt in this "
    "session in the last {minutes} minutes (a cron tick, supervisor line, "
    "teammate message or task notification is not a human prompt). If a human "
    "is in fact here, their next message lifts this for the window."
)

# Full first-fire teaching content (Plan 00116). The prefix is a runtime
# option (overridable per-handler-instance, even after construction — see
# test_custom_required_prefix_override), so the Rule this handler denies
# with is built fresh from the CURRENT prefix on every call rather than
# fixed once in __init__.
_RULE_VERBOSE_TEMPLATE = (
    "This handler enforces a prefix-positive policy mirroring the Stop "
    "handler's `STOPPING BECAUSE:` convention. Asking the user pauses the "
    "session; the daemon will only let a question through when you have "
    "declared why you cannot decide autonomously.\n\n"
    "TAUTOLOGICAL QUESTIONS (do NOT ask — when one option is obviously the "
    "good one, pick it):\n"
    "- Best practice vs. quick bodge → best practice\n"
    "- Increasing code quality vs. decreasing → increasing\n"
    "- Delivering the requirement vs. not delivering → delivering\n"
    "- Fixing the failing test vs. leaving it broken → fixing\n"
    "- Following project conventions vs. inventing your own → following\n"
    "If the question reduces to good-vs-bad, you already know the answer.\n\n"
    "WHAT TO DO INSTEAD:\n"
    "1. State the question and your assumed-correct answer in your output "
    "text, then proceed with that assumption. The user is watching and will "
    "interrupt if the assumption is wrong — this gives them the same control "
    "they would have had via the question, without pausing the session for "
    "an obvious answer.\n"
    "2. If the question really does have equally-valid options that you "
    "cannot resolve from context, retry the AskUserQuestion call with every "
    "`question` text prefixed `{prefix} <one-line reason you cannot decide>`."
    "\n\nExample retry:\n"
    '  "{prefix} the project README does not specify the database driver '
    'and both Postgres and MySQL are equally supported. Which should I use?"'
)

_ADVISORY_GUIDANCE_TEMPLATE = (
    "WARNING: AskUserQuestion without `{prefix}` prefix\n\n"
    "Asking pauses the session. State your assumed-correct answer in plain "
    "output text and proceed — the user will interrupt if the assumption is "
    "wrong. If the question is genuinely undecidable, prefix every question "
    "with `{prefix} <reason>` so future strict-mode rollout will not block "
    "it."
)


_SEAT_CLAUDE_MD = (
    "\n\n**In a teamchat seat, every question is denied** (any mode, prefix or not): "
    "nobody watches a seat's terminal, so the dialog would lock the seat. Use "
    "`teamchat ask-human` (coordinator seat) or `teamchat say --to-coordinator` "
    "(worker seat). Rule `R-SEAT-ASK-QUESTION`."
)


_SEAT_RULE = seat_wait_rule(RuleID.SEAT_ASK_QUESTION, "AskUserQuestion")


class AskUserQuestionBlockerHandler(PreToolUseHandlerBase):
    """Allow AskUserQuestion only when every question is prefix-justified.

    Strict mode (default): denies the call when any ``question`` lacks the
    required prefix, returning guidance to state the assumed answer instead.
    Advisory mode: allows the call through but attaches a context warning so
    teams can observe the convention before turning on hard blocking.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.ASK_USER_QUESTION_BLOCKER,
            priority=Priority.ASK_USER_QUESTION_BLOCKER,
            # Plan 00466 n24 security review, M3: strict mode (the default)
            # denies unconditionally, so BLOCKING is the true rendered
            # behaviour (test_declared_behaviour_matches_source.py enforces
            # this against the source, not just declared). Deliberately NOT
            # SAFETY -- a workflow convention gate (declare-before-ask), not
            # a dangerous-action guard, so it stays out of the SAFETY+
            # BLOCKING structural fail-closed path M3 narrowed to.
            tags=[HandlerTag.WORKFLOW, HandlerTag.TERMINAL, HandlerTag.BLOCKING],
        )
        self._formatter = RuleFormatter()
        # Injected by the registry from the `team_seat:` block (GitHub #843).
        self._team_seat: TeamSeatConfig | None = None
        self._resolver: SeatResolver | None = None
        # Option `deny_while_seat_connected` (default on): False turns off ONLY
        # the seat deny, leaving the mode's own behaviour and every other check.
        self._deny_while_seat_connected: bool = True

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Return True only for AskUserQuestion tool calls."""
        return hook_input.get(HookInputField.TOOL_NAME) == ToolName.ASK_USER_QUESTION

    @staticmethod
    def _build_rule(prefix: str) -> Rule:
        """Build the Rule for the given prefix.

        The prefix is a runtime option that can change even after
        construction (``handler._required_prefix = "..."``), so the Rule is
        built fresh from the CURRENT prefix on every call rather than fixed
        once in ``__init__``.
        """
        return Rule(
            rule_id=RuleID.ASK_USER_QUESTION_UNJUSTIFIED,
            blocked=f"AskUserQuestion without `{prefix}` prefix",
            why="Asking pauses the session for a question the daemon cannot verify was necessary",
            fix=(
                f"State the assumed answer in output text and proceed, or retry every "
                f"question prefixed `{prefix} <reason>`"
            ),
            verbose=_RULE_VERBOSE_TEMPLATE.format(prefix=prefix),
        )

    @staticmethod
    def _build_unattended_rule() -> Rule:
        """Build the Rule for unattended mode.

        Deliberately carries no prefix: the prefix is the strict-mode remedy
        and naming it here would advertise a retry that cannot succeed.
        """
        return Rule(
            rule_id=RuleID.ASK_USER_QUESTION_UNJUSTIFIED,
            blocked="AskUserQuestion while running unattended",
            why="Nobody is reading this session, so a question waits for an answer that never comes",
            fix=(
                "Choose the option you would have recommended, state the "
                "assumption in your output text, and continue"
            ),
            verbose=_UNATTENDED_VERBOSE,
        )

    def get_rules(self) -> list[Rule]:
        """Return the mode's Rule plus the seat rule (#843), which applies in every mode.

        Mode-aware on purpose. This Rule is what the generated CLAUDE.md rule
        table renders, so returning the strict-mode Rule while running
        unattended would publish a row saying questions are blocked "without
        the prefix" — telling the agent a prefix would work, in the one mode
        where it never can.
        """
        if getattr(self, "_mode", MODE_STRICT) == MODE_UNATTENDED:
            return [self._build_unattended_rule(), _SEAT_RULE]
        return [self._build_rule(DEFAULT_REQUIRED_PREFIX), _SEAT_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Allow if every question carries the required prefix; otherwise act per mode."""
        prefix = getattr(self, "_required_prefix", DEFAULT_REQUIRED_PREFIX)
        mode = getattr(self, "_mode", MODE_STRICT)

        # A session holding a teamchat seat is denied in EVERY mode (#843):
        # nobody watches a seat's terminal, so even a justified question locks
        # the seat. Checked first because no mode or prefix changes the verdict.
        # The `deny_while_seat_connected` option (default true) opts out of this
        # check alone.
        if self._deny_while_seat_connected:
            resolver = (
                self._resolver if self._resolver is not None else shared_resolver(self._team_seat)
            )
            seat_text = seat_wait_refusal(hook_input, resolver, waits_on="AskUserQuestion")
            if seat_text is not None:
                return GatingResult(decision=Decision.DENY, reason=seat_text).under_rule(_SEAT_RULE)

        # Checked BEFORE the justification test, because unattended the
        # justification does not change the verdict — there is no reader.
        # A human who has just typed makes the session attended for the
        # window, so it is judged by strict mode's rules below, not waved
        # through: the prefix policy is about the question, not the reader.
        window_minutes = getattr(self, "_human_presence_minutes", DEFAULT_HUMAN_PRESENCE_MINUTES)
        if mode == MODE_UNATTENDED and self._human_recently_present(hook_input, window_minutes):
            mode = MODE_STRICT
        if mode == MODE_UNATTENDED:
            judged = _UNATTENDED_JUDGED.format(minutes=f"{window_minutes:g}")
            return GatingResult(
                decision=Decision.DENY,
                reason=f"{self._formatter.verbose(self._build_unattended_rule())}\n\n{judged}",
            )

        all_justified = self._all_questions_justified(hook_input, prefix)

        if all_justified:
            return GatingResult(decision=Decision.ALLOW)

        if mode == MODE_ADVISORY:
            advisory_text = _ADVISORY_GUIDANCE_TEMPLATE.format(prefix=prefix)
            return GatingResult(
                decision=Decision.ALLOW,
                context=[
                    f"WARNING: AskUserQuestion without `{prefix}` prefix",
                    "State your assumed-correct answer in output text instead",
                    "User is watching and will interrupt if the assumption is wrong",
                ],
                guidance=advisory_text,
            )

        rule = self._build_rule(prefix)
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.ASK_USER_QUESTION_UNJUSTIFIED
        ):
            message = self._formatter.terse(rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.ASK_USER_QUESTION_UNJUSTIFIED)
            message = self._formatter.verbose(rule)

        return GatingResult(
            decision=Decision.DENY,
            reason=message,
        )

    @staticmethod
    def _human_recently_present(hook_input: dict[str, Any], window_minutes: float) -> bool:
        """Whether a genuine human prompt arrived in this session within the window.

        The declared unattended mode describes the project; a human prompt that
        just arrived describes this moment, and outranks it. A window of zero
        or less switches the override off.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        if window_minutes <= 0 or not isinstance(transcript_path, str) or not transcript_path:
            return False
        session_id = hook_input.get(HookInputField.SESSION_ID)
        return human_prompt_within(
            Path(transcript_path),
            session_id if isinstance(session_id, str) and session_id else None,
            time.time(),
            window_minutes * SECONDS_PER_MINUTE,
        )

    @staticmethod
    def _all_questions_justified(hook_input: dict[str, Any], prefix: str) -> bool:
        """Return True iff tool_input.questions is non-empty and every question begins with prefix.

        FAIL FAST on schema violations (missing tool_input, missing questions,
        empty array, missing question text) — return False so the DENY path
        emits the guidance message. We never silently allow on malformed
        input.
        """
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        if not isinstance(tool_input, dict):
            return False

        questions = tool_input.get("questions")
        if not isinstance(questions, list) or not questions:
            return False

        for entry in questions:
            if not isinstance(entry, dict):
                return False
            text = entry.get("question")
            if not isinstance(text, str):
                return False
            if not text.lstrip().startswith(prefix):
                return False

        return True

    def get_claude_md(self) -> str | None:
        prefix = getattr(self, "_required_prefix", DEFAULT_REQUIRED_PREFIX)
        return f"{self._mode_claude_md(prefix)}{_SEAT_CLAUDE_MD}"

    def _mode_claude_md(self, prefix: str) -> str:
        if getattr(self, "_mode", MODE_STRICT) == MODE_UNATTENDED:
            return (
                "## ask_user_question_blocker — UNATTENDED: never ask, assume "
                "and continue\n\n"
                "This project runs unattended, so **every** `AskUserQuestion` "
                "is denied — including a properly justified one — unless a "
                "genuine human prompt arrived in this session within the last "
                "30 minutes (`human_presence_minutes`), in which case the "
                "session is attended for that window and the ordinary "
                f"attended rules apply (every question prefixed `{prefix}`). "
                "A cron tick, supervisor line, teammate message or task "
                "notification does not count as a human prompt. "
                "Otherwise nobody is "
                "reading the session; a question waits for an answer that "
                "never arrives, and the run hangs.\n\n"
                f"There is no `{prefix}` escape hatch in this mode. The prefix "
                "declares why you could not decide, and the problem is not "
                "your reasoning — it is that there is no one to decide "
                "instead.\n\n"
                "**What to do when you would have asked**:\n"
                "1. Choose the option you would have recommended. Where one "
                "option is the safe or reversible one, choose that.\n"
                "2. State the question and the answer you assumed, in your "
                "output text, so the transcript records the decision.\n"
                "3. Continue. A recorded assumption is recoverable; a hung "
                "session is not.\n\n"
                "```\n"
                "I would normally ask: <question>.\n"
                "Assumed answer: <your assumption>, because <reason>.\n"
                "Proceeding on that basis.\n"
                "```\n\n"
                "**The one exception**: a decision that is irreversible or "
                "destroys data should not be guessed. Stop, and say plainly "
                "what needed deciding and why you would not assume it."
            )
        return (
            "## ask_user_question_blocker — questions need `"
            f"{prefix}` justification\n\n"
            "AskUserQuestion calls are only allowed when every `question` "
            f"string begins with `{prefix}` (case-sensitive, leading "
            "whitespace OK). The convention mirrors the Stop handler's "
            "`STOPPING BECAUSE:` pattern — explicit declared intent gates "
            "the privilege of pausing the session.\n\n"
            "**Before asking, evaluate critically**:\n"
            "- Tautological/rhetorical questions with one obvious answer "
            '("Should I continue?", "Would you like me to proceed?") — '
            "do NOT ask. State the question and your assumed-correct answer "
            "in plain output text and proceed. The user is watching and will "
            "interrupt if the assumption is wrong.\n"
            "- Questions whose options reduce to **good vs. bad** are "
            "tautological — the answer is always the good option. Examples: "
            "best practice vs. bodge, increasing vs. decreasing code "
            "quality, delivering the requirement vs. not delivering it, "
            "fixing the failing test vs. leaving it broken, following "
            "project conventions vs. inventing your own. Do NOT ask; pick "
            "the good option and proceed.\n"
            '- Errors with a clear recovery path ("Should I fix the failing '
            'test?") — do NOT ask. Fix it.\n'
            "- Genuine choice questions where you cannot resolve the answer "
            "from context — these are the legitimate use case. Prefix every "
            f"question text with `{prefix} <one-line reason you cannot "
            "decide>` so the daemon allows the call through.\n\n"
            "**Audit log pattern** (preferred for tautological questions):\n"
            "```\n"
            "I would normally ask: <question>.\n"
            "Assumed answer: <your assumption>.\n"
            "Proceeding on that basis; the user will interrupt if wrong.\n"
            "```\n\n"
            f"**Escape hatch** (genuine ambiguity): prefix every question "
            f"text with `{prefix} <reason>`. Mixing prefixed and "
            "non-prefixed questions in one call still triggers a block — "
            "prefix all or none."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        prefix = DEFAULT_REQUIRED_PREFIX

        # Stated once; the prose is rendered from it (Plan 00243). This
        # handler shows that the payload is not a Write-only idea: what it
        # reads is `tool_input.questions`, so the probe IS that list, and a
        # sentence describing it could never be dispatched.
        def _ask(*questions: str) -> ToolPayload:
            return ToolPayload(
                tool_name=ToolName.ASK_USER_QUESTION,
                tool_input={
                    "questions": [
                        {
                            "question": question,
                            "header": "Probe",
                            "multiSelect": False,
                            "options": [
                                {"label": "Yes", "description": "proceed"},
                                {"label": "No", "description": "stop"},
                            ],
                        }
                        for question in questions
                    ]
                },
            )

        unjustified = _ask("Should I continue?")
        justified = _ask(f"{prefix} both options are valid. Which of A or B?")
        # The prefix-laundering shape: one justified question carrying an
        # unjustified one into the user's lap.
        mixed = _ask(f"{prefix} A or B?", "Should I continue?")

        # Mode-aware for the same reason get_rules() is, and the consequence is
        # sharper here: these probes are DISPATCHED against the running daemon
        # by the playbook harness. A probe declaring that a justified question
        # is allowed does not merely describe the wrong mode — it fails, and
        # reads as a defect in the handler rather than a stale declaration.
        if getattr(self, "_mode", MODE_STRICT) == MODE_UNATTENDED:
            return self._unattended_acceptance_tests(
                AcceptanceTest, RecommendedModel, TestType, unjustified, justified, mixed
            )

        return [
            AcceptanceTest(
                title="Deny AskUserQuestion without prefix",
                command=unjustified.as_instruction(),
                tool_payload=unjustified,
                description=(
                    "Tautological / unjustified questions are denied; agent "
                    "is instructed to state the assumed answer and proceed."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", prefix, r"(?i)assum"],
                safety_notes="Only active when explicitly enabled in config",
                test_type=TestType.BLOCKING,
                requires_event="PreToolUse for AskUserQuestion",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Allow AskUserQuestion when every question is prefix-justified",
                command=justified.as_instruction(),
                tool_payload=justified,
                description=(
                    "Genuinely-justified questions reach the user. The "
                    "prefix declares why the agent could not decide "
                    "autonomously."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Only active when explicitly enabled in config",
                test_type=TestType.BLOCKING,
                requires_event="PreToolUse for AskUserQuestion",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Deny mixed AskUserQuestion (some prefixed, some not)",
                command=mixed.as_instruction(),
                tool_payload=mixed,
                description=(
                    "Mixed calls are denied to close the prefix-laundering "
                    "loophole (one justified question carrying N "
                    "tautological ones into the user's lap)."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", prefix],
                safety_notes="Only active when explicitly enabled in config",
                test_type=TestType.BLOCKING,
                requires_event="PreToolUse for AskUserQuestion",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]

    def _unattended_acceptance_tests(
        self,
        acceptance_test: Any,
        recommended_model: Any,
        test_type: Any,
        unjustified: Any,
        justified: Any,
        mixed: Any,
    ) -> list[Any]:
        """Every shape denies, so the probes say so — the justified one loudest.

        Unattended, the interesting claim is not that a bad question is
        refused; it is that a GOOD one is refused too. That is the property the
        mode exists for, and the one a reader is most likely to disbelieve.
        """
        declarations = [
            (
                "Deny AskUserQuestion without prefix (unattended)",
                unjustified,
                "Denied as in every mode — but for the unattended reason, not the missing prefix.",
            ),
            (
                "Deny a properly justified AskUserQuestion (unattended)",
                justified,
                "The mode's whole point: nobody is reading this session, so a "
                "justification cannot change the outcome. Choose the option "
                "you would have recommended and state the assumption instead.",
            ),
            (
                "Deny mixed AskUserQuestion (unattended)",
                mixed,
                "Denied without reaching the prefix-laundering test, which "
                "unattended has nothing left to protect.",
            ),
        ]
        return [
            acceptance_test(
                title=title,
                command=payload.as_instruction(),
                tool_payload=payload,
                description=description,
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"(?i)unattended"],
                safety_notes="Only active when explicitly enabled in config",
                test_type=test_type.BLOCKING,
                requires_event="PreToolUse for AskUserQuestion",
                recommended_model=recommended_model.SONNET,
                requires_main_thread=True,
            )
            for title, payload, description in declarations
        ]
