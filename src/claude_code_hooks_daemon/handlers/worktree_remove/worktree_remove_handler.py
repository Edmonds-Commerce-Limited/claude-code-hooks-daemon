"""WorktreeRemove handler: lossless removal, then the proven-merged branch (Plans 00188, 00558).

WorktreeRemove is a side-effect-only event (it cannot block and ``{}`` is a safe
response), so this handler never raises to the event chain and always returns
an empty allow. What it did, and what it left, goes to the daemon log.

1. Map the payload path to its branch through ``git worktree list --porcelain``.
   A path git does not list as a linked worktree is never removed.
2. Remove the worktree only when :func:`worktree_blockers` finds nothing a
   removal would lose: ``git worktree remove`` deletes ignored files, the
   scratch notes among them (issue #155). The removal is never forced: git itself
   refuses a worktree with a modified or untracked file. A detached worktree
   whose HEAD no other ref holds is left too: git removes a clean one without
   complaint and would orphan those commits. A blocked worktree is left and its
   blocking paths logged.
3. A branch WorktreeCreate made (creator route ``worktree_create``; with no
   creator record at all, the ``<slug>-<8 hex>`` name) is deleted through
   :func:`delete_if_merged` when the default or an integration line holds every
   commit. Anything else is left for ``branch-sweep --clean``.
4. Always prune through :func:`prune_sparing_other_side`: it drops only
   registrations whose directory is gone from THIS side and spares any the
   other side of a shared checkout may own (Plan 00646 Task 1.2), inside the
   one metadata slot a bare prune had. A worktree carrying either side's
   spare lock is unlocked before step 2 removes it.

Every git call is timed against the event's handler budget; when it runs out,
the remaining steps are skipped and logged rather than overrunning the chain.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.events import EventType
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import AdvisoryResult
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    delete_if_merged,
    removal_blockers,
    render,
    split_check_failures,
)
from claude_code_hooks_daemon.core.branch_records import worktree_branch_deletable
from claude_code_hooks_daemon.core.branch_rescue import landing_targets
from claude_code_hooks_daemon.core.handler_bases import WorktreeRemoveHandlerBase
from claude_code_hooks_daemon.core.worktree_reaping import LiveReads
from claude_code_hooks_daemon.core.worktree_side import (
    is_spare_lock,
    prune_sparing_other_side,
    release_spare_lock,
    unique_commit_reason,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    branch_ref,
    git_deadline,
    is_meta_worktree,
    load_meta_worktree_spec,
    parse_worktree_porcelain,
    run_git,
    worktree_remove_argv,
)
from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout, scaled_timeout
from claude_code_hooks_daemon.utils.path_predicates import path_exists

logger = logging.getLogger(__name__)

_WORKTREE_REMOVE_PRIORITY = 50

# Payload keys that may carry the worktree path (defensive: exact key unknown).
_PATH_KEYS = ("worktree_path", "path")

#: Time the branch step needs left over before it starts (creator record read,
#: probes plus delete).
_BRANCH_STEP_RESERVE = 3 * Timeout.GIT_BRANCH_METADATA_MAX


class _BudgetSpent(Exception):
    """The handler budget ran out before the next step."""


class _Clock:
    """The time left of this event's handler budget."""

    def __init__(self) -> None:
        budget = Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_REMOVE]
        self._deadline = time.monotonic() + budget

    def left(self) -> float:
        return self._deadline - time.monotonic()

    def timeout(self, nominal: float, step: str) -> float:
        """``nominal`` capped by the time left; raises when none is left."""
        left = self.left()
        if left <= 0:
            raise _BudgetSpent(step)
        return min(nominal, left)


def _linked_record(records: Sequence[WorktreeRecord], path: Path) -> WorktreeRecord | None:
    """The LINKED worktree record at ``path`` (never the main checkout), or None."""
    wanted = path.resolve()
    for record in records[1:]:
        if record.path.resolve() == wanted:
            return record
    return None


def _contained_elsewhere(record: WorktreeRecord, clock: _Clock) -> bool:
    """Whether the worktree's HEAD is reachable from a ref other than its own branch.

    A git failure reads as not contained, so a detached worktree is then left.
    """
    listing = run_git(
        record.path,
        "for-each-ref",
        "--contains",
        "HEAD",
        "--format=%(refname)",
        timeout=clock.timeout(branch_metadata_timeout(), "the containment check"),
    )
    if listing.returncode != 0:
        return False
    own = branch_ref(record.branch) if record.branch is not None else None
    return any(ref and ref != own for ref in listing.stdout.splitlines())


class WorktreeRemoveHandler(WorktreeRemoveHandlerBase):
    """Remove a worktree without loss, then delete its branch when proven merged."""

    def __init__(self) -> None:
        super().__init__(
            HandlerID.WORKTREE_REMOVE,
            priority=_WORKTREE_REMOVE_PRIORITY,
            terminal=True,
        )
        # Injected by the registry from the top-level `branches:` block.
        self._branches: BranchesConfig = BranchesConfig()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Handle every WorktreeRemove event (no matcher filtering)."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Best-effort cleanup; always a clean allow (WorktreeRemove is safe)."""
        cwd = hook_input.get(HookInputField.CWD)
        if not cwd:
            return AdvisoryResult()
        clock = _Clock()
        path = self._extract_path(hook_input)
        # The payload path arrives with no containment check, so it is as
        # unstattable as any caller-supplied path: an unreadable one skips the
        # removal and leaves the prune below to clean up.
        if path is not None and path_exists(path, unreadable_means=False):
            try:
                self._remove(Path(cwd), path, clock)
            except _BudgetSpent as spent:
                log_and_continue(
                    logger,
                    spent,
                    reason=f"WorktreeRemove cannot block and must answer within its budget; "
                    f"{path} and its branch are left for branch-sweep --clean",
                )
        # Prune last so registrations for just-removed / externally-deleted
        # worktrees are dropped regardless of how the directory went away,
        # sparing every record the other side of a shared checkout may own.
        if clock.left() > 0:
            # The whole sparing prune fits the one metadata slot the bare prune had, at
            # that slot's ceiling, so the event budget is unchanged. It makes ten or more
            # git calls (two listings, a dry-run pair, a reachability check, the prune),
            # each needing a share of the deadline, so the load-scaled base (5 s on an
            # idle host) leaves too little: it would find no time and prune nothing.
            slot = min(float(Timeout.GIT_BRANCH_METADATA_MAX), clock.left())
            outcome = prune_sparing_other_side(
                Path(cwd), timeout=slot, deadline=time.monotonic() + slot
            )
            for problem in outcome.problems:
                logger.warning("worktree_remove: %s", problem)
        else:
            logger.warning("worktree_remove: the handler budget ran out before git worktree prune")
        return AdvisoryResult()

    def _remove(self, cwd: Path, path: Path, clock: _Clock) -> None:
        """Steps 1-3 of the module docstring for the worktree at ``path``."""
        listing = run_git(
            cwd,
            "worktree",
            "list",
            "--porcelain",
            timeout=clock.timeout(branch_metadata_timeout(), "the worktree listing"),
        )
        if listing.returncode != 0:
            logger.warning("worktree_remove: git worktree list failed: %s", listing.stderr.strip())
            return
        records = parse_worktree_porcelain(listing.stdout)
        record = _linked_record(records, path)
        if record is None:
            logger.warning("worktree_remove: %s is not a linked worktree; it is left alone", path)
            return
        if is_meta_worktree(record.path, record.branch, load_meta_worktree_spec(records[0].path)):
            logger.warning("worktree_remove: %s is the plans meta worktree; it is left alone", path)
            return
        contained = _contained_elsewhere(record, clock)
        if record.branch is None and not contained:
            # Plain `git worktree remove` succeeds on a clean detached worktree and
            # would orphan the commits only its HEAD holds.
            logger.warning(
                "worktree_remove: %s is left in place; its detached HEAD holds commits "
                "no other ref contains (orphan work)",
                record.path,
            )
            return
        # The loss check is the last read before the removal (N734), and the spare lock
        # is released only after it, so a kept worktree still carries its lock.
        slot = clock.timeout(branch_metadata_timeout(), "the loss check")
        # The status retry (60 s) must not outrun this slot of the event's handler budget.
        with git_deadline(time.monotonic() + slot):
            blockers = removal_blockers(record.path)
        if blockers:
            lost, unchecked = split_check_failures(blockers)
            if lost:
                logger.warning(
                    "worktree_remove: %s is left in place; removing it would lose: %s",
                    record.path,
                    ", ".join(lost),
                )
            for failure in unchecked:
                logger.warning(
                    "worktree_remove: %s is left in place; it could not be checked: %s",
                    record.path,
                    failure,
                )
            return
        # The removal deletes the worktree's own HEAD, reflog and per-worktree refs,
        # so a commit only they hold (or a record git cannot read) keeps it, lock and all.
        # Its several git calls each carry a full timeout, so one deadline bounds the
        # whole check to this slot; a spent deadline reads as unreadable and keeps it.
        unique_slot = clock.timeout(branch_metadata_timeout(), "the unique-commit check")
        with git_deadline(time.monotonic() + unique_slot):
            unique = unique_commit_reason(
                record.path,
                record.path,
                timeout=unique_slot,
                live_heads_fn=LiveReads(record.path, timeout=unique_slot),
                landed_on=landing_targets(record.path, self._branches) or (),
            )
        if unique is not None:
            logger.warning(
                "worktree_remove: %s is left in place; %s. To recover, keep the work with "
                "`git branch <name> <commit>` from inside it, then remove it once it is held",
                record.path,
                unique,
            )
            return
        if is_spare_lock(record.lock_reason):
            # Another side's prune (running or interrupted) never blocks a
            # removal this side owns. Rare, so it borrows from the removal's
            # share of the clock rather than a budget slot of its own.
            release_spare_lock(
                cwd, record, timeout=clock.timeout(branch_metadata_timeout(), "the unlock")
            )
        # Never forced: git itself refuses a worktree still holding a modified or
        # untracked file, so it backstops a gate bug. A refusal keeps the worktree.
        removed = run_git(
            cwd,
            *worktree_remove_argv(record.path),
            timeout=clock.timeout(
                scaled_timeout(Timeout.GIT_WORKTREE, Timeout.GIT_WORKTREE_REMOVE_EVENT_MAX),
                "the removal",
            ),
        )
        if removed.returncode != 0:
            logger.warning(
                "worktree_remove: git refused to remove %s: %s", record.path, removed.stderr.strip()
            )
            return
        if record.branch is not None:
            self._delete_branch(records[0].path, record.branch, clock)

    def _delete_branch(self, repo: Path, name: str, clock: _Clock) -> None:
        """Delete ``name`` when it is a WorktreeCreate branch proven merged.

        Its creator record decides (route ``worktree_create``); only a branch with
        no record falls back to the ``<slug>-<8 hex>`` name shape.
        """
        if clock.left() < _BRANCH_STEP_RESERVE:
            raise _BudgetSpent(f"the branch check of {name}")
        record_timeout = clock.timeout(branch_metadata_timeout(), f"the creator record of {name}")
        if not worktree_branch_deletable(repo, name, timeout=record_timeout):
            logger.info("worktree_remove: %s was not made by WorktreeCreate; branch kept", name)
            return
        default = resolve_default_branch(self._branches, repo)
        if default is None:
            report = CleanupReport(skipped=(f"{name}: no default branch resolves",))
        else:
            try:
                report = delete_if_merged(
                    repo,
                    name,
                    config=self._branches,
                    default=default,
                    probe_timeout=clock.timeout(
                        branch_metadata_timeout(), f"the merge probe of {name}"
                    ),
                )
            except RuntimeError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="an unread ref listing proves nothing, so the branch is kept "
                    "for branch-sweep --clean",
                )
                report = CleanupReport(skipped=(f"{name}: the refs could not be read: {exc}",))
        logger.warning(
            "worktree_remove: %s (made by WorktreeCreate): %s",
            name,
            "; ".join(render(report)),
        )

    @staticmethod
    def _extract_path(hook_input: dict[str, Any]) -> Path | None:
        """Return the first recognisable worktree path in the payload, if any."""
        for key in _PATH_KEYS:
            value = hook_input.get(key)
            if isinstance(value, str) and value:
                return Path(value)
        return None

    def get_claude_md(self) -> str | None:
        """No agent-facing guidance — silent housekeeping."""
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """VERIFIED_BY_LOAD: WorktreeRemove fires only on worktree teardown
        (untriggerable by a tool call), verified by daemon load + unit tests.
        """
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="worktree_remove prunes stale worktrees",
                command='echo "worktree remove verified by unit tests"',
                description=(
                    "WorktreeRemove runs git worktree prune (and removes a named "
                    "worktree) so registrations never accumulate; always a clean {}."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r".*"],
                safety_notes="Untriggerable by tool call; verified by daemon load + unit tests.",
                test_type=TestType.CONTEXT,
                requires_event="WorktreeRemove event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
