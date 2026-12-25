"""BranchSweepHandler - the SessionStart branch summary (Plan 00558 Task 2.3).

Runs the branch inventory (``core/branch_inventory.py``) inside
``branches.sweep.budget_ms`` with its on-disk cache, and prints the short
summary from ``core/branch_sweep.py``: every branch whose commits no remote ref
holds on EVERY SessionStart source, and on a new session the dormant branches,
the merged-but-undeleted count and the open-work count against the cap. Silent
when there is nothing to say, outside a git repository, or when the inventory
cannot run. Advisory only; ``hooks-daemon branch-sweep`` is the full report.

Replaces ``branch_count_advisor``, whose config key is folded into this
handler's at config load (``constants.handlers.HANDLER_KEY_ALIASES``) so an existing
``enabled: false`` still silences it and its two options are read as the
fallback for one release (DESIGN.md section 1).
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import AdvisoryResult, Decision, branch_ladder, ownership
from claude_code_hooks_daemon.core.branch_block import (
    BranchBlockError,
    announce_ended_blocks,
    default_lookups,
)
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    CreationReport,
    creation_report,
    read_labels,
    render_creation_report,
    write_labels,
)
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchInventoryError,
    Pool,
    build_inventory,
)
from claude_code_hooks_daemon.core.branch_ladder import ladder_notice
from claude_code_hooks_daemon.core.branch_park import (
    BranchParkError,
    announce_ended_parks,
    default_ref_of,
)
from claude_code_hooks_daemon.core.branch_stop_gate import forget_told
from claude_code_hooks_daemon.core.branch_sweep import (
    deprecation_line,
    effective_behind_threshold,
    effective_wip_cap,
    remote_agent_orphans,
    report_json,
    session_summary,
    single_branch_lines,
)
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.ownership import OwnershipHint
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session
from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state

logger = logging.getLogger(__name__)

_ICON = "🌿"
#: The per-session record of the branch report a session last saw (#391).
_TOLD_STATE_KIND = "branch_sweep_told"
#: The per-session record of the pending side-file count a session last saw (#846).
_LEDGER_SIDE_STATE_KIND = "ledger_side_told"
_SOURCE_FIELD = "source"
#: SessionStart sources that drop the conversation's context: what it was told is gone.
_CONTEXT_LOST_SOURCES = frozenset({"compact", "clear"})
_NOTICE_ICON = "⚠️"
_REJECT_ICON = "🗑️"


class BranchSweepHandler(SessionStartHandlerBase):
    """Summarise branches that need attention: unpushed, merged, dormant, over the cap."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.BRANCH_SWEEP,
            priority=Priority.BRANCH_SWEEP,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.GIT,
                HandlerTag.NON_TERMINAL,
                HandlerTag.WORKFLOW,
            ],
        )
        # Injected by the registry from the top-level `branches:` block.
        self._branches: BranchesConfig = BranchesConfig()
        # Where the per-session "already told" record lives; None reads the daemon's own.
        self._untracked_override: Path | None = None
        # The retired branch_count_advisor options, read for one release only
        # when the matching `branches.*` key is unset (DESIGN.md section 1).
        self._max_open_branches: int | None = None
        self._behind_main_threshold: int | None = None
        # Asked at each SessionStart for what an agent should hear about the
        # CLAUDE.md hooks-daemon block (stale on a home branch, no home branch
        # resolved). The daemon controller sets it to the injector's
        # `current_notices`, so the answer reflects the checkout as it is NOW.
        self.claude_md_notices: Callable[[], list[str]] | None = None

    def _legacy_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if self._max_open_branches is not None:
            options["max_open_branches"] = self._max_open_branches
        if self._behind_main_threshold is not None:
            options["behind_main_threshold"] = self._behind_main_threshold
        return options

    def _get_project_root(self) -> Path:
        try:
            return ProjectContext.project_root()
        except RuntimeError:
            logger.debug("ProjectContext not initialised; using cwd for the branch sweep")
            return Path.cwd()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Every source: a branch no remote holds is reported on resume and compact too."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Run the inventory within its budget and print the summary, or nothing."""
        self._forget_on_context_loss(hook_input)
        context = [
            *self._ended_park_lines(),
            *self._branch_lines(hook_input),
            *self._worktree_lines(hook_input),
            *self._reject_digest_lines(),
            *self._ledger_side_lines(hook_input),
            *self._claude_md_notice_lines(),
        ]
        return AdvisoryResult(decision=Decision.ALLOW, context=context)

    def _ended_park_lines(self) -> list[str]:
        """``Park cleared: ...`` for each park that ended since the last session; empty if none."""
        try:
            root = self._get_project_root()
            lines = announce_ended_parks(
                root,
                max_age_days=self._branches.effective_pool_max_age(Pool.PARKED),
                remote=self._branches.remote,
            )
            # A block whose blocker resolved ends here and the park clock resumes (D10).
            lookups = default_lookups(root, default_ref_of(root, self._branches.remote))
            return [*lines, *announce_ended_blocks(root, lookups)]
        except (BranchParkError, BranchBlockError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="the park-cleared line is advisory (not a repository, or git failed); "
                "the record stays and the next SessionStart says it",
                level=logging.DEBUG,
            )
            return []

    def _worktree_lines(self, hook_input: dict[str, Any]) -> list[str]:
        """Worktrees counted by verdict with the command that clears them (Plan 00646 Task 3.1).

        A new session only (a resume repeats nothing), within the sweep budget, and silent
        when no worktree is removable, human or foreign-side.
        """
        if is_resume_session(hook_input):
            return []
        # Imported here: discovery loads this handler on the daemon's start path.
        from claude_code_hooks_daemon.core.worktree_judging import worktree_summary_lines

        return worktree_summary_lines(
            self._get_project_root(),
            self._branches,
            budget_seconds=self._branches.sweep.budget_ms / 1000,
        )

    def _reject_digest_lines(self) -> list[str]:
        """The count of no-value removals not yet digested (Plan 00620); empty when none.

        Read-only: no git call per entry and nothing written, so the watermark only
        moves on an explicit ``branch-reject digest --mark-read``. Outside a checkout
        it is silent; a damaged ledger or watermark is said out loud rather than read
        as zero.
        """
        # Imported here: ``branch_reject`` is large, and discovery imports this handler
        # on the daemon's start path.
        from claude_code_hooks_daemon.core.branch_reject import (
            RejectError,
            RejectStore,
            build_digest,
            main_checkout,
        )

        root = self._get_project_root()
        config = self._branches.reject
        command = daemon_cli_command_for_docs("branch-reject", "digest")
        try:
            store = RejectStore(main_checkout(root) / config.state_dir)
        except RejectError as exc:
            log_and_continue(
                logger,
                exc,
                reason="no main checkout (not a repository, or bare) holds no removal digest",
                level=logging.DEBUG,
            )
            return []
        try:
            digest = build_digest(root / config.ledger_path, store, now=time.time(), config=config)
        except Exception as exc:  # advisory must never break SessionStart
            log_and_continue(
                logger,
                exc,
                reason="the removal count is advisory; the loud line below names the damage",
            )
            return [
                f"{_REJECT_ICON}  BRANCH REMOVALS: the ledger or digest state is unreadable "
                f"({exc}); run `{command}` to see the failure"
            ]
        if digest.is_empty:
            return []
        return [
            f"{_REJECT_ICON}  BRANCH REMOVALS: {len(digest.removals)} removal(s), "
            f"{len(digest.refusals)} git refusal(s) and {len(digest.keeps)} keep verdict(s) "
            f"not yet digested; review them with `{command}`"
        ]

    def _ledger_side_lines(self, hook_input: dict[str, Any]) -> list[str]:
        """The removal records waiting in a tracked ledger's side-file (#846), once per change.

        Said again only when the count changes or the context was lost (compact, clear),
        under the same per-session record as the branch report (#391).
        """
        from claude_code_hooks_daemon.core.branch_reject import (
            RejectError,
            ledger_side_file,
            main_checkout,
            pending_side_records,
        )

        try:
            ledger = main_checkout(self._get_project_root()) / self._branches.reject.ledger_path
            pending = pending_side_records(ledger)
        except RejectError as exc:
            log_and_continue(
                logger,
                exc,
                reason="the pending side-file count is advisory; the removal count names damage",
                level=logging.DEBUG,
            )
            return []
        if pending == 0:
            return []
        side = ledger_side_file(ledger)
        where = f"`{side}`" if side is not None else "the side-file"
        command = daemon_cli_command_for_docs("branch-reject", "fold")
        line = (
            f"{_REJECT_ICON}  BRANCH REMOVAL LEDGER: {pending} record(s) the daemon wrote "
            f"while `{self._branches.reject.ledger_path}` is tracked wait in {where}, so a "
            "removal never dirties the tracked file; when convenient, append them with "
            f"`{command}` (`--into <worktree>` for another checkout) and commit "
            "the file (a record in both is read once)."
        )
        session_id = hook_input.get(HookInputField.SESSION_ID)
        untracked = self._untracked()
        if not isinstance(session_id, str) or not session_id or untracked is None:
            return [line]
        path = state_path(untracked, session_id, _LEDGER_SIDE_STATE_KIND, "main")
        context_lost = hook_input.get(_SOURCE_FIELD) in _CONTEXT_LOST_SOURCES
        if not context_lost and read_state(path).get("pending") == pending:
            return []
        write_state(path, {"pending": pending})
        return [line]

    def _claude_md_notice_lines(self) -> list[str]:
        """The CLAUDE.md block notices, fresh for this SessionStart; empty when none or unreadable."""
        if self.claude_md_notices is None:
            return []
        try:
            notices = self.claude_md_notices()
        except Exception as exc:  # advisory must never break SessionStart
            log_and_continue(
                logger,
                exc,
                reason="the CLAUDE.md block notice is advisory; the branch summary still "
                "runs and the next SessionStart asks again",
            )
            return []
        if not notices:
            return []
        return [f"{_NOTICE_ICON}  CLAUDE.MD BLOCK:", *(f"  - {notice}" for notice in notices)]

    def _branch_lines(self, hook_input: dict[str, Any]) -> list[str]:
        """The branch summary lines, or none."""
        root = self._get_project_root()
        if self._branches.single_branch:
            # Plan 00654: no pools to summarise; only branches that should not exist.
            return single_branch_lines(root, self._branches)
        legacy = self._legacy_options()
        try:
            inventory = build_inventory(root, self._branches)
        except BranchInventoryError as exc:
            log_and_continue(
                logger,
                exc,
                reason="no inventory (not a repository, or git failed) means no summary; "
                "`hooks-daemon branch-sweep` reports the failure itself",
                level=logging.DEBUG,
            )
            return []
        cap = effective_wip_cap(self._branches, legacy)
        session_id = hook_input.get(HookInputField.SESSION_ID)

        def owned_hint() -> str | None:
            """The owned-branch hint, the first time this session asks for it."""
            return ownership.hint_once(OwnershipHint.BRANCH_OWNED, session_id)

        # The branch creation guard orders its deny list from this snapshot:
        # it cannot afford the inventory on the PreToolUse path.
        write_labels(
            root / LABELS_RELATIVE_PATH,
            report_json(inventory, cap=cap, config=self._branches)["branches"],
        )
        report = creation_report(
            root, self._branches, None, labels=read_labels(root / LABELS_RELATIVE_PATH)
        )
        lines = session_summary(
            inventory,
            self._branches,
            cap=cap,
            new_session=not is_resume_session(hook_input),
            deprecation=deprecation_line(self._branches, legacy),
            behind_threshold=effective_behind_threshold(self._branches, legacy),
            owned_hint=owned_hint,
            open_pool_reported=any(s.rule_id == RuleID.BRANCH_WIP_CAP for s in report.blockers),
            orphans=remote_agent_orphans(root, inventory),
        )
        out = [f"{_ICON}  GIT BRANCHES:", *lines] if lines else []
        # The warning ladder (Plan 00619): every level, from the first warning up to the block.
        ladder = ladder_notice(root, self._branches, session_id=None, throttle=None)
        return [
            *out,
            *self._said_once(hook_input, [*self._pool_lines(report, owned_hint), *ladder]),
        ]

    def _said_once(self, hook_input: dict[str, Any], full: list[str]) -> list[str]:
        """``full``, or one pointer line when this session last saw exactly ``full`` (#391).

        ``full`` is the pool report and the warning ladder, the same on every source. The
        record is keyed by session id, so a brand-new session always gets it whole, and
        only a resume, whose context still holds the earlier report, gets the pointer. A
        compaction or clear drops that context, so it gets the report whole and also makes
        the next stop and the next ladder warning say theirs in full. The summary lines
        above it (already trimmed on a resume, and carrying every CONTAINED NOWHERE line)
        are never replaced.
        """
        session_id = hook_input.get(HookInputField.SESSION_ID)
        untracked = self._untracked()
        if not full or not isinstance(session_id, str) or not session_id or untracked is None:
            return full
        context_lost = hook_input.get(_SOURCE_FIELD) in _CONTEXT_LOST_SOURCES
        path = state_path(untracked, session_id, _TOLD_STATE_KIND, "main")
        digest = hashlib.sha256("\n".join(full).encode("utf-8")).hexdigest()
        if not context_lost and read_state(path).get("digest") == digest:
            preflight = daemon_cli_command_for_docs("branch-preflight")
            return [
                f"{_ICON}  Branches and pools unchanged since this session last saw them; "
                f"`{preflight}` prints the full report.",
            ]
        write_state(path, {"digest": digest})
        return full

    def _forget_on_context_loss(self, hook_input: dict[str, Any]) -> None:
        """On compact or clear, make the next stop and ladder warning say theirs in full.

        Run first in :meth:`handle`, before anything that can return early (single-branch
        mode, a failed inventory), because the Stop gate still runs in those cases.
        """
        if hook_input.get(_SOURCE_FIELD) not in _CONTEXT_LOST_SOURCES:
            return
        session_id = hook_input.get(HookInputField.SESSION_ID)
        untracked = self._untracked()
        if not isinstance(session_id, str) or not session_id or untracked is None:
            return
        forget_told(untracked, session_id)
        for pool in Pool:
            branch_ladder.SESSION_THROTTLE.clear(session_id, pool)

    def _untracked(self) -> Path | None:
        if self._untracked_override is not None:
            return self._untracked_override
        # daemon_untracked_dir fails only when no context is initialised, so asking
        # first leaves no error to catch.
        if not ProjectContext.is_initialized():
            logger.debug("No project context: the full branch report is printed every time")
            return None
        return ProjectContext.daemon_untracked_dir()

    def _pool_lines(
        self, report: CreationReport, owned_hint: Callable[[], str | None]
    ) -> list[str]:
        """Every full pool with its fix: the preflight report (``branch-preflight``)."""
        if not report.blockers:
            return []
        preflight = daemon_cli_command_for_docs("branch-preflight")
        text = owned_hint()
        hint = [] if text is None else [text]
        return [
            f"{_ICON}  BRANCH POOLS (same report as `{preflight}`):",
            *render_creation_report(report),
            *hint,
        ]

    def get_claude_md(self) -> str | None:
        """The branch summary and the cap are a standing policy."""
        return (
            "## branch_sweep — branches that need attention\n\n"
            "At SessionStart the branch inventory is summarised: a branch whose commits no "
            "fetched remote-tracking ref holds is named on EVERY session start as "
            "`CONTAINED NOWHERE`, with the local routes that secure it (merge it, or the no-value vote; nothing is "
            "published; the summary makes no network call, so a remote that holds it outside `refs/heads` is not seen; "
            "`branch-sweep` and `delete-branch` ask the remote once); on a new session it also names dormant "
            "branches, work branches more than `branches.sweep.behind_threshold` commits "
            "behind the default, the count of merged branches not yet deleted, and the "
            "open-work count "
            f"against `branches.wip.cap`. Run `{daemon_cli_command_for_docs('branch-sweep')}` for the full "
            "report (`--json` for the records, `--all` for exempt and protected branches) "
            f"and delete a done branch with the `{daemon_cli_command_for_docs('delete-branch')}` command it "
            "prints, never a raw force delete. Replaces `branch_count_advisor`: that key "
            "still disables this handler, and its `max_open_branches` / "
            "`behind_main_threshold` options are read for one release when "
            "`branches.wip.cap` / `branches.sweep.behind_threshold` are unset. The same summary "
            "carries a `CLAUDE.MD BLOCK` notice, recomputed at every SessionStart, when the "
            "`<hooksdaemon>` block is stale on a home branch (feature-branch mode: run "
            "`regenerate-docs` on a work branch and commit it there), was written and left "
            "uncommitted (commit it with your work), or no home branch resolves to a local "
            "branch (set `branches.home`); the daemon never commits CLAUDE.md itself "
            "(`branches.home_commit` is deprecated and has no effect). This handler is "
            "the only carrier of that notice, so with it disabled nothing tells an agent. "
            "It also counts the no-value branch removals, git refusals and keep verdicts "
            "(Plan 00620) the owner has not yet marked read, on every source, and points at "
            f"`{daemon_cli_command_for_docs('branch-reject', 'digest')}`; the count reads only, "
            "writes nothing, and says out loud when the ledger or its watermark is unreadable. "
            "Advisory only."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance test: the summary is silent or names branches, never blocks."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="branch sweep - summarises branches needing attention",
                command='echo "test"',
                description=(
                    "On SessionStart the handler runs the branch inventory and, when a "
                    "branch is contained nowhere, merged but not deleted, dormant, or the "
                    "open-work count reaches the cap, prints a short summary pointing at "
                    "`hooks-daemon branch-sweep`. Silent otherwise. It never blocks."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[
                    r"CONTAINED NOWHERE|merged branch|Dormant|Behind|Open work|^$"
                ],
                safety_notes="Advisory only; reads branch refs, changes nothing",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
