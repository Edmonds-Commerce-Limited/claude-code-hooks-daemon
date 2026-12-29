"""PlanWorkflowAssetCheckerHandler - advise when plan-workflow assets are missing.

Plan 00185 Task 3.2. When the plan workflow is enabled in config but the
daemon-owned ``mkplan.bash`` is absent from the plan directory, the plan tooling
is silently broken: ``CLAUDE.md`` and ``plan_number_helper`` point at a
``mkplan.bash`` that does not exist, and journalling is advertised but inert.
This SessionStart advisory surfaces that drift and points at the on-demand fix
(``deploy-plan-workflow``). It never blocks.

Runs on new sessions only. ``mkplan.bash`` (daemon-owned, always deployed when
the workflow is on) is the definitive signal — the journal assets are
client-owned and may be intentionally removed, so their absence alone is not a
trigger; they are only named as also-missing once ``mkplan.bash`` is gone.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.install.plan_workflow import (
    AGENTS_DIR_PARTS,
    DEDUPE_AGENT_NAME,
    JOURNAL_TEMPLATE_NAME,
    MKPLAN_SCRIPT_NAME,
    PLAN_JOURNALLING_DOC_NAME,
)
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    is_mounted_worktree,
    load_plan_workflow_config,
    main_checkout_of,
    meta_spec_for_checkout,
)
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session

logger = logging.getLogger(__name__)

#: Named once, rendered twice (Plan 00244). The runtime advisory and the
#: resident CLAUDE.md guidance quote the same command but need different path
#: forms, so the SUBCOMMAND is the single source of truth and the builder choice
#: belongs to the destination.
_DEPLOY_SUBCOMMAND: Final[str] = "deploy-plan-workflow"


def _deploy_cli_hint() -> str:
    """Deploy directive for the RUNTIME advisory — absolute (Plan 00192).

    Computed on demand: the wrapper path depends on the install mode, which
    ``ProjectContext`` only knows after daemon startup.
    """
    return daemon_cli_command(_DEPLOY_SUBCOMMAND)


def _unmounted_context(project_root: Path) -> list[str]:
    """Advise ``plans mount`` when storage is hybrid but this clone has no plans worktree.

    Plans other seats made on the ``plans`` branch are invisible here until then
    (Plan 00649). Advisory only, and it mounts nothing: a mount runs git worktree
    and fetch commands, which a session start should not do unasked. An unreadable
    config says nothing here; the config validators report it.
    """
    try:
        spec = meta_spec_for_checkout(project_root)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="plan_workflow_asset_checker: the plan_workflow config is unreadable, so "
            "no mount advice is given (the config validators report it)",
            level=logging.DEBUG,
        )
        return []
    if spec is None or is_mounted_worktree(spec.worktree):
        return []
    return [
        f"Plans branch not mounted: plan_workflow.storage is hybrid but {spec.worktree} "
        f"is not a mounted worktree, so plans made on the '{spec.branch}' branch are not visible "
        "in this checkout.",
        "",
        f"  {daemon_cli_command('plans', 'mount')}",
    ]


def _mismatch_context(project_root: Path) -> list[str]:
    """Say so when this worktree's config asks for the plans branch but the main checkout's does not.

    Storage follows the main checkout's config, so a worktree on a branch that already
    carries ``storage: hybrid`` still creates plans in the tree while the main checkout
    is parked on an older branch or has not pulled. Advisory only; two small file reads.
    """
    try:
        main = main_checkout_of(project_root)
        if main == project_root:
            return []
        here = load_plan_workflow_config(project_root)
        there = load_plan_workflow_config(main)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="plan_workflow_asset_checker: a plan_workflow config is unreadable, so "
            "no storage-mismatch advice is given (the config validators report it)",
            level=logging.DEBUG,
        )
        return []
    if here.storage == "tree" or there.storage != "tree":
        return []
    return [
        f"Plan storage mismatch: this worktree's config says storage '{here.storage}' but the "
        f"main checkout ({main}) says 'tree', and storage follows the main checkout, so plans "
        "made here still land in the tree.",
        "",
        f"  git -C {main} pull   (or check out the branch that carries the change there)",
        "",
    ]


class PlanWorkflowAssetCheckerHandler(SessionStartHandlerBase):
    """Advise when plan_workflow is enabled but its assets are not provisioned."""

    stands_down_without = ("plan_workflow",)

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.PLAN_WORKFLOW_ASSET_CHECKER,
            priority=Priority.PLAN_WORKFLOW_ASSET_CHECKER,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.PLANNING,
                HandlerTag.NON_TERMINAL,
            ],
        )
        # Injected by the registry for PLANNING-tagged handlers: the plan
        # directory (relative) when the workflow is enabled, else None.
        self._track_plans_in_project: str | None = None

    def matches(self, hook_input: dict[str, Any]) -> bool:
        if is_resume_session(hook_input):
            return False
        # None => plan workflow disabled in config => nothing to check.
        return self._track_plans_in_project is not None

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        plan_dir_rel = self._track_plans_in_project
        if plan_dir_rel is None:  # pragma: no cover - matches() gates this
            return AdvisoryResult(decision=Decision.ALLOW, context=[])

        try:
            project_root = ProjectContext.project_root()
        except RuntimeError:
            logger.debug("ProjectContext not initialised; skipping plan asset check")
            return AdvisoryResult(decision=Decision.ALLOW, context=[])

        plan_dir = project_root / plan_dir_rel
        mkplan = plan_dir / MKPLAN_SCRIPT_NAME
        if mkplan.exists():
            # Daemon-owned scaffolder present => provisioning is intact.
            return AdvisoryResult(
                decision=Decision.ALLOW,
                context=[*_mismatch_context(project_root), *_unmounted_context(project_root)],
            )

        # mkplan.bash is missing — the plan tooling is broken. Name every core
        # asset that is also absent so a single deploy fixes them all.
        missing = [f"{plan_dir_rel}/{MKPLAN_SCRIPT_NAME} (plan scaffolder — daemon-owned)"]
        if not (plan_dir / JOURNAL_TEMPLATE_NAME).exists():
            missing.append(
                f"{plan_dir_rel}/{JOURNAL_TEMPLATE_NAME} "
                "(journal marker — gates per-plan JOURNAL/ scaffolding)"
            )
        journalling_doc = plan_dir.parent / PLAN_JOURNALLING_DOC_NAME
        if not journalling_doc.exists():
            missing.append(
                f"{plan_dir.parent.name}/{PLAN_JOURNALLING_DOC_NAME} (journalling reference doc)"
            )
        # Plan 00216: both mkplan.bash and plan_number_helper guidance tell
        # agents to dispatch this scout before filing, so an absent definition
        # points them at an agent that does not exist.
        dedupe_agent = project_root.joinpath(*AGENTS_DIR_PARTS) / f"{DEDUPE_AGENT_NAME}.md"
        if not dedupe_agent.exists():
            missing.append(
                f"{'/'.join(AGENTS_DIR_PARTS)}/{DEDUPE_AGENT_NAME}.md "
                "(plan duplicate-check agent — daemon-owned)"
            )

        context = [
            "⚠️  PLAN WORKFLOW ASSETS MISSING: plan_workflow is enabled but its "
            "assets are not provisioned.",
            "",
            "CLAUDE.md and plan_number_helper point at a mkplan.bash that does "
            "not exist, so plan creation and journalling are silently broken.",
            "",
            "Missing:",
        ]
        context.extend(f"  ❌ {entry}" for entry in missing)
        context += [
            "",
            "Fix — (re)deploy the assets (idempotent; client-owned files are "
            "filled in only when absent, daemon-owned tooling is rewritten):",
            "",
            f"  {_deploy_cli_hint()}",
        ]
        return AdvisoryResult(decision=Decision.ALLOW, context=context)

    def get_claude_md(self) -> str | None:
        return (
            "## plan_workflow_asset_checker — plan tooling provisioning alert\n"
            "\n"
            "At session start, when the plan workflow is enabled but the "
            "daemon-owned `mkplan.bash` is missing from the plan directory, this "
            "advisory fires (it never blocks). A missing `mkplan.bash` means "
            "`CLAUDE.md` and `plan_number_helper` reference a scaffolder that "
            "does not exist and journalling is inert.\n"
            "\n"
            "**Fix**: (re)deploy the assets on demand —\n"
            "\n"
            "```\n"
            f"{daemon_cli_command_for_docs(_DEPLOY_SUBCOMMAND)}\n"
            "```\n"
            "\n"
            "The deploy is idempotent and never overwrites client-owned files "
            "(`_TEMPLATE_.md`, the journal assets, `README.md`/`CLAUDE.md`) — "
            "those are filled in only when absent. Daemon-owned tooling is the "
            "opposite and deliberately so: `mkplan.bash` and `_planlib.inc.bash` "
            "are rewritten on every run, so the command repairs a DRIFTED copy "
            "as well as a missing one. Silent when `mkplan.bash` is present or "
            "the workflow is disabled."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="plan workflow asset checker - reports missing assets on new session",
                command='echo "test"',
                description=(
                    "Verifies the handler advises running deploy-plan-workflow when "
                    "the plan workflow is enabled but mkplan.bash is missing."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"PLAN WORKFLOW ASSETS|deploy-plan-workflow"],
                safety_notes="Advisory handler - warns but does not block",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session only)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
