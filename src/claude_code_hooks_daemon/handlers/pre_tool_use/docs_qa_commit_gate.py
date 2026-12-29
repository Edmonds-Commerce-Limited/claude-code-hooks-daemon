"""DocsQaCommitGateHandler — STAGED docs QA gate on git commit (Plan 00284).

On a ``git commit`` Bash command, the STAGED tree is evaluated against the
STAGED-stage docs QA checks (currently ``pointer-resolves`` and
``quote-drift``; ``generated-doc-hand-edit`` deliberately stays EDIT+SWEEP,
see its module docstring). Most doc rot that matters at commit time is
exactly what a single-file edit hook cannot see: a link that resolves
today but points at a file this SAME commit also renames, or a quote
verified against yesterday's source but never re-checked against what is
about to become history.

Rollout is warn-first, mirroring ``plan_qa_commit_gate``:
``commit_gate_mode: warn`` renders findings as advisory context; ``block``
denies with a diffable list. Never fires for a commit inside a repo other
than the project's own (nested repos, foreign worktrees).
"""

from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.docs_qa.context import staged_context
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.report import format_advisory, format_block_reason
from claude_code_hooks_daemon.docs_qa.runner import run_stage
from claude_code_hooks_daemon.docs_qa.types import CheckStage, Finding, Severity
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.commit_location import commit_runs_in_foreign_repo
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    extract_commit_message as _extract_commit_message,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import read_commit_form, runs_git_commit
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    tokenise_command as _tokenise,
)
from claude_code_hooks_daemon.utils.git_facts import commit_scopes
from claude_code_hooks_daemon.utils.staging_simulation import (
    INCOMPLETE_SIMULATION_REPHRASE,
    SimulationIncompleteError,
    simulated_staging,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow
from claude_code_hooks_daemon.utils.values_written_out import with_paths_written_out

_MODE_BLOCK: Final[str] = "block"

# Single source of truth for the one rule this handler's DENY path enforces
# (Plan 00116, gate-level granularity: one Rule per GATE, not one per docs QA
# check). The per-check findings from format_block_reason() are dynamic
# content and stay FULLY present in both verbose and terse forms; only the
# surrounding teaching prose about the gate itself goes terse-after-first-fire.
_RULE_WHY = (
    "Most doc rot that matters at commit time is cross-file drift a single-file "
    "edit hook cannot see"
)
_RULE_FIX = "Fix the content per each finding's remediation below and amend the commit"
_RULE_VERBOSE = (
    "Every `git commit` is checked against the STAGED tree's docs QA "
    "invariants (currently `pointer-resolves` and `quote-drift`). Each "
    "finding below names its own remediation -- fix the content accordingly "
    "and amend the commit. Commits inside nested/vendor repos or foreign "
    "worktrees are exempt."
)

_FIELD_COMMAND: Final[str] = "command"


class DocsQaCommitGateHandler(PreToolUseHandlerBase):
    """Warn-first STAGED docs QA gate on git commit."""

    defect_class: ClassVar[DefectClass | None] = DefectClass.DOC_DRIFT

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DOCS_QA_COMMIT_GATE,
            priority=Priority.DOCS_QA_COMMIT_GATE,
            terminal=False,
            # Plan 00466 n24 security review, M3: a docs-QA gate, not a
            # dangerous-action guard -- an explicit, deliberate opt-out from
            # structural fail-closed, not an oversight.
            tags=[
                HandlerTag.DOCUMENTATION,
                HandlerTag.VALIDATION,
                HandlerTag.GIT,
                HandlerTag.ADVISORY,
            ],
        )
        # Injected by the registry for DOCUMENTATION-tagged handlers.
        self._documentation: DocumentationPolicy | None = None
        self._rule = Rule(
            rule_id=RuleID.DOCS_QA_COMMIT,
            blocked="a git commit violates a block-level docs QA staged-tree check",
            why=_RULE_WHY,
            fix=_RULE_FIX,
            verbose=_RULE_VERBOSE,
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        policy = self._documentation
        if policy is None or not policy.enabled:
            return False
        command = hook_input.get(HookInputField.TOOL_INPUT, {}).get(_FIELD_COMMAND, "")
        return runs_git_commit(command)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        project_root = ProjectContext.project_root()
        policy = self._documentation
        assert policy is not None  # matches() only returns True when this is set

        command = hook_input.get(HookInputField.TOOL_INPUT, {}).get(_FIELD_COMMAND, "")
        tokens = _tokenise(command)
        reading = with_paths_written_out(read_commit_form(command), command)
        form = reading.form
        cwd = hook_input.get(HookInputField.CWD)
        if commit_runs_in_foreign_repo(
            reading, cwd if isinstance(cwd, str) else None, project_root
        ):
            return GatingResult(decision=Decision.ALLOW, context=[])
        try:
            with simulated_staging(reading, cwd, project_root) as env:
                context = staged_context(
                    project_root=project_root,
                    policy=policy,
                    commit_message=_extract_commit_message(tokens),
                    pathspecs=form.pathspecs,
                    include=form.include,
                    scopes=commit_scopes(reading, cwd, project_root),
                    union=len(reading.runs) > 1,
                    index_env=env,
                )
                findings = run_stage(CheckStage.STAGED, context)
        except SimulationIncompleteError as incomplete:
            # Unknown, not a finding: warn in every mode (Plan 00478).
            return unknown_verdict_allow(
                HandlerID.DOCS_QA_COMMIT_GATE.config_key,
                str(incomplete),
                INCOMPLETE_SIMULATION_REPHRASE,
            )
        if not findings:
            return GatingResult(decision=Decision.ALLOW, context=[])

        blockers = [
            finding
            for finding in findings
            if finding.severity == Severity.BLOCK
            and policy.qa.check_modes.get(finding.check_id, policy.qa.commit_gate_mode)
            == _MODE_BLOCK
        ]
        if blockers:
            return GatingResult(
                decision=Decision.DENY,
                reason=self._blocking_message(blockers, hook_input),
            )
        return GatingResult(decision=Decision.ALLOW, context=[format_advisory(findings)])

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's block-mode denial."""
        return [self._rule]

    def _blocking_message(self, blockers: list[Finding], hook_input: dict[str, Any]) -> str:
        """Build the block-mode deny message: verbose-first/terse-after teaching
        prose (Plan 00116, Decision G), with the per-check findings from
        ``format_block_reason`` ALWAYS fully present -- they are dynamic
        content, not the static teaching text the disclosure ladder governs.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.DOCS_QA_COMMIT):
            prose = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.DOCS_QA_COMMIT)
            prose = self._formatter.verbose(self._rule)

        return f"{prose}\n\n{format_block_reason(blockers)}"

    def get_claude_md(self) -> str | None:
        return (
            "## docs_qa_commit_gate — STAGED docs checks at git commit\n"
            "\n"
            "Every `git commit` is checked against the STAGED tree's docs QA\n"
            "invariants: `pointer-resolves` (a new dead link in a staged\n"
            "documentation file) and `quote-drift` (a staged `ssot-quote` block\n"
            "that no longer verifies against its source). In\n"
            "`commit_gate_mode: warn` (the rollout default) violations appear\n"
            "as advisory context — read them and amend the commit content\n"
            "BEFORE committing; in `block` mode they deny the commit with the\n"
            "exact remediation.\n"
            "\n"
            "`unlisted-fake-value` (STAGED half) denies a commit that adds an\n"
            "entry to `.claude/fake-values.yaml` which is not visibly fake (the\n"
            "word `fake`, or one character repeated eight times) when\n"
            "`documentation.qa.check_modes` sets it to `block`.\n"
            "\n"
            "**Advisory only, never block, cross-file by nature**:\n"
            "`rules-file-orphan-shrink` — a staged `.claude/rules/*.md` shrink\n"
            "with no staged growth anywhere in the canonical agent tree (R7a's\n"
            "promote-then-thin transition rule, mechanically approximated: a\n"
            "false positive is expected when the promotion happened in an\n"
            "earlier commit or the content was genuinely obsolete).\n"
            "`plan-promotion-disposition` — a staged terminal-status flip of a\n"
            "`PLAN.md` whose folder has supporting docs, where the staged\n"
            "closing journal entry mentions none of PROMOTE/HISTORICAL/DELETE\n"
            "(R8; a plain keyword scan — false negatives are expected).\n"
            "\n"
            "`generated-doc-hand-edit` deliberately has no STAGED half — EDIT\n"
            "catches a hand-edit the moment it happens and SWEEP catches\n"
            "anything already on disk at the next session start, so a\n"
            "commit-time check would only ever restate one of those two.\n"
            "\n"
            "Check the staged tree any time without committing:\n"
            f"`{daemon_cli_command_for_docs('docs-qa', '--check-staged')}`.\n"
            "Commits inside nested/vendor repos or foreign worktrees are exempt."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="docs-qa commit gate - warns on a new dead link in a staged doc",
                command=(
                    "Stage a new/edited .md file under CLAUDE/ containing a plain "
                    "markdown link to a file that does not exist, then run "
                    "`git commit` on it"
                ),
                harness_cannot_produce=(
                    "The gate reads the REAL staged tree, so the precondition is a "
                    "staged documentation change rather than anything the event "
                    "carries, and the harness's fixture allowlist has no `git "
                    "add`. Staging a deliberately dead link into the live docs "
                    "tree would also leave the docs QA sweep reporting a finding "
                    "that is not real. Convertible only by giving the harness a "
                    "disposable git repository to stage into. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_docs_qa_commit_gate.py."
                ),
                description=(
                    "In warn mode the commit proceeds but the PostToolUse context "
                    "contains a pointer-resolves finding naming the dead link."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"pointer-resolves|Docs QA"],
                safety_notes="Warn mode — commit is not blocked; revert the test commit after",
                test_type=TestType.CONTEXT,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
