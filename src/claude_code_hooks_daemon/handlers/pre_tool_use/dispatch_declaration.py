"""DispatchDeclarationHandler - enforce the file-handoff contract at dispatch time.

Plan 00307 Task 2.1. A dispatched subagent's final message travels back to
the coordinator over a bounded-size wire channel: Task 1.1's reproduction
found a ~24k-token inline return silently elided in the MIDDLE by the
harness, with both start/end sentinels surviving intact — so a coordinator
can receive a report that LOOKS complete while silently missing content.
Enforcement at return (SubagentStop) cannot undo that on its own; the other
half of the fix is at dispatch time, before the subagent starts: every
dispatch prompt should declare WHERE its long-form output goes.

This handler runs on every ``Task`` tool dispatch and checks the prompt for
one of two declarations:

- a plan-folder path — which then IS the canonical home for the agent's
  ``subagent-reports/`` artefacts, or
- an explicit "not plan work" statement paired with a declared file
  destination for anything it writes.

Absent either, the contract is injected as ``additionalContext`` (advisory,
the default) or the dispatch is denied (strict mode, opt-in via
``dispatch_declaration.options.strict``).

The plan folder is the DEFAULT destination because ``subagent-reports/`` is
tracked, and the fallback directory is gitignored (ledger 00422 N5: twenty
release-review findings sat one container restart from loss there). A
dispatch that names a plan folder but sends its report to the fallback is
advised, never denied.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import (
    SUBAGENT_DISPATCH_TOOL_NAMES,
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.branch_reject_markers import is_reviewer_dispatch
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.utils.option_coercion import coerce_bool_option
from claude_code_hooks_daemon.utils.subagent_report_paths import (
    DEFAULT_REPORT_DIR,
)
from claude_code_hooks_daemon.utils.subagent_tool_resolution import (
    resolve_agent_can_write,
    resolve_lookup_root,
)

# Fallback location for dispatches that are genuinely plan-less. Configurable
# via dispatch_declaration.options.fallback_report_dir. Same default as
# subagent_report_persistence's auto-save target (DEFAULT_REPORT_DIR) --
# not the same setting (this one is user-declarable per dispatch prompt,
# that one is the daemon's own unconditional safety net), but sharing a
# default keeps the two mentions in `_contract_text()` pointing at the same
# place when a project has not overridden either.
_DEFAULT_FALLBACK_REPORT_DIR = DEFAULT_REPORT_DIR

# Fallback plan directory, used only when no ProjectLayout facade was
# injected (e.g. a handler constructed directly in a unit test). Mirrors
# PlanWorkflowConfig.directory's default exactly -- same idiom as
# plan_workflow.py's `_FALLBACK_PLAN_DIR`.
_FALLBACK_PLAN_DIR: Final[str] = "CLAUDE/Plan"

# "Not plan work" declaration — deliberately narrow phrasing, not a bare
# "not a plan" substring, so it does not false-fire on unrelated prose.
NOT_PLAN_WORK_PATTERN: Final[re.Pattern[str]] = re.compile(r"\bnot\s+plan\s+work\b", re.IGNORECASE)

# A verb ("write"/"save"/"report"/"output"/"store") followed by
# "to"/"in"/"under"/"into": the lead of a destination that names a specific
# directory, used to spot a report sent to the gitignored fallback.
_DESTINATION_LEAD: Final[str] = (
    r"\b(?:writ(?:e|es|ten)|sav(?:e|es|ed)|report(?:s|ed)?|output(?:s|ted)?|stor(?:e|es|ed))\b"
    r"\s+(?:it\s+)?(?:to|in|under|into)\s+"
)

# A write-destination KEYWORD: a verb OR noun that names writing output
# somewhere ("write"/"save"/"report"/"output"/"store"/"file"). Plan 00466
# N31: the original grammar required one of these immediately followed by
# "to"/"in"/"under"/"into" and then whitespace, which missed a brief phrased
# as a label — "File to write to: <path>" — because the colon after "to"
# broke the required whitespace, and "file" as a noun was not in the list at
# all. Matched on its own (no fixed preposition); see
# ``_prompt_declares_destination`` for how it is paired with a path.
_DESTINATION_KEYWORD_PATTERN = re.compile(
    r"\b(?:writ(?:e|es|ten|ing)|sav(?:e|es|ed|ing)|report(?:s|ed|ing)?"
    r"|output(?:s|ted|ting)?|stor(?:e|es|ed|ing)|files?)\b",
    re.IGNORECASE,
)

# The report folder inside a plan folder, tracked by git with the plan.
_PLAN_REPORTS_SUBDIR: Final[str] = "subagent-reports/"

# A path-shaped token: a "/" with non-space characters on both sides (e.g.
# "CLAUDE/Plan/00307-x/report.md", "/tmp/out.txt", "untracked/scratch/ttl-5m/<unix>-x").
# Loose by design — this only needs to distinguish "names a path" from
# "names nothing", not parse a full path grammar.
_PATH_TOKEN_PATTERN = re.compile(r"\S*/\S+")

# A "clause" boundary: sentence-ending punctuation or a newline. Splitting on
# this (rather than pairing a keyword with ANY path anywhere in the prompt)
# is what keeps the Plan 00460 review finding m4 distinction intact — a
# prompt that names a plan-folder path in one sentence and then says "write
# your findings there" in the next must NOT count as declaring a
# destination: the keyword and the path are in different clauses.
_CLAUSE_BOUNDARY_PATTERN = re.compile(r"[.!?\n]+")

# The one rule behind the opt-in strict-mode deny. Advisory mode (the default)
# never blocks, so it never prints this ID.
_RULE: Final[Rule] = Rule(
    rule_id=RuleID.DISPATCH_DECLARATION_MISSING,
    blocked="a `Task` dispatch prompt that declares no plan folder and no non-plan destination (strict mode)",
    why="A subagent's long-form reply travels over a bounded channel that silently elides an oversized inline report, so its output must go to a declared file",
    fix="Name the plan folder the dispatch belongs to, or say 'not plan work' and declare where its files go",
    verbose=(
        "`dispatch_declaration` is running with `strict: true`, so a dispatch prompt\n"
        "must declare where its reports go: the dispatching plan's folder (reports\n"
        "land in its tracked `subagent-reports/`), or an explicit 'not plan work'\n"
        "plus a declared file destination. The reason below names the exact forms."
    ),
)


def _prompt_declares_destination(prompt: str) -> bool:
    """True if a destination keyword and a path token appear in the same clause.

    A keyword match that falls INSIDE a path token does not count: a plan
    folder name like ``00307-subagent-file-based-report-handoff`` contains
    the substrings "file" and "report" as hyphen-bounded words, and without
    this exclusion a bare plan-folder mention would wrongly count as
    declaring a destination (regressing Plan 00460 review finding m4).
    """
    for clause in _CLAUSE_BOUNDARY_PATTERN.split(prompt):
        path_spans = [m.span() for m in _PATH_TOKEN_PATTERN.finditer(clause)]
        if not path_spans:
            continue
        for kw_match in _DESTINATION_KEYWORD_PATTERN.finditer(clause):
            kw_start, kw_end = kw_match.span()
            inside_a_path = any(
                kw_start >= p_start and kw_end <= p_end for p_start, p_end in path_spans
            )
            if not inside_a_path:
                return True
    return False


class DispatchDeclarationHandler(PreToolUseHandlerBase):
    """Advise or (strict mode) require a file-handoff declaration on Task dispatch.

    Silent when the dispatch prompt already declares a plan folder OR an
    explicit non-plan destination. Otherwise injects the contract as
    ``additionalContext`` (default) or denies (strict mode).
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DISPATCH_DECLARATION,
            priority=Priority.DISPATCH_DECLARATION,
            terminal=False,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.ADVISORY,
                HandlerTag.NON_TERMINAL,
                # Advisory in the default config, but opt-in strict mode
                # denies an undeclared dispatch -- the deny path is real,
                # not merely theoretical, so it is tagged BLOCKING too
                # (test_declared_behaviour_matches_source.py).
                HandlerTag.BLOCKING,
            ],
        )
        # Config flags, declared here so mypy can verify them and a typo in a
        # config setter surfaces as a normal attribute (fail-fast).
        # `Any`, not `bool`: options arrive by blind setattr from YAML, so a
        # string value is a real runtime possibility `_is_strict()` guards
        # against via the shared `coerce_bool_option` helper (peer callers:
        # bash_safe_mode's `_min_statements: Any` and
        # subagent_report_size_blocker's `_threshold_chars: Any`, both
        # coerced through that same module's `coerce_int_option`, for the
        # identical mypy redundant-expr concern).
        self._strict: Any = False
        self._fallback_report_dir: str = _DEFAULT_FALLBACK_REPORT_DIR
        # Test-only override for the Plan 00460 Task 1.4 Write-capability
        # lookup (mirrors subagent_report_size_blocker's identically-named
        # attribute): production resolves lazily via resolve_lookup_root().
        self._project_root: Path | None = None
        # Test-only override for resolve_agent_can_write's `config_dir` param
        # (mirrors subagent_report_size_blocker's identically-named
        # attribute, review finding m10): production leaves this None, which
        # resolves lazily to the real Claude config dir (Plan 00468 G13).
        self._config_dir: Path | None = None

    def _plan_dir(self) -> str:
        """Configured plan directory (facade, or the matching default).

        ``_project_layout`` is injected onto every handler instance
        unconditionally (registry.py), unlike ``_track_plans_in_project``
        which the registry only injects into PLANNING-tagged handlers. This
        handler is tagged WORKFLOW/ADVISORY/BLOCKING, not PLANNING, so the
        facade -- already the general-purpose home for this exact question,
        precedented in ``plan_workflow.py``'s identically-named method -- is
        the route that needs no tag change. Same idiom as
        ``markdown_organization.py`` and ``recovery_cron_advisor.py``.
        """
        layout = self._project_layout
        return layout.plan_dir if layout is not None else _FALLBACK_PLAN_DIR

    def _plan_path_pattern(self) -> re.Pattern[str]:
        """A plan-folder path built from the configured plan directory.

        The configured directory followed by a 5-digit plan number and a
        dash. Matched loosely (no anchors) so it fires whether the prompt
        writes an absolute path, a relative one, or wraps it in
        punctuation/backticks. ``re.escape`` guards against a configured
        directory that happens to contain regex metacharacters.
        """
        return re.compile(rf"{re.escape(self._plan_dir())}/\d{{5}}-[\w.-]*", re.IGNORECASE)

    def _fallback_destination_pattern(self) -> re.Pattern[str]:
        """A declared destination under the gitignored fallback directory.

        An optional absolute prefix is allowed, so ``/workspace/untracked/...``
        counts as well as ``untracked/...``. A bare mention of the directory is
        not a destination and does not match.
        """
        return re.compile(
            _DESTINATION_LEAD + r"[`'\"]?(?:\S*/)?" + re.escape(self._fallback_report_dir),
            re.IGNORECASE,
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for a subagent dispatch (Task/Agent) carrying a non-empty prompt."""
        if hook_input.get(HookInputField.TOOL_NAME) not in SUBAGENT_DISPATCH_TOOL_NAMES:
            return False

        tool_input = hook_input.get(HookInputField.TOOL_INPUT, {})
        if not isinstance(tool_input, dict):
            return False

        prompt = tool_input.get("prompt")
        subagent_type = tool_input.get("subagent_type")
        if isinstance(prompt, str) and is_reviewer_dispatch(
            subagent_type if isinstance(subagent_type, str) else "", prompt
        ):
            # Plan 00620: a branch-reject review prompt is daemon-composed and must
            # reach the reviewer byte for byte; branch_reject_dispatch_gate judges it.
            return False
        return bool(prompt)

    def _has_declaration(self, prompt: str) -> bool:
        """True if the prompt names a plan folder OR a non-plan-work destination."""
        if self._plan_path_pattern().search(prompt):
            return True
        return bool(NOT_PLAN_WORK_PATTERN.search(prompt) and _prompt_declares_destination(prompt))

    def _contract_text(self) -> str:
        return (
            "📋 DISPATCH DECLARATION (Plan 00307): this dispatch prompt does not "
            "declare where long-form output goes. Either:\n\n"
            "1. DEFAULT — name the plan folder this dispatch belongs to (e.g. "
            f"`{self._plan_dir()}/NNNNN-name/`). Its reports then go to "
            f"`<plan-folder>/{_PLAN_REPORTS_SUBDIR}{{yymmdd}}-{{agent-name}}-{{model}}.md`, "
            "which is TRACKED: commit them with the plan, so the evidence "
            "survives a container restart. Or:\n"
            "2. Only when no plan applies, state explicitly that this is 'not "
            "plan work' AND declare where any files it creates go (fallback: "
            f"`{self._fallback_report_dir}{{yymmdd}}-{{agent-name}}-"
            "{model}.md`, same filename convention, but gitignored — anything "
            "written there is lost when the container goes).\n\n"
            "Either way: long-form output goes to a FILE, never inline. The "
            "agent's final message should be a short completion summary plus "
            "the file path — a subagent's return travels over a bounded-size "
            "channel that silently elides an oversized inline report.\n\n"
            "Safety net either way (Plan 00460): the daemon auto-saves this "
            "agent's full final reply to a gitignored file under "
            f"`{DEFAULT_REPORT_DIR}` when it stops, regardless of what is "
            "declared above — but that is a fallback for recovering an "
            "oversized reply, not a substitute for declaring the real "
            "destination its work belongs at."
        )

    def _untracked_plan_report_text(self, plan_folder: str) -> str:
        """Ledger 00422 N5: plan work declared a gitignored report destination."""
        return (
            "📋 UNTRACKED REPORT FOR PLAN WORK (ledger 00422 N5): this dispatch "
            f"belongs to `{plan_folder}` but sends its report to "
            f"`{self._fallback_report_dir}`, which is gitignored — a container "
            "restart loses it and nothing reports the loss. Send it to "
            f"`{plan_folder}/{_PLAN_REPORTS_SUBDIR}{{yymmdd}}-{{agent-name}}-{{model}}.md` "
            "instead, which is tracked and is committed with the plan. The "
            "gitignored directory is the fallback only when no plan applies."
        )

    def _untracked_plan_report(self, prompt: str) -> str | None:
        """The N5 advisory text, or None when the dispatch is not that shape."""
        plan_match = self._plan_path_pattern().search(prompt)
        if plan_match is None or not self._fallback_destination_pattern().search(prompt):
            return None
        return self._untracked_plan_report_text(plan_match.group(0).rstrip("/."))

    def _read_only_mismatch_text(self, agent_type: str) -> str:
        """Plan 00460 Task 1.4: the dispatch names a report path but
        ``agent_type`` cannot Write one there."""
        return (
            f"⚠️ READ-ONLY AGENT DISPATCH (Plan 00460): `{agent_type}` has no "
            "`Write` tool, but this prompt declares a report destination. It "
            "cannot write a report file there.\n\n"
            "That destination is not this agent's only route to safety, "
            "though: the daemon auto-saves its full final reply to a "
            f"gitignored file under `{DEFAULT_REPORT_DIR}` when it stops, "
            "no `Write` tool required. Ask for a short completion summary "
            "and read the saved path back from its reply, or dispatch a "
            "writable agent type instead if the declared destination is "
            "the one that actually needs the report. Do NOT let it fall "
            "back to a Bash heredoc/redirect/`tee` to work around this — "
            "that reaches disk unexamined by the content guards a `Write` "
            "tool call would get."
        )

    def _read_only_dispatch_mismatch(
        self, hook_input: dict[str, Any], has_destination: bool
    ) -> str | None:
        """The Task 1.4 advisory text, or None when it does not apply.

        Only fires when the prompt declares an explicit report DESTINATION
        (``has_destination``, a caller-supplied ``_prompt_declares_destination``
        match) — review finding m4: gating this on ``_has_declaration``
        over-fired, because that also matches a prompt that only mentions a
        plan folder as CONTEXT (e.g. "This is Plan 00307 work ... Write your
        findings there", naming no path directly), which commits the agent
        to nothing a `Write`-less type could fail at. ``has_destination`` is
        computed once by the caller (`handle`), not re-evaluated here, since
        it is already known at the call site.
        """
        if not has_destination:
            return None
        tool_input = hook_input.get(HookInputField.TOOL_INPUT, {})
        subagent_type = tool_input.get("subagent_type") if isinstance(tool_input, dict) else None
        if not isinstance(subagent_type, str):
            return None
        root = resolve_lookup_root(self._project_root, getattr(self, "_workspace_root", None))
        if resolve_agent_can_write(subagent_type, root, config_dir=self._config_dir) is False:
            return self._read_only_mismatch_text(subagent_type)
        return None

    def _is_strict(self) -> bool:
        """Coerced ``strict`` option.

        Options arrive by blind ``setattr`` from YAML, so the type is not
        trusted: a YAML author writing ``strict: "false"`` (a string) would
        otherwise be silently treated as truthy Python and get an unwanted
        DENY. Delegates to the shared :func:`coerce_bool_option` (Plan 00311
        Task 1.5): a real ``bool`` is used as-is; a string is matched
        case-insensitively against ``"true"``/``"false"``; anything else
        (including a genuinely malformed value) degrades to the advisory
        default (``False``) rather than surprising the caller with strict
        enforcement.
        """
        return coerce_bool_option(self._strict, default=False)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Silent when declared; otherwise advise (default) or deny (strict).

        The Plan 00460 read-only-dispatch advisory is a SEPARATE, always-
        advisory check layered on top: it can fire alongside "declared"
        (the normal ALLOW-silent path gets non-empty context instead) but
        never overrides strict mode's deny for an UNDECLARED dispatch —
        Task 1.4 is scoped to a declared report path, so the two paths never
        compete for the same dispatch.
        """
        tool_input = hook_input.get(HookInputField.TOOL_INPUT, {})
        prompt = tool_input.get("prompt", "") if isinstance(tool_input, dict) else ""

        if self._has_declaration(prompt):
            has_destination = _prompt_declares_destination(prompt)
            advisories = (
                self._untracked_plan_report(prompt),
                self._read_only_dispatch_mismatch(hook_input, has_destination),
            )
            context = [text for text in advisories if text is not None]
            return GatingResult(decision=Decision.ALLOW, context=context)

        if self._is_strict():
            return GatingResult(
                decision=Decision.DENY,
                reason=f"{RuleFormatter().headline(_RULE)}\n\n{self._contract_text()}",
            )

        return GatingResult(decision=Decision.ALLOW, context=[self._contract_text()])

    def get_rules(self) -> list[Rule]:
        """The rule behind the opt-in strict-mode deny (silent while ``strict`` is off)."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        return (
            "## dispatch_declaration — declare where a subagent's reports go\n\n"
            "Every `Task` dispatch prompt should declare where its reports go. "
            "**The default is the dispatching plan's folder**: name it, and "
            "reports live under "
            "`<plan-folder>/subagent-reports/{yymmdd}-{agent-name}-{model}.md`, "
            "which is TRACKED — commit them with the plan. Only when no plan "
            "applies, say this is 'not plan work' plus where any created files "
            "go (fallback: `"
            f"{_DEFAULT_FALLBACK_REPORT_DIR}{{yymmdd}}-{{agent-name}}-"
            "{model}.md`, which is gitignored and lost when the container "
            "goes). A dispatch that names a plan folder but sends its report "
            "to the gitignored fallback gets an advisory naming the plan's "
            "`subagent-reports/` instead.\n\n"
            "**Long-form output goes to a file, never inline** — a subagent's "
            "final message travels over a bounded-size wire channel that "
            "silently elides an oversized inline report in the MIDDLE, so a "
            "coordinator can receive what looks like a complete report while "
            "content is missing. Reply with a short summary + file path.\n\n"
            "Advisory by default (context injected when the declaration is "
            "missing); a project may opt into strict mode, which denies an "
            "undeclared dispatch.\n\n"
            "**Safety net (Plan 00460 Task 1.6):** whatever is declared or "
            "not, the daemon separately auto-saves every dispatched agent's "
            f"full final reply to a gitignored file under `{DEFAULT_REPORT_DIR}` "
            "at SubagentStop, regardless of agent type or `Write` access. "
            "That is a fallback for recovering an oversized reply, not a "
            "substitute for declaring the real destination the work "
            "belongs at.\n\n"
            "**Separately (Plan 00460 Task 1.4):** when the dispatch DOES "
            "declare a report destination but `subagent_type` resolves to "
            "an agent with no `Write` tool (a documented read-only "
            "built-in, or a project, user or enabled Claude Code plugin "
            "agent whose frontmatter omits `Write`), an ADVISORY fires — "
            "never a deny — pointing at the "
            "daemon's auto-saved path above and warning against a Bash "
            "write-around."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the dispatch declaration handler."""
        from claude_code_hooks_daemon.constants.tools import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        undeclared_probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                "description": "summarise findings",
                "prompt": "Read the three files under src/ and summarise what they do.",
            },
        )
        declared_probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                "description": "summarise findings",
                "prompt": (
                    "Write your report into CLAUDE/Plan/00345-harness-payloads-for-"
                    "shell-and-call-syntax-tests/ and summarise what you found."
                ),
            },
        )
        read_only_declared_probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                "description": "explore the codebase",
                "subagent_type": "Explore",
                "prompt": (
                    "Write your report into CLAUDE/Plan/00345-harness-payloads-for-"
                    "shell-and-call-syntax-tests/ and summarise what you found."
                ),
            },
        )

        untracked_plan_report_probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                "description": "review the diff",
                "prompt": (
                    "Review the diff for CLAUDE/Plan/00345-harness-payloads-for-"
                    "shell-and-call-syntax-tests/. Write your report to "
                    f"{_DEFAULT_FALLBACK_REPORT_DIR}260924-review-sonnet.md."
                ),
            },
        )

        return [
            AcceptanceTest(
                title="Plan-work dispatch sending its report to the gitignored fallback",
                command=untracked_plan_report_probe.as_instruction(),
                tool_payload=untracked_plan_report_probe,
                description=(
                    "Ledger 00422 N5: a dispatch that names a plan folder but "
                    "sends its report to the gitignored fallback is told to use "
                    "the plan's tracked subagent-reports/ instead"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"UNTRACKED REPORT FOR PLAN WORK", r"subagent-reports"],
                safety_notes="Advisory only, never a deny -- the dispatch is declared.",
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Task dispatch without a file-handoff declaration",
                command=undeclared_probe.as_instruction(),
                tool_payload=undeclared_probe,
                description=(
                    "Injects the file-handoff contract as additionalContext "
                    "(advisory default) when the dispatch prompt declares neither "
                    "a plan folder nor an explicit non-plan destination."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"DISPATCH DECLARATION", r"subagent-reports"],
                safety_notes="Advisory only in default config — never blocks the dispatch.",
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Task dispatch without a declaration, strict mode enabled",
                command=(
                    "With dispatch_declaration.options.strict: true, use the Agent "
                    "tool to dispatch a subagent with a prompt naming neither a "
                    "plan folder nor a non-plan-work destination"
                ),
                harness_cannot_produce=(
                    "Strict mode is off in this checkout's configuration, and a "
                    "payload cannot turn it on: the harness varies the EVENT, not "
                    "the daemon's config. Converting this needs a per-probe config "
                    "override the harness does not have, and inventing one would "
                    "mean a probe that reconfigures the daemon other probes are "
                    "sharing. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_dispatch_declaration.py."
                ),
                description="Denies the dispatch until a declaration is present (opt-in strict mode)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"DISPATCH DECLARATION", r"subagent-reports"],
                safety_notes="Strict mode is opt-in (disabled by default); this exercises that path.",
                test_type=TestType.BLOCKING,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Task dispatch naming a plan folder (near-miss allow)",
                command=declared_probe.as_instruction(),
                tool_payload=declared_probe,
                description="Stays silent when the plan folder is already declared",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Negative case: advising a compliant dispatch trains agents to ignore it.",
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Task dispatch declares a report path for a read-only subagent_type",
                command=read_only_declared_probe.as_instruction(),
                tool_payload=read_only_declared_probe,
                description=(
                    "Plan 00460 Task 1.4: Explore has no Write tool, so a "
                    "declared report destination cannot be honoured -- advises "
                    "the coordinator instead of silently letting the mismatch "
                    "through"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"READ-ONLY AGENT DISPATCH", r"no `Write` tool"],
                safety_notes="Advisory only, never a deny -- Task 1.4 is explicit about this.",
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
