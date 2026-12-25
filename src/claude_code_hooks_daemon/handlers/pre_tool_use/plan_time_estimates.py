"""PlanTimeEstimatesHandler - blocks time estimates in plan documents."""

import re
from pathlib import Path
from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_file_content, get_file_path
from claude_code_hooks_daemon.plan_qa.paths import is_journal_file
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

#: Acceptance-test fixture directory, below the gitignored acceptance root.
_FIXTURE_DIR: Final[str] = "acceptance-test-plantime"

_PLAN_ROOT_PART: Final[str] = "/Plan/"
#: The folder of a plan that holds analysis (GitHub #939).
_REPORTS_DIR_NAME: Final[str] = "reports"
#: How much of a matched text a refusal quotes.
_QUOTE_MAX_CHARS: Final[int] = 80

# Single source of truth for the one rule this handler enforces (Plan 00116,
# Decision B: a handler with one conceptual violation gets one Rule).
_RULE_WHY = "Time estimates in plans create false expectations and pressure"
_RULE_FIX = (
    "Break work into concrete tasks and implementation steps; let the user decide scheduling"
)
_RULE_VERBOSE = (
    "Plans should focus on WHAT needs to be done, not WHEN.\n\n"
    f"WHY: {_RULE_WHY}.\n\n"
    "✅ CORRECT APPROACH:\n"
    "  - Break work into concrete tasks\n"
    "  - Describe implementation steps\n"
    "  - Let user decide scheduling\n"
    "  - Focus on actionable work, not timelines"
)


class PlanTimeEstimatesHandler(PreToolUseHandlerBase):
    """Block time estimates in plan documents."""

    ESTIMATE_PATTERNS: ClassVar[list[str]] = [
        r"\*\*Estimated\s+Effort\*\*:\s*[^\n]*(?:hours?|minutes?|days?|weeks?)",
        r"Estimated\s+Effort:\s*[^\n]*(?:hours?|minutes?|days?|weeks?)",
        r"(?:Time\s+)?[Ee]stimated\s+(?:time)?:\s*[^\n]*(?:hours?|minutes?|days?|weeks?)",
        r"\*\*Total\s+Estimated\s+Time\*\*:\s*[^\n]*(?:hours?|minutes?|days?|weeks?)",
        r"Total\s+Estimated\s+Time:\s*[^\n]*(?:hours?|minutes?|days?|weeks?)",
        r"\*\*Target\s+Completion\*\*:\s*\d{4}-\d{2}-\d{2}",
        r"Target\s+Completion:\s*\d{4}-\d{2}-\d{2}",
        r"\*\*Completion\*\*:\s*\d{4}-\d{2}-\d{2}",
        r"Completion:\s*\d{4}-\d{2}-\d{2}",
        # Work estimate patterns (with context clues)
        r"\b(?:take|takes|require|requires|need|needs|approximately|about)\s+\d+[-]\d+\s*(?:hour|hr|minute|min|day|week|month)s?\b",
        r"\b(?:take|takes|require|requires|need|needs|approximately|about)\s+\d+\s+(?:hour|hr|minute|min|day|week|month)s?\b",
        r"\bPhase\s+\d+[^:]*:\s*[^\(]*\(\s*\d+[-]\d+\s*(?:hour|hr|minute|min|day|week)s?\s*\)",
        r"\bPhase\s+\d+[^:]*:\s*[^\(]*\(\s*\d+\s+(?:hour|hr|minute|min|day|week)s?\s*\)",
        r"\b(?:Total|Overall|Combined)[^\n:]*:\s*\d+[-]\d+\s*(?:hour|hr|minute|min|day|week)s?\b",
        r"\b(?:Total|Overall|Combined)[^\n:]*:\s*\d+\s+(?:hour|hr|minute|min|day|week)s?\b",
        r"\b\d+[-]\d+\s*(?:hour|hr|minute|min|day|week)s?\s+(?:of\s+)?(?:work|implementation|development|effort|time)\b",
        r"\b\d+\s+(?:hour|hr|minute|min|day|week)s?\s+(?:of\s+)?(?:work|implementation|development|effort|time)\b",
        r"\b(ETA|timeline|deadline|due date):\s*\d",
    ]

    # Technical terms that should NOT be flagged (feature descriptions)
    TECHNICAL_PATTERNS: ClassVar[list[str]] = [
        r"\bTTL\b",
        r"\bcache\b",
        r"\bretention\b",
        r"\bpolicy\b",
        r"\bwindow\b",
        r"\btimeout\b",
        r"\bexpir(?:e|es|ation|y)\b",
        r"\btracking\b",
        r"\btrial\b",
        r"\bperiod\b",
        r"\bsession\b",
        r"\brolling\b",
        r"\busage\b",
        r"\bAPI\b",
        r"\brate\s+limit",
    ]

    #: Unit alternation shared by the extra estimate patterns (abbreviations included).
    _UNIT: ClassVar[str] = (
        r"(?:h|hrs?|hours?|m|mins?|minutes?|d|days?|w|wks?|weeks?|months?|sprints?)"
    )
    #: Number or range, optionally fractional ("4", "2-3", "1.5").
    _NUM: ClassVar[str] = r"\d+(?:\.\d+)?(?:-\d+)?"

    #: Verbs that budget time for work. ONE constant feeds both the estimate pattern and
    #: the effort-word check, so a verb that makes a line an estimate also bars exempting it.
    _BUDGET_VERBS: ClassVar[str] = (
        r"(?:allow|budget|reserve|set\s+aside|plan\s+for|expect|give\s+(?:it|this)|spend)"
    )
    #: A tilde figure ("~4h"); never excused as a parameter.
    _TILDE_FIGURE_RE: ClassVar[re.Pattern[str]] = re.compile(
        rf"~\s*{_NUM}\s*{_UNIT}\b", re.IGNORECASE
    )
    #: Any approximate figure; withdraws the line-wide technical-word exemption.
    _APPROX_FIGURE_RE: ClassVar[re.Pattern[str]] = re.compile(
        rf"(?:~|\b(?:about|around|roughly|approximately))\s*{_NUM}\s*{_UNIT}\b", re.IGNORECASE
    )

    #: Estimate shapes the legacy patterns miss ("~4h", "ETA 2 weeks", "allow 30 minutes").
    #: Matching one also withdraws the line-wide technical-term exemption.
    EXTRA_ESTIMATE_PATTERNS: ClassVar[list[str]] = [
        rf"\b(?:ETA|duration|effort|estimates?|estimated)\b\s*[:=-]?\s*(?:about\s+|~\s*)?{_NUM}\s*{_UNIT}\b",
        rf"~\s*{_NUM}\s*{_UNIT}\b",
        rf"\b{_BUDGET_VERBS}\b[^\n.;]{{0,20}}?\b{_NUM}\s*{_UNIT}\b",
        rf"\btakes?\s+(?:\w+\s+){{0,3}}?~?{_NUM}\s*{_UNIT}\b",
        rf"\b{_NUM}\s*{_UNIT}\s+(?:of\s+)?(?:work|effort|dev\w*|implementation|review|testing|engineering|coding|time)\b",
        rf"\b(?:done|finished|complete|completed|ready|delivered|shipped)\s+(?:in|within)\s+(?:about\s+|~\s*)?{_NUM}\s*{_UNIT}\b",
        rf"\bfor\s+(?:this|the|each|that|a)\s+(?:task|phase|step|work|ticket|story|milestone|review|job|piece|change)\b[^\n]*?\b{_NUM}\s*{_UNIT}\b",
        rf"\b{_NUM}\s*{_UNIT}\b[^\n]*?\bfor\s+(?:this|the|each|that|a)\s+(?:task|phase|step|work|ticket|story|milestone|review|job|piece|change)\b",
        r"\b\d+(?:\.\d+)?\s*(?:person|man)-(?:days?|hours?|weeks?)\b",
        # A backticked key with a day-scale value is a schedule, whatever the key says.
        rf"`[A-Za-z_][\w.-]*\s*[:=]\s*(?:about\s+|~\s*)?{_NUM}\s*(?:d|days?|w|wks?|weeks?|months?)\b",
        rf"\b(?:work|tasks?|phase|step|time|cost)\s*[:=-]\s*(?:about\s+|~\s*)?{_NUM}\s*{_UNIT}\b",
    ]

    #: Second, minute and hour figures: the only durations a parameter statement can excuse.
    _SHORT_DURATION_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"\b\d+(?:-\d+)?\s*(?:h|hrs?|hours?|mins?|minutes?|s|secs?|seconds?|ms)\b", re.IGNORECASE
    )
    #: Day-scale or longer figures and effort units: never excused by a parameter statement.
    _LONG_DURATION_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"\b\d+(?:-\d+)?\s*(?:d|days?|wks?|weeks?|months?|years?|"
        r"(?:person|man)-(?:days?|hours?|weeks?)|sprints?|story\s+points?)\b",
        re.IGNORECASE,
    )
    #: Words that make a duration an effort or schedule statement (fail closed).
    _EFFORT_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"\b(?:takes?|taking|needs?|requires?|estimat\w*|effort|ETA|deadline|due|sprint|work|"
        rf"implement\w*|develop\w*|phase\s+\d+|total|overall|combined|{_BUDGET_VERBS}|"
        r"for\s+(?:this|the|each|that|a)\s+(?:task|phase|step|ticket|story|milestone|review|job|"
        r"piece|change))\b",
        re.IGNORECASE,
    )
    _SHORT_UNIT: ClassVar[str] = r"(?:ms|s|secs?|seconds?|mins?|minutes?|hrs?|hours?|h)"
    _PARAM_NOUN: ClassVar[str] = (
        r"(?:TTL|time-to-live|timeouts?|cooldowns?|intervals?|backoff|debounce|jitter|delay|"
        r"expiry|grace\s+period|window|max[_ -]?age|lease|heartbeat)"
    )
    _PARAM_VERB: ClassVar[str] = (
        r"(?:expires?|retr(?:y|ies)|polls?|refreshe?s?|sleeps?|debounces?|rotates?|"
        r"re-?checks?|flush(?:es)?|times?\s+out|evicts?)"
    )
    _PARAM_FIGURE: ClassVar[str] = (
        rf"(?:(?:about|around|roughly|approximately)\s+|~\s*)?\d+(?:\.\d+)?\s*-?\s*{_SHORT_UNIT}\b"
    )
    #: A short duration that states a behaviour parameter by ADJACENCY: parameter noun then the
    #: figure ("TTL 24 hours", "cooldown of about 8 minutes"), the figure then the noun
    #: ("a 5 minute timeout", "8 minutes of cooldown"), or a parameter verb then after/every.
    #: Arbitrary words between noun and figure are not allowed ("timeout for this task: 2 days").
    _PARAM_SPAN_RE: ClassVar[re.Pattern[str]] = re.compile(
        rf"\b{_PARAM_NOUN}\b(?:\s*[:=]|\s+(?:is|are|of|set\s+to|defaults?\s+to|to|at))*\s*{_PARAM_FIGURE}"
        rf"|(?<!~)(?<!~ )(?<!about )(?<!around )(?<!roughly )(?<!approximately )"
        rf"\b\d+(?:\.\d+)?\s*-?\s*{_SHORT_UNIT}\s*(?:of\s+)?{_PARAM_NOUN}\b"
        rf"|\b{_PARAM_VERB}\b(?:\s+\w+){{0,2}}?\s+(?:after|every|each|within)\s+{_PARAM_FIGURE}",
        re.IGNORECASE,
    )
    #: Inline code span that is a config assignment (`max_age_days: 30`); group 1 is the key.
    _CONFIG_SPAN_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"`([A-Za-z_][\w.-]*)\s*[:=][^`\n]*`",
    )
    #: Keys that name a behaviour parameter. Only a span with such a key is blanked, so a
    #: backticked estimate key (`Total: 3 days`, `time: 3 days`) is still detected.
    _PARAM_KEY_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"ttl|timeout|interval|retention|max[_.-]?age|expir|delay|backoff|cooldown|window|"
        r"lease|heartbeat|debounce|jitter|poll|retry|retries|sleep|period",
        re.IGNORECASE,
    )
    #: Key words that mark an estimate even when a parameter word is also in the key.
    _ESTIMATE_KEY_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"estimat|effort|eta|deadline|due|completion|take|work|total|overall|phase|step|task|"
        r"time(?:line)?$|cost",
        re.IGNORECASE,
    )
    _CLAUSE_BOUNDARY_RE: ClassVar[re.Pattern[str]] = re.compile(r"[;,]|\.\s")

    defect_class: ClassVar[DefectClass | None] = DefectClass.PLAN_TIME_ESTIMATE

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.PLAN_TIME_ESTIMATES,
            priority=Priority.PLAN_TIME_ESTIMATES,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.PLANNING,
                # BLOCKING, not ADVISORY: `handle()` returns Decision.DENY
                # unconditionally for a matched time estimate. The generated
                # handler table renders whatever is declared here, so an
                # ADVISORY tag advertised this blocker as a mere warning.
                HandlerTag.BLOCKING,
                HandlerTag.NON_TERMINAL,
            ],
        )
        self._rule = Rule(
            rule_id=RuleID.PLAN_TIME_ESTIMATE,
            blocked="Time estimates not allowed in plan documents",
            why=_RULE_WHY,
            fix=_RULE_FIX,
            verbose=_RULE_VERBOSE,
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if writing time estimates to plan files."""
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name not in [ToolName.WRITE, ToolName.EDIT]:
            return False

        file_path = get_file_path(hook_input)
        if not file_path or _PLAN_ROOT_PART not in file_path or not file_path.endswith(".md"):
            return False

        # Plan 00190: a journal is an APPEND-ONLY record of what actually
        # happened, not a plan document. "this took two hours" in a journal is
        # a historical fact, not a forward estimate, so the plan-document rule
        # must never reach it. ``is_journal_file`` is the shared, config-
        # independent predicate: it exempts by LOCATION (anything inside a
        # journal directory, however its name is spelled) as well as by
        # day-file grammar. Keying on the name alone let a typo'd date
        # re-enable plan rules on journal content.
        if is_journal_file(Path(file_path)):
            return False

        # Block if ANY estimate has no co-located technical term on its own line.
        # Scoping the technical-term exemption to the matched estimate's line
        # prevents a single technical keyword anywhere in the document from
        # whitelisting every estimate (a trivial whole-document bypass).
        return self._first_estimate(hook_input) is not None

    @staticmethod
    def _judged_text(hook_input: dict[str, Any]) -> str:
        """The text the call adds: all of a Write, the new text of an Edit."""
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.EDIT:
            return str(hook_input.get(HookInputField.TOOL_INPUT, {}).get("new_string") or "")
        return get_file_content(hook_input) or ""

    @staticmethod
    def _is_report(file_path: str) -> bool:
        """Whether the file lies in the reports folder of a plan."""
        *folders, _name = file_path.rpartition(_PLAN_ROOT_PART)[2].split("/")
        return _REPORTS_DIR_NAME in folders

    def _states_a_derived_duration(self, line: str) -> bool:
        """Whether hedged figures are the only thing on the line that reads as an estimate.

        In a report "the drive is spent in about 23 months" is a result. An effort word
        on the line, or any other estimate shape, makes it a statement about the work.
        """
        if self._EFFORT_RE.search(line):
            return False
        return self._estimate_match(self._APPROX_FIGURE_RE.sub(" ", line)) is None

    def _first_estimate(self, hook_input: dict[str, Any]) -> tuple[int, str] | None:
        """The first estimate that nothing exempts: its line number and the matched text."""
        in_report = self._is_report(get_file_path(hook_input) or "")
        for number, raw_line in enumerate(self._judged_text(hook_input).splitlines(), start=1):
            line = self._CONFIG_SPAN_RE.sub(self._blank_parameter_span, raw_line)
            found = self._estimate_match(line)
            if found is None:
                continue
            if in_report and self._states_a_derived_duration(line):
                continue
            if self._technical_term_exempts(line):
                continue
            if not self._all_durations_are_parameters(line):
                return number, found
        return None

    def _blank_parameter_span(self, match: re.Match[str]) -> str:
        """Blank a config span whose key is a genuine parameter key; keep any other span.

        A span whose value is a tilde or day-scale figure is kept, so the estimate
        patterns still see it ("`cutover_window: ~4h`" is not a parameter).
        """
        key = match.group(1)
        span = match.group(0)
        if self._TILDE_FIGURE_RE.search(span) or self._LONG_DURATION_RE.search(span):
            return span
        if self._PARAM_KEY_RE.search(key) and not self._ESTIMATE_KEY_RE.search(key):
            return " "
        return match.group(0)

    def _technical_term_exempts(self, line: str) -> bool:
        """Return True when a technical term legitimately excuses the whole line.

        The legacy line-wide exemption is withdrawn once the line carries an effort
        word or an extra estimate shape, so a parameter word cannot launder
        "timeout for this task: 2 days".
        """
        if not self._line_has_technical_term(line):
            return False
        if self._EFFORT_RE.search(line):
            return False
        if self._APPROX_FIGURE_RE.search(line):
            return False
        return not self._line_has_extra_estimate(line)

    def _all_durations_are_parameters(self, line: str) -> bool:
        """Return True when every duration on the line states a behaviour parameter.

        A duration is a parameter only when a parameter span (see ``_PARAM_SPAN_RE``)
        covers it, its clause has no effort word, and nothing else in the clause is
        a duration. Day-scale figures are never covered. A table row, a heading, or
        a line with no covered duration (a bare date) is never exempt. The line is
        split into clauses once.
        """
        if line.lstrip().startswith(("|", "#")):
            return False
        found_parameter = False
        for clause in self._CLAUSE_BOUNDARY_RE.split(line):
            if self._TILDE_FIGURE_RE.search(clause):
                return False
            remainder = self._PARAM_SPAN_RE.sub(" ", clause)
            if self._LONG_DURATION_RE.search(remainder) or self._SHORT_DURATION_RE.search(
                remainder
            ):
                return False
            if remainder != clause:
                if self._EFFORT_RE.search(clause):
                    return False
                found_parameter = True
        return found_parameter

    def _estimate_match(self, line: str) -> str | None:
        """The text of the first blocked estimate pattern the line matches, if any."""
        for pattern in (*self.ESTIMATE_PATTERNS, *self.EXTRA_ESTIMATE_PATTERNS):
            found = re.search(pattern, line, re.IGNORECASE)
            if found is not None:
                return found.group(0)
        return None

    def _line_has_extra_estimate(self, line: str) -> bool:
        """Return True if the line matches an extra (non-legacy) estimate shape."""
        return any(
            re.search(pattern, line, re.IGNORECASE) for pattern in self.EXTRA_ESTIMATE_PATTERNS
        )

    def _line_has_technical_term(self, line: str) -> bool:
        """Return True if the line contains a technical-term exemption."""
        return any(re.search(pattern, line, re.IGNORECASE) for pattern in self.TECHNICAL_PATTERNS)

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [self._rule]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block time estimates with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). An event with no
        transcript_path fails toward verbose every time, since there is no
        key to track disclosure state against.
        """
        file_path = get_file_path(hook_input)

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.PLAN_TIME_ESTIMATE):
            message = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.PLAN_TIME_ESTIMATE)
            message = self._formatter.verbose(self._rule)

        matched = ""
        estimate = self._first_estimate(hook_input)
        if estimate is not None:
            number, text = estimate
            if len(text) > _QUOTE_MAX_CHARS:
                text = f"{text[:_QUOTE_MAX_CHARS]}..."
            matched = f'\nMatched: "{text}" (line {number} of the text)'
        return GatingResult(
            decision=Decision.DENY,
            reason=f"{message}\n\nFile: {file_path}{matched}",
        )

    def get_claude_md(self) -> str | None:
        return (
            "## plan_time_estimates — plans describe WHAT, not WHEN\n\n"
            "A `Write`/`Edit` that puts time estimates into a plan document is "
            "blocked — that is any "
            "`CLAUDE/Plan/**/*.md` EXCEPT anything under a plan's `JOURNAL/`. Plans "
            "capture the work to be done, not how long it will take.\n\n"
            "**Everything under `JOURNAL/` is exempt** — entry files "
            "(`YYYY-MM-DD/HHMMSSZ-<category>-<hex>.md`), legacy day-files "
            "(`NNNNN-Journal-YY-MM-DD.md`) and any other file in there. A journal "
            "records what actually happened, so an elapsed duration is a historical "
            "fact, not a forward estimate. The exemption is by LOCATION as well as by "
            "filename, so a mis-named journal file stays exempt.\n\n"
            "**A file under a plan's `reports/` may state a derived or measured duration** "
            "(`the drive is spent in about 23 months`): a hedged figure on a line with no "
            "effort word. An effort or schedule statement is refused there too.\n\n"
            "**Blocked in plan documents:**\n\n"
            "- Effort estimates — `**Estimated Effort**: 4 hours`, `Total Estimated Time: 2 days`\n"
            "- Per-phase durations — `Phase 1: ... (3 days)`, `takes 8-12 hours`\n"
            "- Target/completion dates — `**Target Completion**: 2026-06-30`, "
            "`Completion: 2026-06-30`\n"
            "- `ETA:`, `timeline:`, `deadline:`, `due date:` lines\n\n"
            "**Instead:** break work into concrete tasks and implementation steps, and "
            "let the user decide scheduling. A duration that states a behaviour parameter "
            "(`cache TTL 24 hours`, `retry every 30 seconds`, `a 5 minute timeout`, an inline "
            "`max_age_days: 30` config key) is allowed; any duration next to an effort word, "
            "or a day-scale figure not tied to a parameter noun, is blocked."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Plan Time Estimates."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Stated once; the prose is rendered from it (Plan 00243).
        probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "Plan", "001-test", "PLAN.md"),
                "content": "# Plan 001\n\n**Estimated Effort**: 4 hours\n\nTask list here.",
            },
        )

        return [
            AcceptanceTest(
                title="Block time estimates in plan",
                command=probe.as_instruction(),
                tool_payload=probe,
                description="Blocks time estimates in plan documents (plans focus on WHAT not WHEN)",
                expected_decision=Decision.DENY,
                # Case class because the deny opens "Time estimates not
                # allowed..." and these patterns are case-sensitive regexes,
                # as `[Pp]lan` elsewhere already assumes. A human tester ticks
                # the lowercase spelling off against the capitalised sentence
                # without noticing; a harness cannot, and reports the handler
                # as denying for the wrong reason.
                expected_message_patterns=[r"[Tt]ime estimate", r"BLOCKED"],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. Handler blocks "
                    "Write before file is created."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[f"mkdir -p untracked/acceptance/{_FIXTURE_DIR}/Plan/001-test"],
                cleanup_commands=[f"rm -rf untracked/acceptance/{_FIXTURE_DIR}"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
