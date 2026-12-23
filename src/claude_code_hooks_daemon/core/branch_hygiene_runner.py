"""Run branch hygiene automatically and say once what it removed (Plan 00656 R2).

The every-prompt surface calls :meth:`HygieneRunner.kick`; at most once per
interval per repository it starts a background run of
:func:`branch_handover.handed_over` and :func:`branch_handover.remove_handed_over`,
so a prompt never waits on git or the remote. The same run applies the expired-scratch
sweep in this process (:func:`scratch_apply.apply_expired_scratch`, Plan 00656 Task 2.8)
and adds its removed count to the one line. That step is told which session is
prompting (it never reads the environment: the daemon's own is not a session's),
runs on a small walk budget, and ``scratch.sweep.auto_apply: false`` turns it off. The
run's one-line summary is held
until the next prompt takes it with :meth:`HygieneRunner.take_report`. Nothing here
asks a question and nothing here raises: a failed run is logged and is silence.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_handover import (
    HandoverRemoval,
    handed_over,
    open_pr_branches,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.branch_open_pr_record import record_open_prs_default
from claude_code_hooks_daemon.core.holder_refs import fetch_holder_refs
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck
from claude_code_hooks_daemon.core.owner_merge_record import (
    OwnedMerge,
    drop_owned,
    read_owned,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_AUTO_APPLY_ENTRY_SHARE,
    SCRATCH_AUTO_APPLY_MAX_INODES,
    SCRATCH_AUTO_APPLY_SECONDS,
    ScratchApplyResult,
    apply_expired_scratch,
    project_config,
)
from claude_code_hooks_daemon.core.scratch_walk import cli_sweep_route
from claude_code_hooks_daemon.core.worktree_side import (
    WorktreeSide,
    classify_worktrees,
    prune_sparing_other_side,
)
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from claude_code_hooks_daemon.utils.name_preview import capped_names

logger = logging.getLogger(__name__)

#: Seconds between two automatic runs on one repository.
HYGIENE_INTERVAL_SECONDS: Final[float] = 600.0
#: Seconds the whole registration prune (listings, reachability check, prune) may take.
PRUNE_BUDGET_SECONDS: Final[float] = 60.0
#: How many STUCK scratch entries the hygiene line names before "+N more".
STUCK_NAME_CAP: Final[int] = 5
Sweep = Callable[[Path, BranchesConfig], HandoverRemoval]
#: ``(repo, prompting session id or None)``.
ScratchStep = Callable[[Path, str | None], ScratchApplyResult]
Starter = Callable[[Callable[[], None]], None]
#: ``(repo, config, session id or None)`` -> what the seat's own merges let it remove.
OwnerStep = Callable[[Path, BranchesConfig, str | None], HandoverRemoval]
#: ``repo`` -> the stale registrations it pruned.
PruneStep = Callable[[Path], tuple[Path, ...]]
#: ``repo`` -> records the open pull requests for the stop guard (Plan 00665 A3).
RecordStep = Callable[[Path], None]


def prune_stale_registrations(repo: Path) -> tuple[Path, ...]:
    """Prune the worktree registrations whose directory is gone on THIS side (Plan 00665 B4).

    Only a record classified ``truly-gone`` is a candidate: git lists it prunable, its
    directory is missing and its origin marker names this side's own checkout. The
    scoped prune (:func:``prune_sparing_other_side``) locks every foreign-side or
    unverifiable record for its length, so another side's registration is never
    pruned. Nothing is pruned when the records cannot be read; the paths pruned are
    returned, empty on any failure (logged, never raised).
    """
    try:
        before = {
            item.record.path
            for item in classify_worktrees(repo)
            if item.side is WorktreeSide.TRULY_GONE
        }
        if not before:
            return ()
        outcome = prune_sparing_other_side(
            repo, timeout=Timeout.GIT_WORKTREE, deadline=time.monotonic() + PRUNE_BUDGET_SECONDS
        )
        for problem in outcome.problems:
            logger.warning("branch hygiene: worktree prune: %s", problem)
        if not outcome.pruned:
            return ()
        after = {item.record.path for item in classify_worktrees(repo)}
    except (RuntimeError, OSError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: worktree registrations could not be read; none is pruned",
            level=logging.WARNING,
        )
        return ()
    # A record another session removed in the meantime is also in `before` and absent
    # after, so it can be named here: over-reporting only, nothing extra is removed.
    return tuple(sorted(before - after))


def apply_expired_scratch_quietly(repo: Path, session_id: str | None) -> ScratchApplyResult:
    """The expired-scratch apply, in this process, printing nothing (Plan 00656 Task 2.8).

    It is the same core as ``housekeeping --run scratch-sweep-apply`` and keeps every
    guard of it (TTL, ``.scratch-keep``, in-use liveness, the ``scratch`` config: a root
    whose TTL is ``"*"`` is never cleared). With no ``emit`` and no progress it writes
    nothing to the daemon's output.

    ``session_id`` is the prompting session, from the hook event: its own session
    directory is never touched, and None (unknown) leaves every session directory alone.
    The walk gets the small automatic budget, not the CLI's. ``scratch.sweep.auto_apply:
    false`` turns the step off; a config that cannot be read falls through so the core
    refuses it by name.
    """
    try:
        enabled = project_config(repo).scratch.sweep.auto_apply
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the scratch config could not be read; the step stays "
            "enabled so the core refuses it by name",
        )
        enabled = True
    if not enabled:
        return ScratchApplyResult()
    return apply_expired_scratch(
        repo,
        own_session=session_id,
        budget_seconds=SCRATCH_AUTO_APPLY_SECONDS,
        max_inodes=SCRATCH_AUTO_APPLY_MAX_INODES,
        entry_share=SCRATCH_AUTO_APPLY_ENTRY_SHARE,
        # A daemon thread on a 5 s budget: the worktrees' roots wait for the housekeeping verb.
        include_worktrees=False,
    )


def _scratch_outcome(
    step: ScratchStep, repo: Path, session_id: str | None
) -> tuple[int, tuple[str, ...]]:
    """What ``step`` did: expired entries removed, and the entries it left STUCK by name.

    Nothing when it refuses or fails. A failure here is logged and never stops the
    branch-hygiene part of the run.
    """
    try:
        result = step(repo, session_id)
    except Exception as exc:  # the scratch part must never stop the branch part
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the expired-scratch step failed; branches are still swept",
            level=logging.WARNING,
        )
        return 0, ()
    if result.refusal:
        logger.warning("branch hygiene: scratch apply refused: %s", result.refusal)
    for error in result.errors:
        logger.warning("branch hygiene: scratch entry not deleted: %s", error)
    return result.deleted, tuple(name for name, _why in result.stuck)


def _pruned_registrations(prune: PruneStep, repo: Path) -> tuple[Path, ...]:
    """The registrations ``prune`` removed; none when it fails (logged, never stops the run)."""
    try:
        return prune(repo)
    except Exception as exc:  # the prune part must never stop the rest of the run
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the stale-registration prune failed; the rest is reported",
            level=logging.WARNING,
        )
        return ()


def run_summary(
    removal: HandoverRemoval,
    scratch_removed: int,
    pruned: tuple[Path, ...] = (),
    stuck: tuple[str, ...] = (),
) -> str | None:
    """The run's ONE line: branches, scratch, stuck entries and pruned registrations, or None."""
    parts: list[str] = []
    branches = removal.summary()
    if branches is not None:
        parts.append(branches)
    if scratch_removed:
        noun = "entry" if scratch_removed == 1 else "entries"
        scratch = f"removed {scratch_removed} expired scratch {noun}"
        parts.append(
            f"{scratch[0].upper()}{scratch[1:]}." if parts else f"Scratch hygiene: {scratch}."
        )
    if stuck:
        lead = "Scratch hygiene: " if not parts else ""
        parts.append(
            f"{lead}{len(stuck)} scratch {'entry' if len(stuck) == 1 else 'entries'} not judged "
            f"this run and never removed ({capped_names(stuck, STUCK_NAME_CAP)}); {cli_sweep_route()}."
        )
    if pruned:
        noun = "registration" if len(pruned) == 1 else "registrations"
        names = ", ".join(str(path) for path in pruned)
        lead = "Pruned" if parts else "Worktree hygiene: pruned"
        parts.append(f"{lead} {len(pruned)} stale worktree {noun}: {names}.")
    return " ".join(parts) if parts else None


def sweep_handed_over(
    repo: Path,
    config: BranchesConfig,
    pr_lookup: Callable[[Path], frozenset[str]] = open_pr_branches,
    *,
    live_check: LiveCheck | None = None,
) -> HandoverRemoval:
    """Remove every branch R1 proves handed over, except one an agent is working in.

    Nothing when the remote default is unknown, or when the open pull requests cannot
    be read: the head or base of an open pull request is never removed (review I-A).
    """
    default = resolve_remote_default_branch(config, repo, remote=config.remote)
    if not default:
        return HandoverRemoval()
    try:
        open_prs = pr_lookup(repo)
    except GhError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the open pull requests could not be read; every branch is kept",
            level=logging.WARNING,
        )
        return HandoverRemoval()
    # Refresh the copies of the remote's configured non-branch holders, if any; a failed
    # fetch only leaves them as they were, since every delete checks the live remote.
    fetch_holder_refs(repo, config)
    idle = reap_idle_agent_worktrees(repo, config, default, keep=open_prs)
    found = handed_over(repo, config, default, keep=open_prs)
    removal = remove_handed_over(repo, config, default, found, live_check=live_check)
    return replace(
        removal,
        worktrees=(*idle.worktrees, *removal.worktrees),
        kept=(*idle.kept, *removal.kept),
    )


def owner_cleanup_after_merge(
    repo: Path,
    config: BranchesConfig,
    names: Collection[str],
    pr_lookup: Callable[[Path], frozenset[str]] = open_pr_branches,
    *,
    live_check: LiveCheck | None = None,
) -> HandoverRemoval:
    """The owning seat's cleanup of the branches it just merged, without the worktree grace.

    Only ``names`` are judged. The same proofs as :func:`sweep_handed_over` apply (merged
    into a live remote holder, no open pull request, not live, worktree clean); only
    the one-hour grace of the periodic sweep is skipped. Any unreadable check keeps.
    """
    default = resolve_remote_default_branch(config, repo, remote=config.remote)
    if not default or not names:
        return HandoverRemoval()
    try:
        open_prs = pr_lookup(repo)
    except GhError as exc:
        log_and_continue(
            logger,
            exc,
            reason="owner cleanup: the open pull requests could not be read; every branch is kept",
            level=logging.WARNING,
        )
        return HandoverRemoval()
    fetch_holder_refs(repo, config)
    wanted = set(names)
    found = [h for h in handed_over(repo, config, default, keep=open_prs) if h.name in wanted]
    return remove_handed_over(
        repo, config, default, found, live_check=live_check, owner_cleanup=True
    )


def _combined(first: HandoverRemoval, second: HandoverRemoval) -> HandoverRemoval:
    """Both runs' removals, kept lines and structured reasons, in order."""
    return HandoverRemoval(
        local=(*first.local, *second.local),
        remote=(*first.remote, *second.remote),
        worktrees=(*first.worktrees, *second.worktrees),
        kept=(*first.kept, *second.kept),
        judged=(*first.judged, *second.judged),
        grace_kept=(*first.grace_kept, *second.grace_kept),
    )


def _tip_of(repo: Path, name: str) -> str | None:
    """The local tip of ``name``, or None when there is no such local branch."""
    found = run_git(
        repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}", timeout=Timeout.GIT_CONTEXT
    )
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else None


def _owned_still_at_tip(repo: Path, owned: Sequence[OwnedMerge]) -> list[OwnedMerge]:
    """The entries whose local branch has not moved since the merge (or is already gone)."""
    return [m for m in owned if _tip_of(repo, m.name) in (None, m.tip)]


def settled_names(removal: HandoverRemoval, names: Collection[str]) -> set[str]:
    """The names the run reached and is finished with, whatever the reason text says.

    Removed, or kept for any reason other than the worktree grace. A name the proof
    did not reach (a merge not pushed yet, say) is not settled and stays recorded.
    """
    reached = {name for name in removal.judged if name in names}
    return reached - set(removal.grace_kept)


def _gone_everywhere(repo: Path, config: BranchesConfig, name: str) -> bool:
    """No local branch and no remote-tracking copy: nothing is left to clean."""
    if _tip_of(repo, name) is not None:
        return False
    tracking = run_git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        f"refs/remotes/{config.remote}/{name}",
        timeout=Timeout.GIT_CONTEXT,
    )
    return tracking.returncode != 0


def run_owner_cleanup(
    repo: Path,
    config: BranchesConfig,
    session_id: str | None,
    *,
    pr_lookup: Callable[[Path], frozenset[str]] = open_pr_branches,
    live_check: LiveCheck | None = None,
    now: float | None = None,
) -> HandoverRemoval:
    """Clean the branches THIS session recorded as merged, without the worktree grace.

    Only fresh entries the session itself recorded count; one whose branch has moved
    since the merge is dropped and left to the periodic sweep. An entry is dropped once
    it is removed or kept for a reason other than the grace; one not provable yet (the
    merge is not pushed) stays for a later run until it goes stale.
    """
    if session_id is None:
        return HandoverRemoval()
    untracked = get_untracked_dir(repo)
    owned = read_owned(untracked, session_id, now=time.time() if now is None else now)
    if not owned:
        return HandoverRemoval()
    current = _owned_still_at_tip(repo, owned)
    moved = {m.name for m in owned} - {m.name for m in current}
    gone = {m.name for m in current if _gone_everywhere(repo, config, m.name)}
    names = [m.name for m in current if m.name not in gone]
    removal = (
        owner_cleanup_after_merge(repo, config, names, pr_lookup, live_check=live_check)
        if names
        else HandoverRemoval()
    )
    drop_owned(untracked, session_id, moved | gone | settled_names(removal, names))
    return removal


#: The name of the thread a background run executes on.
HYGIENE_THREAD_NAME: Final[str] = "branch-hygiene"


def _background(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name=HYGIENE_THREAD_NAME, daemon=True).start()


class HygieneRunner:
    """Throttled background runs and the report each leaves for the next prompt."""

    def __init__(
        self,
        *,
        sweep: Sweep = sweep_handed_over,
        owner: OwnerStep = run_owner_cleanup,
        scratch: ScratchStep = apply_expired_scratch_quietly,
        prune: PruneStep = prune_stale_registrations,
        record: RecordStep = record_open_prs_default,
        start: Starter = _background,
        clock: Callable[[], float] = time.monotonic,
        interval: float = HYGIENE_INTERVAL_SECONDS,
    ) -> None:
        self._sweep = sweep
        self._owner = owner
        self._scratch = scratch
        self._prune = prune
        self._record = record
        self._start = start
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._running: set[str] = set()
        self._reports: dict[str, str] = {}
        #: The last line left per repository: an identical one is never left again (#391).
        self._said: dict[str, str] = {}
        #: The STUCK scratch set of the last run per repository: the same set is not repeated.
        self._stuck_seen: dict[str, frozenset[str]] = {}
        self._keys: dict[str, str] = {}

    def kick(self, repo: Path, config: BranchesConfig, session_id: str | None = None) -> None:
        """Start a run on ``repo`` when none is running and the interval has passed.

        ``session_id`` is the prompting session (None when the event carries none); the
        automatic scratch delete leaves that session's own directory alone.
        """
        key = self._key(repo)
        with self._lock:
            now = self._clock()
            last = self._last.get(key)
            if key in self._running or (last is not None and now - last < self._interval):
                return
            self._last[key] = now
            self._running.add(key)

        def job() -> None:
            removal = HandoverRemoval()
            # The seat's own merges first (no grace), then the periodic sweep of the rest.
            for step in (
                partial(self._owner, repo, config, session_id),
                partial(self._sweep, repo, config),
            ):
                try:
                    removal = _combined(removal, step())
                except Exception as exc:  # a background run must never escape its thread
                    log_and_continue(
                        logger,
                        exc,
                        reason="branch hygiene: the automatic run failed; nothing is reported "
                        "and the next interval tries again",
                        level=logging.WARNING,
                    )
            try:
                self._record(repo)
            except Exception as exc:  # the record is a courtesy to the stop guard, never fatal
                log_and_continue(
                    logger,
                    exc,
                    reason="branch hygiene: the open pull request record failed; the stop "
                    "guard keeps every finding",
                    level=logging.WARNING,
                )
            scratch_removed, stuck = _scratch_outcome(self._scratch, repo, session_id)
            with self._lock:
                # Only a changed, non-empty set is news; a clearing is silence.
                seen = self._stuck_seen.get(key, frozenset())
                self._stuck_seen[key] = frozenset(stuck)
            news = tuple(sorted(stuck)) if frozenset(stuck) != seen else ()
            line = run_summary(
                removal,
                scratch_removed,
                _pruned_registrations(self._prune, repo),
                news,
            )
            with self._lock:
                self._running.discard(key)
                # A run that changed nothing ("removed nothing; kept N" again) is not news.
                # A changed STUCK set is news even when its line equals an earlier one.
                if line is not None and (bool(news) or line != self._said.get(key)):
                    self._reports[key] = line
                    self._said[key] = line

        self._start(job)

    def _key(self, repo: Path) -> str:
        """One key per REPOSITORY (its git common dir), so linked worktrees share a run."""
        cached = self._keys.get(str(repo))
        if cached is not None:
            return cached
        found = run_git(
            repo,
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            timeout=Timeout.GIT_CONTEXT,
        )
        key = found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else str(repo)
        self._keys[str(repo)] = key
        return key

    def take_report(self, repo: Path) -> str | None:
        """The one line the last run left for ``repo``, once; None when there is none."""
        key = self._key(repo)
        with self._lock:
            return self._reports.pop(key, None)


#: The runner the prompt surface shares across sessions of this daemon.
HYGIENE_RUNNER: Final[HygieneRunner] = HygieneRunner()
