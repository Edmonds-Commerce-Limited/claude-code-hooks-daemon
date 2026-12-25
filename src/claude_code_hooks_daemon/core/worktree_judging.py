"""Hand the existing worktree predicates to :func:`worktree_verdict.judge_worktree`.

Plan 00646 Task 2.1. ``worktree-reap`` and the session and stop lines build
:class:`WorktreeFacts` here, so the lock, liveness and ownership reads, the reap
problems and the removal blockers are each read by the code that already owned
them and the verdict is decided in one place.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import agent_ownership
from claude_code_hooks_daemon.core.branch_cleanup import (
    blockers_line,
    worktree_blockers,
)
from claude_code_hooks_daemon.core.branch_delete_decision import live_read_run
from claude_code_hooks_daemon.core.conceded_removals import CONCEDED_TIER
from claude_code_hooks_daemon.core.worktree_reaping import (
    GitResult,
    LiveReads,
    ProcessCwdsFn,
    RunGit,
    WorktreeAgeFn,
    WorktreeState,
    collect_worktree_states,
    default_process_cwds,
    default_worktree_age,
    landed_proof_fn,
    problems_text,
    proof_base_ref,
    reap_problems,
)
from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    WorktreeSide,
    classify_worktrees,
)
from claude_code_hooks_daemon.core.worktree_verdict import (
    VerdictKind,
    WorktreeFacts,
    WorktreeVerdict,
    count_verdicts,
    foreign_side_verdict,
    judge_worktree,
    verdict_summary,
)
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, git_deadline, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

logger = logging.getLogger(__name__)

_LIST_FAILED = "git worktree list failed, so a lock cannot be ruled out"
_LIVENESS_UNKNOWN = "liveness unknown: no process working directory could be read"
_QUEUE_UNREADABLE = "the work queue could not be read, so a running agent cannot be ruled out"
_GONE: Final[str] = "its directory is gone; `git worktree prune` clears the record"
#: Sides whose record only the other side can judge (never acted on from here).
_OTHER_SIDE: Final[frozenset[WorktreeSide]] = frozenset(
    {WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE}
)


def is_other_side(side: WorktreeSide) -> bool:
    """True for a record only the other side of a shared checkout can judge."""
    return side in _OTHER_SIDE


def unstarted_refusal(
    repo: Path,
    branch: str | None,
    worktree: Path,
    *,
    grace_hours: int,
    now: float | None = None,
) -> str | None:
    """Why ``branch`` is not proven merged-after-starting, or None when it is.

    "No commit ahead of the base" also describes a worktree made at the base that
    never started. Consent needs the sweep's own judgement
    (:func:`branch_reflog.judge_branch`, as the inventory reads it): a branch with
    no commit of its own inside the grace window, or a detached HEAD, is not it.
    """
    from claude_code_hooks_daemon.core.branch_reflog import (
        Unstarted,
        creation_time,
        judge_branch,
        parse_reflogs,
        read_common_dir,
        reflogs_args,
    )

    if not branch:
        return "detached HEAD: no branch, so not proven merged"
    reflogs = parse_reflogs(run_git(repo, *reflogs_args([branch])))
    tip = run_git(repo, "log", "-1", "--format=%ct", f"refs/heads/{branch}")
    if tip.returncode != 0 or not tip.stdout.strip().isdigit():
        return f"the tip of {branch} could not be read, so it is not proven merged"
    committed = float(tip.stdout.strip())
    common = read_common_dir(repo, timeout=branch_metadata_timeout())
    found = judge_branch(
        branch,
        reflogs,
        now=time.time() if now is None else now,
        grace_seconds=grace_hours * 3600,
        fallback_created=lambda name: creation_time(
            name, committed, worktrees={branch: worktree}, common_dir=common
        ),
    )
    if found == Unstarted.YES:
        return (
            "unstarted: never committed and created within branches.unstarted_grace_hours, "
            "so not proven merged"
        )
    return None


def tip_on_a_remote(path: Path, *, run_fn: RunGit = run_git) -> bool:
    """Whether a remote-tracking ref holds the worktree's HEAD; False when git cannot say."""
    result = run_fn(
        path, "for-each-ref", "--contains", "HEAD", "--format=%(refname)", "refs/remotes/"
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def held_line(state: WorktreeState, blockers: Sequence[str]) -> str:
    """:func:`blockers_line` for ``state``, and what cleared commits no branch holds.

    Without it a reader sees unheld commits and a line that never mentions them (#1061).
    """
    said = blockers_line(state.path, blockers)
    if state.landed is None or state.landed.tier != CONCEDED_TIER:
        return said
    return f"{said}; its commits do not hold it: {state.landed.detail}"


def facts_for_state(
    state: WorktreeState,
    *,
    holds: agent_ownership.RunningHolds | None,
    locked_paths: frozenset[Path] | None,
    liveness_known: bool,
    blockers: Callable[[Path], Sequence[str]],
    unstarted: Callable[[], str | None],
    run_fn: RunGit = run_git,
    foreign_side: bool = False,
) -> WorktreeFacts:
    """The facts for one collected worktree.

    ``locked_paths`` is None when ``git worktree list`` failed, and
    ``liveness_known`` False when no process working directory could be read:
    each is a fact nobody read, so the verdict is a human's.
    """
    human: str | None = None
    held: str | None = None
    if state.side is WorktreeSide.TRULY_GONE:
        # Nothing at the path to read: the record is a human's (prune), never a removal.
        human = _GONE
    elif locked_paths is None:
        human = _LIST_FAILED
    elif holds is None:
        human = _QUEUE_UNREADABLE
    elif not liveness_known:
        human = _LIVENESS_UNKNOWN
    else:
        held = agent_ownership.ownership_refusal(
            state.branch or "",
            state.path,
            locked=state.path in locked_paths,
            holds=holds,
            harness_directory=False,
        )
    problems = reap_problems(state)
    return WorktreeFacts(
        name=state.name,
        problems=problems,
        problems_text=problems_text(state, problems),
        blockers=lambda: blockers(state.path),
        describe_blockers=lambda found: held_line(state, found),
        unstarted=unstarted,
        unpushed=lambda: not tip_on_a_remote(state.path, run_fn=run_fn),
        human=human,
        held=held,
        # A state collected from the other side's record is never judged removable here.
        foreign_side=foreign_side or is_other_side(state.side),
    )


@dataclass(frozen=True)
class WorktreeReading:
    """Every linked worktree's verdict; ``incomplete`` when the time budget ran out first."""

    verdicts: tuple[WorktreeVerdict, ...]
    incomplete: bool
    #: True when the remote could not be read, so no worktree was proven merged.
    remote_unread: bool = False
    #: True when the remote read came back unread with this read's budget already spent:
    #: the deadline cut the listing short, so the remote itself is not known to fail.
    remote_out_of_time: bool = False


class _TimedLiveReads:
    """:class:`LiveReads` that also notes whether a remote's read was cut by the deadline (#767).

    Judged at the read itself, not later: a remote that fails fast and in time keeps
    the blame even when a later read of this run runs the budget out.
    """

    def __init__(self, inner: LiveReads, out_of_time: Callable[[], bool]) -> None:
        self._inner = inner
        self._out_of_time = out_of_time
        self._asked: set[str] = set()
        self.cut = False

    def __call__(self, remote: str) -> Mapping[str, str] | None:
        """``remote``'s branch tips now, or None, as :class:`LiveReads` answers."""
        first = remote not in self._asked
        self._asked.add(remote)
        heads = self._inner(remote)
        if heads is None and first and self._out_of_time():
            self.cut = True
        return heads

    @property
    def unread(self) -> bool:
        """True when any remote asked about could not be read."""
        return self._inner.unread


@dataclass
class _SpentBudget:
    """What a git call returns once the budget is gone: a failure, never a clean read."""

    returncode: int = GIT_TIMED_OUT
    stdout: str = ""
    stderr: str = "the time budget was spent"


def _other_side_verdicts(classified: Sequence[ClassifiedWorktree]) -> list[WorktreeVerdict]:
    """A verdict for each linked record this side must not act on (foreign, unverifiable, gone)."""
    verdicts: list[WorktreeVerdict] = []
    for item in classified[1:]:
        if item.side in _OTHER_SIDE:
            verdicts.append(foreign_side_verdict())
        elif item.side is WorktreeSide.TRULY_GONE:
            verdicts.append(WorktreeVerdict(VerdictKind.HUMAN, _GONE))
    return verdicts


def _unstarted_of(repo: Path, state: WorktreeState, grace_hours: int) -> Callable[[], str | None]:
    """:func:`unstarted_refusal` for ``state``, to be asked only when the verdict needs it."""

    def ask() -> str | None:
        return unstarted_refusal(repo, state.branch, state.path, grace_hours=grace_hours)

    return ask


def collect_verdicts(
    repo: Path,
    config: BranchesConfig,
    *,
    budget_seconds: float,
    run_fn: RunGit = run_git,
    process_cwds_fn: ProcessCwdsFn = default_process_cwds,
    age_fn: WorktreeAgeFn = default_worktree_age,
    classify_fn: Callable[[Path], tuple[ClassifiedWorktree, ...]] = classify_worktrees,
    clock: Callable[[], float] = time.monotonic,
) -> WorktreeReading:
    """Judge every linked worktree of ``repo`` with the one verdict (Plan 00646 Task 3.1).

    The worktrees are the ones ``worktree-reap`` reads (:func:`collect_worktree_states`),
    plus a ``human`` verdict, flagged foreign-side, for each record the other side of a
    shared checkout made: those are never removable from here. The git calls stop at
    ``budget_seconds``; whatever was not read is reported as ``incomplete``, never
    guessed. A repository whose worktrees cannot be listed has no readings.

    The budget bounds every git call, not only the ones between worktrees: the whole
    read runs inside :func:`git_deadline`, so a call that starts late gets only the
    time left and one that finds none spawns nothing. A read that reaches the deadline
    anywhere, even inside its last call, is ``incomplete``. ``clock`` reads the time
    (injected so a test can move it).
    """
    deadline = clock() + budget_seconds
    spent = False

    def budgeted(cwd: Path, *args: str, **kwargs: object) -> GitResult:
        nonlocal spent
        if clock() >= deadline:
            spent = True
            return _SpentBudget()
        return run_fn(cwd, *args, **kwargs)

    with git_deadline(deadline, clock):
        judged = _judge_all(
            repo,
            config,
            budgeted,
            process_cwds_fn=process_cwds_fn,
            age_fn=age_fn,
            classify_fn=classify_fn,
            out_of_time=lambda: clock() >= deadline,
        )
    out_of_time = spent or clock() >= deadline
    if judged is None:
        return WorktreeReading((), out_of_time)
    return WorktreeReading(
        tuple(judged.found),
        out_of_time or judged.stopped,
        remote_unread=judged.remote_unread,
        remote_out_of_time=judged.remote_out_of_time,
    )


@dataclass
class _Judged:
    """The verdicts read so far, and whether the loop stopped for want of time."""

    found: list[WorktreeVerdict]
    stopped: bool = False
    remote_unread: bool = False
    remote_out_of_time: bool = False


def _judge_all(
    repo: Path,
    config: BranchesConfig,
    budgeted: RunGit,
    *,
    process_cwds_fn: ProcessCwdsFn,
    age_fn: WorktreeAgeFn,
    classify_fn: Callable[[Path], tuple[ClassifiedWorktree, ...]],
    out_of_time: Callable[[], bool],
) -> _Judged | None:
    """The verdicts for ``repo``'s linked worktrees; None when they cannot be listed."""
    classified: tuple[ClassifiedWorktree, ...] = ()
    base: str | None = None
    try:
        classified = classify_fn(repo)
        base = git_sync.resolve_default_branch(config, repo)
    except RuntimeError as exc:
        log_and_continue(
            logger, exc, reason="the worktrees cannot be listed, so none can be judged"
        )
    if base is None:
        return None
    judged = _Judged(_other_side_verdicts(classified))
    # A record the other side made, or whose directory is gone, already has its verdict:
    # reading it as a worktree too would count it twice.
    spoken_for = {item.record.path for item in classified[1:] if item.side is not WorktreeSide.LIVE}
    cwds = process_cwds_fn()
    # The same base and proofs as worktree-reap (#596), judged against the LIVE default.
    # The hook is bound by a time budget, so the remote is listed ONCE for the whole run
    # with a short timeout and the map is shared by the counts and every branch proof; a
    # remote that cannot be read proves nothing.
    live = _TimedLiveReads(LiveReads(repo, timeout=Timeout.GIT_HOOK_LS_REMOTE), out_of_time)
    proof_base = proof_base_ref(repo, base, remote=config.remote, run_fn=budgeted)
    # The run also shares the decision module's own cache, so no other live read in it
    # can make a second listing.
    with live_read_run():
        states = collect_worktree_states(
            repo,
            proof_base,
            run_fn=budgeted,
            process_cwds_fn=lambda: cwds,
            age_fn=age_fn,
            landed_fn=landed_proof_fn(
                repo, tuple(dict.fromkeys((proof_base, base))), live_heads_fn=live
            ),
            live_heads_fn=live,
        )
    judged.remote_unread = live.unread
    judged.remote_out_of_time = live.cut
    holds = agent_ownership.read_running_holds(get_untracked_dir(repo), repo)
    locked = frozenset(item.record.path for item in classified if item.record.locked)
    regenerable = config.cleanup_after_merge.regenerable
    for state in states:
        if out_of_time():
            judged.stopped = True
            break
        if state.path in spoken_for:
            continue
        facts = facts_for_state(
            state,
            holds=holds,
            locked_paths=locked,
            liveness_known=bool(cwds),
            blockers=lambda path: worktree_blockers(path, regenerable),
            unstarted=_unstarted_of(repo, state, config.unstarted_grace_hours),
            run_fn=budgeted,
        )
        judged.found.append(judge_worktree(facts))
    return judged


def worktree_summary_lines(
    repo: Path,
    config: BranchesConfig,
    *,
    budget_seconds: float,
    process_cwds_fn: ProcessCwdsFn = default_process_cwds,
    age_fn: WorktreeAgeFn = default_worktree_age,
    run_fn: RunGit = run_git,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """The session-start and stop lines: worktrees counted by verdict, and what clears them."""
    try:
        reading = collect_verdicts(
            repo,
            config,
            budget_seconds=budget_seconds,
            run_fn=run_fn,
            process_cwds_fn=process_cwds_fn,
            age_fn=age_fn,
            clock=clock,
        )
    except Exception as exc:  # advisory lines must never break a hook
        log_and_continue(
            logger,
            exc,
            reason="the worktree count is advisory; `worktree-reap` reports the failure itself",
        )
        return []
    lines = verdict_summary(
        count_verdicts(reading.verdicts, incomplete=reading.incomplete),
        reap_command=daemon_cli_command_for_docs("worktree-reap", "--reap"),
    )
    if reading.remote_unread and reading.remote_out_of_time:
        # The listing runs inside this read's budget (git_deadline), so a listing the
        # deadline cut says nothing about the remote itself (#767).
        lines.append(
            f"Worktrees: remote unread (this read's {budget_seconds:g}s time budget ran out "
            f"before `git ls-remote {config.remote}` answered, which says nothing about the "
            "remote itself), so none is proven merged or removable."
        )
    elif reading.remote_unread:
        lines.append(
            f"Worktrees: remote unread (`git ls-remote {config.remote}` failed or timed out), "
            "so none is proven merged or removable."
        )
    return lines
