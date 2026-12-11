"""DocsQaSweepHandler — whole-corpus docs QA sweep at session start (Plan 00284).

Rebuilds/refreshes the doc corpus index and runs the SWEEP-stage docs QA
check catalogue against it, injecting ONE compact advisory. Silent when
the corpus is clean; new sessions only (a resumed session already saw the
report).

This is the explicit-build half of the cold-index rule (DESIGN §2.1): the
corpus is built/refreshed HERE, at SessionStart — never lazily inside a
PreToolUse budget (``docs_qa_edit`` never touches the corpus at all). The
persisted index lets any later cheap consumer read a warm cache instead of
rescanning the filesystem.

Policy comes from ``documentation`` via the registry's DOCUMENTATION-tag
injection (``_documentation``) — zero per-handler options.
"""

from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler import WorkspaceScope
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.docs_qa.context import sweep_context
from claude_code_hooks_daemon.docs_qa.corpus import build_and_save_corpus
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.report import format_advisory
from claude_code_hooks_daemon.docs_qa.runner import run_stage
from claude_code_hooks_daemon.docs_qa.types import CheckStage
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
)
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session
from claude_code_hooks_daemon.utils.sweep_cache import (
    DEFAULT_WAIT_SECONDS,
    run_cached_sweep,
    tree_fingerprint,
)
from claude_code_hooks_daemon.version import __version__

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout

_SWEEP_MODE_ADVISE: Final[str] = "advise"
_SWEEP_NAME: Final[str] = "docs-qa-sweep"
_SWEEP_LABEL: Final[str] = "Docs QA sweep"
_INDEX_DIR_NAME: Final[str] = "docs-qa"
_INDEX_FILE_NAME: Final[str] = "index.json"


def _cli_hint() -> str:
    """Re-check directive naming the deployed wrapper (mirrors plan_qa_sweep)."""
    return "Full report / re-check after fixing: " + daemon_cli_command("docs-qa", "--sweep")


class DocsQaSweepHandler(SessionStartHandlerBase):
    """Advisory SessionStart sweep over the documentation corpus (silent when clean)."""

    # REPO-scoped: the documentation corpus is repository-singular, swept as
    # a whole (see CLAUDE/Code/WorkspaceResolution.md).
    workspace_scope: ClassVar[WorkspaceScope] = WorkspaceScope.REPO

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DOCS_QA_SWEEP,
            priority=Priority.DOCS_QA_SWEEP,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.DOCUMENTATION,
                HandlerTag.NON_TERMINAL,
                HandlerTag.SLOW_SWEEP,
            ],
        )
        # Injected by the registry for DOCUMENTATION-tagged handlers.
        self._documentation: DocumentationPolicy | None = None
        # Injected onto every handler instance (Plan 00288); consulted here
        # so the source-tree-markdown check has scope to work with.
        self._project_layout: ProjectLayout | None = None
        # How long a cache miss may hold up the SessionStart chain (Plan 00495).
        self._sweep_wait_seconds: float = DEFAULT_WAIT_SECONDS

    def matches(self, hook_input: dict[str, Any]) -> bool:
        if is_resume_session(hook_input):
            return False
        policy = self._documentation
        if policy is None or not policy.enabled:
            return False
        return bool(policy.qa.sweep_mode == _SWEEP_MODE_ADVISE)

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        policy = self._documentation
        if policy is None:  # pragma: no cover - matches() gates this
            return AdvisoryResult(decision=Decision.ALLOW, context=[])

        project_root = ProjectContext.project_root()
        untracked_dir = ProjectContext.daemon_untracked_dir()
        # Everything that can change a finding: the tree (including the non-markdown
        # files links point at), the policy and layout, the daemon's own version
        # (generated-doc staleness) and the date.
        fingerprint = tree_fingerprint(
            project_root,
            [__version__, date.today().isoformat(), repr(policy), repr(self._project_layout)],
        )
        outcome = run_cached_sweep(
            _SWEEP_NAME,
            untracked_dir,
            fingerprint,
            lambda: self._sweep(project_root, policy, untracked_dir / _INDEX_DIR_NAME),
            self._sweep_wait_seconds,
        )
        return AdvisoryResult(
            decision=Decision.ALLOW, context=outcome.advisory(_SWEEP_LABEL, _cli_hint())
        )

    def _sweep(self, project_root: Path, policy: DocumentationPolicy, index_dir: Path) -> list[str]:
        """Run the SWEEP-stage catalogue; the advisory lines, empty when clean."""
        corpus = build_and_save_corpus(project_root, policy, index_dir / _INDEX_FILE_NAME)
        context = sweep_context(
            project_root=project_root, policy=policy, corpus=corpus, layout=self._project_layout
        )
        findings = run_stage(CheckStage.SWEEP, context)
        if not findings:
            return []
        return [format_advisory(findings), "", _cli_hint()]

    def get_claude_md(self) -> str | None:
        return (
            "## docs_qa_sweep — documentation drift report at session start\n"
            "\n"
            "At the start of each new session the doc corpus index is rebuilt\n"
            "(link graph over the two audience trees, `.claude/rules`,\n"
            "`.claude/skills`, `.claude/agents`, and root-level `.md` files) and\n"
            "checked with the docs QA SWEEP-stage catalogue: `pointer-resolves`\n"
            "(dead links), `generated-doc-hand-edit` (a generated doc that looks\n"
            "hand-edited or stale against the daemon's own version),\n"
            "`rules-file-shape` (a `.claude/rules/*.md` file violating the\n"
            "pointer-only contract), `quote-drift` (an `ssot-quote` block\n"
            "whose body no longer matches its source section, or whose source\n"
            "file/anchor has disappeared — re-verified fresh from disk every\n"
            "sweep, so this is the backstop for `quote-source-stale`, which only\n"
            "advises at edit time), `at-import-census` (an `@path.md` import\n"
            "outside the resident allowlist, found anywhere in the corpus),\n"
            "`module-doc-budget` (every sub-folder `CLAUDE.md` re-measured\n"
            "against its line budget — SWEEP has no before/after to judge\n"
            "worse-only against, so a block-eligible-at-EDIT finding is always\n"
            "reported here as advisory), `duplicate-block` (a structured\n"
            "block — fenced code, table, or list run of 3+ items — whose\n"
            "normalised content matches one in a DIFFERENT document; always\n"
            "advisory, with no block path at all — see its own module\n"
            "docstring for why promotion needs a fresh hand-triaged whole-repo\n"
            "run first), and `source-tree-markdown` (Plan 00288: a `.md` file\n"
            "under a declared source/test directory — via the `ProjectLayout`\n"
            "facade — that is not a `CLAUDE.md`/`README.md`/generated/fixture\n"
            "file; SWEEP-only by design, so it never double-reports with\n"
            "`markdown_organization`'s write-time location gate). `test_dirs`\n"
            "always has a built-in cross-language fallback, so TEST-dir\n"
            "findings can fire even with no `layout:` block declared;\n"
            "`source_dirs` has no built-in, so SOURCE-dir findings stay\n"
            "dormant until a project declares `layout.source_dirs`. Lastly\n"
            "`scratch-reference` (a tracked file naming a concrete\n"
            "`untracked/scratch/` entry: scratch is deleted, so move the file into a\n"
            "plan folder or drop the reference), and `unenforced-approval-gate` (a daemon-owned `<agent tree>/core/*.core.md`\n"
            "line that tells the agent to obtain a human's approval without\n"
            "naming, in the same paragraph, the daemon config key that enforces\n"
            "the gate — deployed guidance must match the daemon's intended\n"
            "workflow, so the fix is a real gate behind a named key, or no\n"
            "instruction). Findings\n"
            "are injected once as advisory context — the sweep never blocks.\n"
            "\n"
            "**The injected report is capped**: only the first\n"
            "`MAX_ADVISORY_FINDINGS_SHOWN` (8) findings are shown, with a\n"
            "trailing `...and N more` line naming the CLI for the rest — a\n"
            "corpus with several oversized module docs (this repo's own\n"
            "`strategies/`/`tdd` sub-`CLAUDE.md` files are hundreds of lines\n"
            "over budget) would otherwise dump dozens of bullets into every\n"
            "session's context. The CLI report below is never capped.\n"
            "\n"
            "**When a drift report appears**: fix the listed findings (each names\n"
            "its exact remediation) as part of your documentation housekeeping,\n"
            "then re-check with:\n"
            "\n"
            "```\n"
            f"{daemon_cli_command_for_docs('docs-qa', '--sweep')}\n"
            "```\n"
            "\n"
            "The CLI exits 1 only while a block-level finding remains (CI-able). Single-file lint:\n"
            "`docs-qa --lint <file>`. Policy lives under `documentation.qa` in\n"
            "`.claude/hooks-daemon.yaml` (modes, per-check overrides, grandfather\n"
            "allowlist, generated-docs manifest).\n"
            "\n"
            "All three docs QA surfaces and the CLI honour the project-wide\n"
            "`daemon.exclude_paths`: a markdown file matching one of its globs is\n"
            "outside the corpus entirely — never swept, gated or linted — on top\n"
            "of docs QA's own narrower `documentation.qa.scope_exclude_globs`. A\n"
            "fixture tree that MUST keep producing findings is therefore kept OUT\n"
            "of that list on purpose, not exempted by omission."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="docs-qa sweep - session start drift report",
                command='echo "session start"',
                description=(
                    "On a NEW session in a project with documentation QA enabled "
                    "and doc drift present, the SessionStart context contains a "
                    "'Docs QA drift report' block naming check ids and "
                    "remediations. On a clean corpus the handler stays silent."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"Docs QA drift report|docs-qa --sweep"],
                safety_notes="Advisory handler - never blocks",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session only)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
