"""Reap idle sub-agent worktrees by the daemon's own disposal path (Plan 00665 B5).

A sub-agent's isolation worktree (under ``.claude/worktrees/`` or named ``agent-*``) is
usually detached, so the branch-keyed hand-over never selects it, and the ownership
guard leaves the harness directory to Claude Code. Nothing removed them. A worktree
goes here only when nothing is lost: not locked, no running work-queue record, no
live process inside it (an unreadable process table counts as live), untouched for
:data:`WORKTREE_GRACE_SECONDS`, clean (no change, untracked or ignored path), not the
head or base of an open pull request, and its HEAD held by the default branch (an
integration line is not enough) that the live remote still confirms.
Removal is ``git worktree remove`` without ``--force``.

A detached worktree that is no agent's has to pass the same checks and the rules of
:mod:`detached_worktrees` (GitHub #1155). One on a branch belongs to the hand-over.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.agent_ownership import (
    canonical_path,
    in_harness_directory,
    read_running_holds,
)
from claude_code_hooks_daemon.core.branch_cleanup import (
    _remove_worktree,
    reap_leftovers,
    removal_blockers,
    removal_regenerable,
)
from claude_code_hooks_daemon.core.branch_delete_decision import standard_refusals
from claude_code_hooks_daemon.core.branch_handover import (
    WORKTREE_GRACE_SECONDS,
    HandoverReadError,
    HandoverRemoval,
    _Containment,
    _holder_on_remote,
    _last_touched,
    _live_holders,
)
from claude_code_hooks_daemon.core.detached_worktrees import (
    Notices,
    PendingNotice,
    loss_reason,
    notice_line,
    outside_reason,
)
from claude_code_hooks_daemon.core.half_removed_worktree import cut_off_worktrees
from claude_code_hooks_daemon.core.scratch_worktree_release import unheld_reflog_commit
from claude_code_hooks_daemon.core.worktree_side import unique_commit_reason
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, parse_worktree_porcelain, run_git

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap

logger = logging.getLogger(__name__)

_AGENT_PREFIX = "agent-"
_REMOTES_PREFIX = "refs/remotes/"


def _tip(repo: Path, ref: str) -> str | None:
    found = run_git(repo, "rev-parse", "--verify", "--quiet", ref, timeout=Timeout.GIT_CONTEXT)
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else None


def _held_live(
    repo: Path,
    config: BranchesConfig,
    default: str,
    head: str,
    containment: _Containment,
    live: Mapping[str, str],
) -> bool:
    """True when the default contains ``head`` and the live remote still has that tip.

    Removing a worktree needs the default itself, never an integration line.
    """
    for holder in containment.holders(head):
        if holder != default:
            continue
        ref = f"{_REMOTES_PREFIX}{config.remote}/{holder}"
        tip = _tip(repo, ref)
        if tip is not None and live.get(_holder_on_remote(config, ref)) == tip:
            return True
    return False


def _open_pr_reason(
    repo: Path, config: BranchesConfig, branch: str | None, head: str, keep: Collection[str]
) -> str | None:
    """Why an open pull request (``keep``: its branch names) holds the worktree, or None."""
    if branch is not None and branch in keep:
        return f"{branch} is the head or base of an open pull request"
    for name in keep:
        for ref in (f"{HEADS_PREFIX}{name}", f"{_REMOTES_PREFIX}{config.remote}/{name}"):
            if _tip(repo, ref) == head:
                return f"its HEAD is the tip of {name}, a branch of an open pull request"
    return None


def _keep_reason(
    repo: Path,
    config: BranchesConfig,
    path: Path,
    branch: str | None,
    head: str,
    keep: Collection[str],
    process_cwds: Callable[[], Mapping[int, Path]] | None,
    clock: float,
) -> str | None:
    """Why the worktree is kept before the holder check, or None."""
    pull_request = _open_pr_reason(repo, config, branch, head, keep)
    if pull_request is not None:
        return pull_request
    from claude_code_hooks_daemon.core.merged_proof import live_refusal

    live = live_refusal(path, process_cwds)
    if live is not None:
        return live
    if clock - _last_touched(path) < WORKTREE_GRACE_SECONDS:
        return "it was used within the grace period"
    return None


def _history_reason(repo: Path, path: Path) -> tuple[str | None, bool]:
    """``(why a plain removal would lose a commit or None, whether it was read)``."""
    # The worktree's HEAD reflog goes with it: a commit only that reflog holds is lost.
    unheld = unheld_reflog_commit(lambda *argv: run_git(path, *argv, timeout=Timeout.GIT_CONTEXT))
    if unheld is None:
        return "its HEAD reflog could not be read", False
    if unheld:
        return f"commit {unheld} is held only by its HEAD reflog", True
    # Per-worktree refs and their reflogs go with the worktree too.
    from claude_code_hooks_daemon.core.worktree_reaping import LiveReads

    reason = unique_commit_reason(
        repo, path, timeout=Timeout.GIT_CONTEXT, live_heads_fn=LiveReads(repo)
    )
    return reason, True


def finish_cut_off_removals(
    repo: Path, config: BranchesConfig, default: str, *, keep: Collection[str]
) -> HandoverRemoval:
    """Finish each worktree removal that was cut off part-way; keep the rest with a reason.

    No other step reaches such a leftover: git calls it prunable, and its folder answers no
    git question. The whole reap's checks decide; an open pull request or an active-wip
    entry keeps its worktree here as in the other steps.
    """
    try:
        found = cut_off_worktrees(repo)
    except (RuntimeError, OSError) as exc:
        log_and_continue(
            logger, exc, reason="cut-off worktree removals could not be listed; none is finished"
        )
        found = ()
    if not found:
        return HandoverRemoval()
    from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap

    (refusals,) = standard_refusals(repo, remote=config.remote)
    reaper = AutomaticWholeReap(repo, config, default)
    removed: list[Path] = []
    kept: list[str] = []
    whole: list[str] = []
    waiting: list[Path] = []
    for record in found:
        path, branch = record.path, record.branch
        reason = _open_pr_reason(repo, config, branch, str(record.head), keep)
        if reason is None and branch is not None:
            reason = refusals(branch)
        if reason is None:
            outcome = reaper.reap(path)
            if outcome.removed:
                removed.append(path)
                whole.append(outcome.line)
                continue
            reason = outcome.line
            if outcome.waits:
                waiting.append(path)
        kept.append(f"{path}: {reason}")
        logger.info("cut-off worktree removal not finished %s", kept[-1])
    return HandoverRemoval(
        worktrees=tuple(removed), kept=tuple(kept), whole=tuple(whole), waiting=tuple(waiting)
    )


def _is_agents(path: Path) -> bool:
    """Whether the worktree is one the harness made for a sub-agent."""
    return in_harness_directory(path) or path.name.startswith(_AGENT_PREFIX)


def _taken_after_notice(
    path: Path,
    history: str | None,
    *,
    reaper: AutomaticWholeReap,
    notices: Notices,
    now: float,
) -> HandoverRemoval:
    """What happens to the done detached worktree at ``path``: kept, named, or removed whole."""
    reason = history if history is not None else loss_reason(removal_blockers(path))
    if reason is not None:
        return HandoverRemoval(kept=(f"{path}: {reason}",))
    try:
        due_at = notices.due_at(path, now)
        if due_at is None:
            judged = reaper.judge(path)
            if not judged.reapable:
                return HandoverRemoval(kept=(f"{path}: {judged.line}",))
            return HandoverRemoval(noticed=(PendingNotice(path, notices.store),))
    except OSError as exc:
        log_and_continue(
            logger, exc, reason="a worktree whose notice cannot be read is not removed"
        )
        return HandoverRemoval(kept=(f"{path}: the notice of its removal could not be read",))
    if now < due_at:
        logger.info("detached worktree will be removed: %s", notice_line(path, due_at))
        return HandoverRemoval()
    outcome = reaper.reap(path)
    if outcome.removed:
        return HandoverRemoval(worktrees=(path,), whole=(outcome.line,))
    return HandoverRemoval(
        kept=(f"{path}: {outcome.line}",), waiting=(path,) if outcome.waits else ()
    )


def reap_idle_agent_worktrees(
    repo: Path,
    config: BranchesConfig,
    default: str,
    *,
    keep: Collection[str],
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    now: float | None = None,
    untracked: Path | None = None,
) -> HandoverRemoval:
    """Remove each idle, fully held agent or detached worktree; keep the rest with a reason.

    One that holds ignored files, or a commit only its own history holds, is removed whole
    (:class:`whole_worktree_reap.AutomaticWholeReap`), with all of that reap's checks and pins.
    """
    clock = time.time() if now is None else now
    listing = run_git(repo, "worktree", "list", "--porcelain", timeout=Timeout.GIT_CONTEXT)
    if listing.returncode != 0:
        logger.warning("idle agent worktrees: git worktree list failed; nothing reaped")
        return HandoverRemoval()
    listed = parse_worktree_porcelain(listing.stdout)
    if not listed:
        return HandoverRemoval()
    main, *records = listed
    candidates = [
        r
        for r in records
        if not r.prunable and r.head is not None and (r.branch is None or _is_agents(r.path))
    ]
    notices = Notices(get_untracked_dir(main.path))
    notices.keep_only([r.path for r in candidates if not _is_agents(r.path)])
    if not candidates:
        return HandoverRemoval()
    looked = tuple(r.path for r in candidates)
    holds = read_running_holds(
        untracked if untracked is not None else get_untracked_dir(repo), repo
    )
    if holds is None:
        unknown = [
            f"{r.path}: the work queue is unreadable, so a running agent cannot be ruled out"
            for r in candidates
        ]
        for line in unknown:
            logger.info("idle agent worktree kept %s", line)
        return HandoverRemoval(kept=tuple(unknown), looked=looked)
    containment = _Containment(repo, config)
    # A branch on the active-wip ledger keeps its worktree too: the ledger is read once.
    (refusals,) = standard_refusals(repo, remote=config.remote)
    live: Mapping[str, str] | None = None
    removed: list[Path] = []
    kept: list[str] = []
    whole: list[str] = []
    waiting: list[Path] = []
    noticed: list[PendingNotice] = []
    from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap

    reaper = AutomaticWholeReap(
        repo, config, default, process_cwds=process_cwds, now_fn=lambda: clock
    )
    for record in candidates:
        path, head = record.path, str(record.head)
        if not _is_agents(path) and (outside := outside_reason(path, main.path)) is not None:
            kept.append(f"{path}: {outside}")
            continue
        if record.locked:
            kept.append(f"{path}: the worktree is locked")
            continue
        if canonical_path(path, Path("/")) in holds.worktrees or (
            record.branch is not None and record.branch in holds.branches
        ):
            kept.append(f"{path}: a running work-queue agent owns it")
            continue
        if record.branch is not None and (ledgered := refusals(record.branch)) is not None:
            kept.append(f"{path}: {ledgered}")
            continue
        reason = _keep_reason(repo, config, path, record.branch, head, keep, process_cwds, clock)
        if reason is not None:
            kept.append(f"{path}: {reason}")
            continue
        if live is None:
            live = _live_holders(repo, config) or {}
        if not _held_live(repo, config, default, head, containment, live):
            kept.append(f"{path}: its HEAD is not held by the default on the live remote")
            continue
        history, was_read = _history_reason(repo, path)
        if not was_read:
            kept.append(f"{path}: {history}")
            continue
        if not _is_agents(path):
            step = _taken_after_notice(path, history, reaper=reaper, notices=notices, now=clock)
            removed.extend(step.worktrees)
            whole.extend(step.whole)
            kept.extend(step.kept)
            waiting.extend(step.waiting)
            noticed.extend(step.noticed)
            continue
        blockers = removal_blockers(path)
        if blockers or history is not None:
            leftovers = reap_leftovers(
                repo,
                path,
                blockers,
                history=history,
                reaper=reaper,
                config=config,
                default=default,
                process_cwds=process_cwds,
            )
            if leftovers.reaped is None:
                kept.append(f"{path}: {leftovers.kept}")
                if leftovers.waits:
                    waiting.append(path)
                continue
            whole.append(leftovers.reaped)
            removed.append(path)
            continue
        refusal = _remove_worktree(repo, path, regenerable=removal_regenerable())
        if refusal is not None:
            kept.append(f"{path}: git refused to remove it: {refusal}")
            continue
        removed.append(path)
    for line in kept:
        logger.info("idle agent worktree kept %s", line)
    return HandoverRemoval(
        worktrees=tuple(removed),
        kept=tuple(kept),
        whole=tuple(whole),
        waiting=tuple(waiting),
        noticed=tuple(noticed),
        looked=looked,
    )


__all__ = ["HandoverReadError", "finish_cut_off_removals", "reap_idle_agent_worktrees"]
