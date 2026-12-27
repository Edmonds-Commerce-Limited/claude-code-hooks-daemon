"""Decide whether an agent worktree is safe to remove.

Agent worktrees under ``.claude/worktrees/`` outlive the session that created
them and nothing removes them, so they accumulate: this repo reached 21, of
which every one was stale (Plan 00349, Task 1.1). The cost is disk and
legibility — a *live* agent worktree becomes hard to spot among the dead ones,
which matters because the isolation advice for concurrent agents depends on
seeing them.

**Unknown means not reapable, and that rule costs something on purpose.** Of
the 21, six were provably safe: their one apparently-unlanded commit had landed
on ``main`` under a different SHA after a rebase, and their one staged file was
a superseded draft of a *gitignored* file. But establishing that took reading a
commit subject, checking a plan folder's location, and comparing byte counts —
judgements this predicate cannot make. From here, a rebased-and-landed commit
and genuinely unlanded work look identical. So it refuses, and the caller
names each one for the agent to clear rather than reaping them.

The alternative — teaching it that ignored files or already-landed patches do
not count — would have cleared those six correctly and then been wrong the
first time an agent staged something that mattered. A reaper that is
occasionally too cautious wastes disk; one that is occasionally too eager
destroys work that exists nowhere else.

**#596: the commit rules defer to `delete-branch`'s proof.** When commits
are ahead of the base, the collector asks the one branch delete decision
(:func:`branch_delete_decision.decide_deletions`, offline): an ancestor of the
default's remote-tracking ref, none of the keep rules (protected, exempt, release,
active-wip) applying. A proof for the tip the worktree is at clears the commits-ahead
and `git cherry` rules; nothing else is cleared. The base is the remote-tracking
default (:func:`proof_base_ref`), with the local branch as a second target, so a
stale local `main` never reads a merged branch as unmerged.

**Plan 00372: a worktree with no history of its own is not evidence that it
is finished.** A worktree created moments earlier for an actively-working
agent has no uncommitted paths, no commits ahead and no unlanded patches — it
looks EXACTLY like one of the 15 stale-and-clean worktrees above, because
nothing about git's own state distinguishes "just started" from "finished
long ago". Two independent signals close that gap, neither derived from git's
tracked state: a live process whose working directory is inside the worktree
(``/proc/*/cwd`` — never a ``pgrep -f`` pattern, which this project already
forbids for matching the searching process's own argv), and a minimum age
below which a history-free worktree is refused regardless of what else is
true about it.
"""

from __future__ import annotations

import logging
import os
import shlex
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NamedTuple, Protocol

from claude_code_hooks_daemon.config.models import BranchesConfig, Config
from claude_code_hooks_daemon.constants.branch_guard import JUST_STARTED_FLOOR_SECONDS
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import policy_refusal
from claude_code_hooks_daemon.core.branch_delete_decision import (
    HOLDER_TIER,
    DeleteDecision,
    Scope,
    decide_deletions,
    declared_line_holder,
    has_no_remote,
    live_heads,
    standard_refusals,
)
from claude_code_hooks_daemon.core.branch_delete_exec import delete_local_branch
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.core.branch_records import WORKTREE_CREATE_ROUTE, creator_route
from claude_code_hooks_daemon.core.conceded_removals import CONCEDED_TIER, ConcededFn
from claude_code_hooks_daemon.core.landed_top import landed_top
from claude_code_hooks_daemon.core.scratch_worktree_release import unheld_reflog_commit
from claude_code_hooks_daemon.core.worktree_naming import is_worktree_create_name
from claude_code_hooks_daemon.core.worktree_paths import WORKTREE_DIR_PATTERNS
from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    LiveHeadsFn,
    WorktreeSide,
    classify_listing,
    holds_other_side_records,
    other_side_note,
    own_record_way_out,
    read_common_git_dir,
    unique_commit_reason,
)
from claude_code_hooks_daemon.core.worktree_verdict import (
    KeepReason,
    Problem,
    WorktreeProof,
    proof_change,
    read_proof,
)
from claude_code_hooks_daemon.daemon.branch_safety import (
    DeletionReport,
    checked_out_refusal,
    delete_branches,
)
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    AGENT_BRANCH_PREFIX,
    GIT_COMMAND_ERRORS,
    GIT_TIMED_OUT,
    parse_worktree_porcelain,
    run_git,
    run_worktree_status,
    strip_branch_ref,
    worktree_remove_argv,
    worktree_status_seconds_allowed,
)
from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)


class GitResult(Protocol):
    """The three fields this module reads off a finished git command.

    Stated structurally rather than as ``subprocess.CompletedProcess`` because
    that is the true dependency: nothing here spawns a process — ``run_git``
    owns every git invocation in the daemon (Plan 00246) — and importing
    ``subprocess`` merely to name a return type would advertise a capability
    this module does not have, to readers and to the security scanner alike.
    """

    returncode: int
    stdout: str
    stderr: str


#: Stands in for a count git could not supply. NEGATIVE on purpose: every
#: refusal rule below tests `!= 0`, so a collection failure can never be read
#: as "nothing to lose" no matter which rule sees it first.
UNKNOWN_COUNT = -1

_REMOTES_PREFIX: Final[str] = "refs/remotes/"

#: `git status --porcelain` prefixes each path with two status characters and a
#: space (`A  path`, `?? path`).
_STATUS_PREFIX_WIDTH = 3

#: The porcelain code for a path git knows nothing about. ONLY this code is a
#: candidate for the generated-output filter below (Plan 00380): `git
#: check-ignore` answers about a PATH and cannot see that the same path is
#: tracked-and-modified inside the worktree, so allowing any other code would
#: let a real modification to an ignorable path be discarded silently.
_UNTRACKED_STATUS_CODE = "??"

RunGit = Callable[..., GitResult]

#: pid -> resolved cwd, for every process this user can introspect.
ProcessCwds = Mapping[int, Path]
ProcessCwdsFn = Callable[[], ProcessCwds]
#: Seconds since a worktree was created, or None when that could not be
#: determined (a collection failure, never read as "old enough").
WorktreeAgeFn = Callable[[Path], "float | None"]

#: Below this, a history-free worktree is exactly as consistent with "just
#: created, about to be worked in" as with "finished seconds after being
#: created" — every check above sees identical state for both, so age is what
#: tells them apart. Generous on purpose: the cost of waiting longer to reap a
#: genuinely finished worktree is disk; the cost of guessing wrong the other
#: way is unrecoverable work (Plan 00372).
MINIMUM_AGE_SECONDS = JUST_STARTED_FLOOR_SECONDS
#: Characters of a commit id a refusal prints.
_SHORT_SHA: Final[int] = 12

#: Read once per collection run, not once per worktree — see
#: `default_process_cwds`.
_PROC_ROOT = Path("/proc")


def default_process_cwds() -> ProcessCwds:
    """pid -> resolved cwd, read from `/proc/<pid>/cwd`.

    Named without a leading underscore, unlike this module's other private
    helpers: `cmd_worktree_reap` needs to reference the SAME default a caller
    would get by omitting `process_cwds_fn` entirely, to resolve its own
    Optional CLI-testability parameter — exactly how `run_git` already serves
    that role for `run_fn`.

    The only route to "who is sitting in this directory right now" that does
    not depend on the command a process was launched with — unlike a
    `pgrep -f` pattern match, a symlink read cannot be fooled by argv text and
    cannot match the reader's own search string (this project already forbids
    exactly that self-match failure mode for process probes). Silently skips
    a pid this process cannot introspect — permission, or the process exited
    between listing and reading — rather than failing the whole scan; a
    process this call cannot see cannot be reported as live either way.

    Returns an empty mapping when `/proc` itself is unavailable (a non-Linux
    host) rather than raising: the age gate stays a real, independent check
    on a platform without `/proc`, so losing this one signal does not turn
    into losing both.
    """
    if not _PROC_ROOT.is_dir():
        return {}
    caller_pid = os.getpid()
    cwds: dict[int, Path] = {}
    for entry in _PROC_ROOT.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == caller_pid:
            # Never let the reaper's own process count as evidence that a
            # worktree it happens to be running from inside is "live".
            continue
        try:
            cwds[pid] = (entry / "cwd").resolve(strict=True)
        except OSError:
            continue
    return cwds


def live_pids_under(path: Path, process_cwds: ProcessCwds) -> tuple[int, ...]:
    """pids from `process_cwds` whose cwd is `path` itself or inside it."""
    resolved = path.resolve()
    return tuple(
        sorted(pid for pid, cwd in process_cwds.items() if path_is_relative_to(cwd, resolved))
    )


def default_worktree_age(path: Path) -> float | None:
    """Seconds since `path` was created by `git worktree add`, or None.

    A linked worktree's `.git` is a plain pointer FILE git writes once at
    creation time and does not touch again for ordinary `status`/`add`/
    `commit` operations inside the worktree — verified live (Plan 00372: the
    file's mtime was byte-identical before and after a commit made seconds
    later) rather than assumed. That makes its mtime a cheap, accurate proxy
    for "how old is this worktree", with no extra git subprocess.

    Named without a leading underscore for the same reason as
    `default_process_cwds`: `cmd_worktree_reap` needs to reference this exact
    default to resolve its own Optional CLI-testability parameter.
    """
    try:
        created_at = (path / ".git").stat().st_mtime
    except OSError:
        return None
    return max(0.0, time.time() - created_at)


#: The tier of a detached tip whose unmerged commits hold no work of their own.
_LANDED_TOP_TIER: Final[str] = "landed-top"


@dataclass(frozen=True)
class LandedProof:
    """`delete-branch`'s proof that a branch's commits are held elsewhere (#596).

    Attributes:
        tier: The proof tier (``merged``, ...).
        detail: The engine's description of the tier, for the report.
        tip: The branch tip the proof was made at; it clears only that tip.
        targets: The refs the proof measured against, reused for the branch delete.
    """

    tier: str
    detail: str
    tip: str
    targets: tuple[str, ...]


@dataclass(frozen=True)
class CommitVerdict:
    """What the delete decision found when it did NOT prove a branch's commits landed.

    Attributes:
        reason: The one sentence that says why the commits keep the worktree; empty when a
            proof exists and a keep rule (not the commits) refuses.
        tip: The tip the decision judged. An empty reason clears the commit rules only for a
            worktree whose HEAD is that tip (#596), so a commit landing since the decision
            is not covered by it.
    """

    reason: str
    tip: str | None = None


#: The proof for a branch name, or the decision's reason when it has none, or None when the
#: decision could not be read.
LandedFn = Callable[[str], "LandedProof | CommitVerdict | None"]

#: The proof for a commit of a worktree with no branch, or None when nothing proves it.
LandedTipFn = Callable[[str], "LandedProof | None"]


def proof_base_ref(
    repo_root: Path, base_branch: str, *, remote: str, run_fn: RunGit = run_git
) -> str:
    """The ref worktrees are judged against: ``refs/remotes/<remote>/<base>`` when it exists.

    The remote-tracking ref is what has actually landed; a local base can lag it by
    any number of commits. Nothing is fetched: with no such ref (no remote, or never
    fetched) the local branch is the base.
    """
    remote_ref = f"refs/remotes/{remote}/{base_branch}"
    probe = run_fn(repo_root, "show-ref", "--verify", "--quiet", remote_ref)
    return remote_ref if probe.returncode == 0 else base_branch


class LiveReads:
    """One read of each remote's branch tips per run: the first answer is kept, a failure too.

    A :data:`LiveHeadsFn`. Merged means an ancestor of the LIVE default, so the remote is
    asked rather than trusted from the last fetch; asking once keeps a run on one view of
    the remote and spends one network call however many worktrees it judges.
    """

    def __init__(self, repo_root: Path, *, timeout: float = Timeout.GIT_LS_REMOTE) -> None:
        self._repo_root = repo_root
        self._timeout = timeout
        self._reads: dict[str, Mapping[str, str] | None] = {}

    def __call__(self, remote: str) -> Mapping[str, str] | None:
        """``remote``'s branch tips now, or None when it cannot be read."""
        if remote not in self._reads:
            self._reads[remote] = live_heads(self._repo_root, remote, timeout=self._timeout)
        return self._reads[remote]

    @property
    def unread(self) -> bool:
        """True when any remote asked about could not be read."""
        return bool(self.unread_remotes)

    @property
    def unread_remotes(self) -> tuple[str, ...]:
        """The names of the remotes asked about that could not be read, sorted."""
        return tuple(sorted(name for name, heads in self._reads.items() if heads is None))


def live_base_ref(
    repo_root: Path, base: str, live_fn: LiveHeadsFn, *, run_fn: RunGit = run_git
) -> str | None:
    """The ref worktrees are counted against: the default's LIVE tip, or None when unproven.

    A base that is not a remote-tracking ref (no remote, or never fetched) is returned
    as it is. For ``refs/remotes/<remote>/<branch>`` the answer is the commit the remote
    reports for that branch now, so a tracking ref that lags the remote, or holds a commit
    the remote dropped, proves nothing. None when the remote cannot be read, lacks the
    branch, or reports a commit this clone does not have (fetch first).
    """
    if not base.startswith(_REMOTES_PREFIX):
        return base
    remote, _, branch = base.removeprefix(_REMOTES_PREFIX).partition("/")
    heads = live_fn(remote)
    tip = None if heads is None else heads.get(branch)
    if tip is None:
        return None
    known = run_fn(repo_root, "cat-file", "-e", f"{tip}^{{commit}}")
    return tip if known.returncode == 0 else None


#: Deletes a branch and returns None, or returns the reason it was kept.
DeleteBranchFn = Callable[[Path, str], "str | None"]


def decided_branch_delete(repo_root: Path, branch: str) -> str | None:
    """Delete ``branch`` only when the one delete decision allows it; else say why not.

    The local scope: the decision reads the live default itself and keeps the branch
    when the remote cannot be read. The ledger, protected names and release lines are
    refused by the decision, and the delete is conditional on the proven tip.
    """
    branches = Config.load_or_default(Config.project_config_path(repo_root)).branches
    default = resolve_default_branch(branches, repo_root)
    if default is None:
        return "the default branch could not be determined, so nothing proves the branch merged"
    try:
        decision = decide_deletions(
            repo_root,
            branches,
            default,
            [branch],
            scope=Scope.LOCAL,
            refusals=standard_refusals(repo_root, remote=branches.remote),
        ).get(branch)
    except GIT_COMMAND_ERRORS as exc:
        return f"the delete decision failed ({exc})"
    if decision is None or not decision.allowed or decision.tip is None:
        return (decision.refusal if decision else None) or "the delete decision refused it"
    return delete_local_branch(repo_root, branch, decision.tip)


def default_of_targets(targets: Sequence[str], remote: str) -> str:
    """The default branch name a proof's targets end in (the last target, without its remote)."""
    return targets[-1].removeprefix(f"refs/remotes/{remote}/")


def _warn_remote_unread(remote: str, subject: str) -> None:
    """Log that ``subject`` is unproven because ``remote`` could not be read live."""
    logger.warning(
        "worktree-reap: the remote %s could not be read live, so %s is unproven "
        "and its worktree is kept",
        remote,
        subject,
    )


def _merged_below_the_top(repo_root: Path, tip: str, base: str) -> LandedProof | None:
    """The proof for a detached ``tip`` that has no work of its own above merged work.

    Empty commits, as the branch delete decision reads them (GitHub #1174), and a clean
    merge of merged commits (#887).
    """
    top = landed_top(repo_root, tip, base, merges=True)
    if top is None:
        return None
    return LandedProof(tier=_LANDED_TOP_TIER, detail=top.words(), tip=tip, targets=(base,))


def landed_tip_proof_fn(
    repo_root: Path,
    targets: Sequence[str],
    *,
    config: BranchesConfig | None = None,
    live_heads_fn: LiveHeadsFn | None = None,
) -> LandedTipFn:
    """A :data:`LandedTipFn`: a branchless commit held by a pushed, declared integration line.

    A detached worktree has no branch for the delete decision to judge, so its commit is
    proven the way a checked-out branch is (owner ruling Q33): a live, up-to-date remote
    branch matching ``branches.integration_lines`` contains it. The remote is read through
    ``live_heads_fn``; one that cannot be read, or a git failure, proves nothing (logged).

    Raises:
        ValueError: ``targets`` is empty.
    """
    if not targets:
        raise ValueError("landed_tip_proof_fn needs at least one target ref")
    branches = config or Config.load_or_default(Config.project_config_path(repo_root)).branches
    read_live = live_heads_fn if live_heads_fn is not None else LiveReads(repo_root)

    def landed(tip: str) -> LandedProof | None:
        live = read_live(branches.remote)
        if live is None:
            _warn_remote_unread(branches.remote, f"commit {tip}")
            return None
        try:
            holder = declared_line_holder(repo_root, branches, tip, live)
            if holder is None:
                top = empty_top_run(repo_root, tip, targets[0])
                if top is not None and top.dropped:
                    holder = declared_line_holder(repo_root, branches, top.effective_tip, live)
        except GIT_COMMAND_ERRORS as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    f"worktree-reap: the declared-line holder search for {tip} failed, so it "
                    "stays unproven and the worktree is kept"
                ),
            )
            return None
        if holder is None:
            return None
        return LandedProof(
            tier=HOLDER_TIER,
            detail=f"held by the live remote branch {holder}",
            tip=tip,
            targets=tuple(targets),
        )

    return landed


def landed_proof_fn(
    repo_root: Path,
    targets: Sequence[str],
    *,
    config: BranchesConfig | None = None,
    live_heads_fn: LiveHeadsFn | None = None,
) -> LandedFn:
    """A :data:`LandedFn` asking the one branch delete decision (:mod:`branch_delete_decision`).

    The last target is the default branch. The remote is read once through
    ``live_heads_fn`` (a :class:`LiveReads` of this repository by default) and the map is
    handed to every decision, so however many branches are asked it is one listing; a remote
    that cannot be read leaves every branch unproven. A protected, exempt, release or
    active-wip branch, and one whose ledger cannot be read, are unproven. The reaper
    deletes no remote ref.
    Any git failure is no proof (fails closed), logged with the branch it was for.

    Raises:
        ValueError: ``targets`` is empty.
    """
    if not targets:
        raise ValueError("landed_proof_fn needs at least one target ref")
    branches = config or Config.load_or_default(Config.project_config_path(repo_root)).branches
    default = default_of_targets(targets, branches.remote)
    refusals = standard_refusals(repo_root, remote=branches.remote)
    read_live = live_heads_fn if live_heads_fn is not None else LiveReads(repo_root)

    def landed(branch: str) -> LandedProof | CommitVerdict | None:
        decision: DeleteDecision | None = None
        # A repository with no remote has no live default to read: the decision then
        # proves against the local default itself.
        local_only = has_no_remote(repo_root)
        live = None if local_only else read_live(branches.remote)
        if live is None and not local_only:
            _warn_remote_unread(branches.remote, branch)
            return None
        try:
            decision = decide_deletions(
                repo_root,
                branches,
                default,
                [branch],
                scope=Scope.LOCAL,
                live_tips=live,
                refusals=refusals,
            ).get(branch)
        except GIT_COMMAND_ERRORS as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    f"worktree-reap: the delete decision for {branch} failed, so it stays "
                    "unproven and the worktree is kept; an unread proof never clears a reap"
                ),
            )
        if decision is None:
            return None
        if decision.proof_blocked:
            return CommitVerdict("", tip=decision.tip)
        if not decision.allowed:
            reason = describe_unproven(repo_root, decision)
            return CommitVerdict(reason) if reason else None
        if decision.proof is None or not decision.tip:
            return None
        return LandedProof(
            tier=decision.proof,
            detail=(
                f"an ancestor of the remote default {decision.holder}"
                if decision.proof == "default"
                else f"held by the live remote branch {decision.holder}"
            ),
            tip=decision.tip,
            targets=tuple(targets),
        )

    return landed


#: The most remaining commits a keep reason lists before it says how many more there are.
REMAINING_LISTED: Final[int] = 5


def describe_unproven(repo_root: Path, decision: DeleteDecision) -> str:
    """The keep reason for a branch the decision did not prove: held elsewhere, or what remains.

    Empty when the decision carries neither (the caller then falls back to its own counts).
    """
    if decision.held_by:
        return decision.refusal or ""
    if not decision.remaining:
        return ""
    lines = []
    for sha in decision.remaining[:REMAINING_LISTED]:
        done = run_git(repo_root, "log", "-1", "--format=%h %s", sha)
        lines.append(done.stdout.strip() if done.returncode == 0 else sha[:_SHORT_SHA])
    more = len(decision.remaining) - len(lines)
    tail = f" (and {more} more)" if more > 0 else ""
    return (
        f"{len(decision.remaining)} commit(s) remain on {decision.name} that the delete "
        f"decision found on neither the default nor a live holder: {'; '.join(lines)}{tail}"
    )


@dataclass(frozen=True)
class WorktreeState:
    """What a collector observed about one worktree.

    Deliberately plain data, so the decision is testable without a git
    repository and the git-running half can be exercised separately.

    Attributes:
        name: The worktree's directory name, used in the refusal message.
        path: Where git says the worktree is. Carried rather than rebuilt from
            `name`: BOTH `.claude/worktrees/` and `untracked/worktrees/` are
            sanctioned roots (`core.worktree_paths.WORKTREE_DIR_PATTERNS`), so
            a caller reconstructing the path has to pick one and is wrong about
            the other half of them.
        branch: The branch the worktree has checked out, bare, or None when it
            is detached. Also carried rather than assumed equal to `name`: git
            names the directory and the branch separately and nothing keeps
            them in step, so acting on `name` can address an unrelated branch.
        uncommitted_paths: Paths `git status --porcelain` reports — staged,
            unstaged or untracked, all treated alike.
        commits_ahead_of_base: `git rev-list --count <base>..HEAD`.
        unlanded_patches: `git cherry <base> HEAD` lines marked `+`. Recorded
            because it is the far more accurate signal of real divergence, but
            it is NOT trusted to clear a worktree on its own — see the module
            docstring.
        live_process_pids: pids of processes whose cwd is this worktree's path
            or somewhere inside it, sorted. Empty means none were found — NOT
            "unknown", since `/proc` being unavailable already collapses to an
            empty mapping upstream (Plan 00372).
        age_seconds: Seconds since the worktree was created, or `None` when
            that could not be determined — never read as "old enough" (Plan
            00372, same UNKNOWN-is-not-safe rule as the counts above).
        side: Which side of a shared checkout made it (Plan 00646). Anything but
            ``live`` is never reapable from here: its path only looks missing,
            and the other side holds the work. The git-derived fields of such a
            state are placeholders; nothing reads them.
    """

    name: str
    path: Path
    branch: str | None
    uncommitted_paths: tuple[str, ...]
    commits_ahead_of_base: int
    unlanded_patches: int
    live_process_pids: tuple[int, ...]
    age_seconds: float | None
    #: ``git rev-parse HEAD`` when the state was read (None when git could not say). A
    #: removal's proof must be at this tip: a commit landing after the read is not
    #: something the verdict judged.
    tip: str | None = None
    side: WorktreeSide = WorktreeSide.LIVE
    #: `delete-branch`'s proof for the branch, read only when commits are ahead.
    landed: LandedProof | None = None
    #: The delete decision's words when it did not prove the branch (see :class:`CommitVerdict`).
    commit_verdict: CommitVerdict | None = None
    #: For a detached worktree, the newest commit only its HEAD reflog holds (#677): ""
    #: when none, None when the reflog could not be read. Read only when detached.
    reflog_unheld: str | None = ""
    #: True when the default's live tip could not be read (the remote was unreadable, or
    #: reports a commit this clone lacks): the counts are then unknown and nothing is proven.
    base_unread: bool = False
    #: The ref the counts were judged against (#832): the last check before a removal
    #: compares commits by patch against the same one. None when it was not read.
    judged_base: str | None = None

    def verdict_in_force(self) -> CommitVerdict | None:
        """The commit verdict, unless it is a keep-rule one judged at some other tip.

        A verdict with no reason says the commits ARE proven and a keep rule refuses; that
        only holds for the tip the decision judged. Any other tip is read from the counts.
        """
        verdict = self.commit_verdict
        if (
            verdict is not None
            and not verdict.reason
            and (self.tip is None or verdict.tip != self.tip)
        ):
            return None
        return verdict

    def landed_at_tip(self) -> bool:
        """Whether :attr:`landed` proves the tip this state was read at, with counts read."""
        return (
            self.landed is not None
            and self.tip is not None
            and self.landed.tip == self.tip
            and self.commits_ahead_of_base >= 0
            and self.unlanded_patches >= 0
        )


def reap_problems(state: WorktreeState) -> tuple[Problem, ...]:
    """Every reason this worktree must be kept, each with its :class:`KeepReason`.

    Every applicable problem is reported, not just the first: a caller that
    fixed one and re-ran to discover the next would spend a cycle per problem.
    """
    problems: list[Problem] = []

    if state.uncommitted_paths:
        listed = ", ".join(state.uncommitted_paths)
        problems.append(
            Problem(
                KeepReason.DIRTY, f"{len(state.uncommitted_paths)} uncommitted path(s): {listed}"
            )
        )

    # A negative count cannot come from git; it means the collector failed and
    # substituted a sentinel. Reading that as "zero commits ahead" would turn a
    # collection failure into a deletion.
    # A delete-branch proof for this exact tip clears both commit rules (#596).
    proven = state.landed_at_tip()
    verdict = state.verdict_in_force()
    if state.base_unread:
        problems.append(
            Problem(
                KeepReason.UNMERGED,
                "the remote default could not be read live (remote unread), so nothing "
                "proves its commits are merged",
            )
        )
    elif verdict is not None and not proven:
        # The delete decision's own words: one problem, not two raw counts.
        if verdict.reason:
            problems.append(Problem(KeepReason.UNMERGED, verdict.reason))
    elif state.commits_ahead_of_base != 0 and not proven:
        problems.append(
            Problem(
                KeepReason.UNMERGED,
                f"{state.commits_ahead_of_base} commit(s) not on the base branch, and "
                "the tip is not proven merged (not an ancestor of the remote default or of "
                "a live, up-to-date remote holder)",
            )
        )

    if state.unlanded_patches != 0 and not proven and not state.base_unread and verdict is None:
        problems.append(
            Problem(
                KeepReason.UNMERGED,
                f"{state.unlanded_patches} patch(es) git cherry cannot find on the base",
            )
        )

    # #677: removing the worktree deletes its HEAD reflog, so a commit only the reflog
    # holds would go with it, whatever <base>..HEAD says.
    if state.reflog_unheld is None:
        problems.append(
            Problem(
                KeepReason.UNMERGED,
                "its HEAD reflog could not be read, so it is not proven that removing it "
                "loses no commit",
            )
        )
    elif state.reflog_unheld:
        sha = state.reflog_unheld[:_SHORT_SHA]
        problems.append(
            Problem(
                KeepReason.UNMERGED,
                f"commit {sha} is held only by its HEAD reflog, which is deleted with the "
                f"worktree: run `git branch <name> {sha}` in it so a ref holds it (the branch "
                "guard admits that as a rescue, whatever the pools hold), or remove it with "
                f"`{whole_reap_command(state.path.name)}`, which keeps the commit for 14 days",
            )
        )

    if state.live_process_pids:
        pids = ", ".join(str(pid) for pid in state.live_process_pids)
        noun = "pid" if len(state.live_process_pids) == 1 else "pids"
        problems.append(
            Problem(
                KeepReason.LIVE_PROCESS,
                f"a live process has its working directory inside it ({noun} {pids})",
            )
        )

    # None means the collector could not determine an age — treated the same
    # as "too young", not as "old enough", for the same reason a negative
    # count above is never read as "nothing to lose".
    if state.age_seconds is None:
        problems.append(Problem(KeepReason.YOUNG, "its creation time could not be determined"))
    elif state.age_seconds < MINIMUM_AGE_SECONDS:
        problems.append(
            Problem(
                KeepReason.YOUNG,
                f"created {int(state.age_seconds)}s ago, under the {MINIMUM_AGE_SECONDS}s "
                "minimum age a worktree with no history of its own needs before it "
                "can be told apart from one that just started",
            )
        )
    return tuple(problems)


#: The most paths one `rm` removes in the route below.
RM_PATH_LIMIT = 150

#: The agent route for a worktree whose leftovers or commits are the reason it is kept.
_CLEAR_ROUTE_ADVICE = (
    "Inspect the listed paths. Land anything worth keeping: commit it on the worktree's "
    "branch, push, and merge. Remove leftovers that are only agent logs, caches or "
    f"generated output with `rm` in a separate command (at most {RM_PATH_LIMIT} paths per "
    "`rm`), then run a plain `git worktree remove <path>`: it is allowed only when nothing "
    "would be lost, and R-GIT-WORKTREE-REMOVE-FORCE names any path, or any commit only the "
    "worktree's reflog holds, that still blocks it."
)

#: The agent action for each KEEP reason the clear route does not cover, in print order.
_REASON_ACTIONS: dict[KeepReason, str] = {
    KeepReason.UNMERGED: (
        "Commits not proven merged: push the branch and merge it (its pull request) so the "
        "tip is an ancestor of the remote default, then re-run. If the remote default could "
        "not be read, check the remote is reachable with `git ls-remote` and re-run."
    ),
    KeepReason.LIVE_PROCESS: (
        "A live process is inside it: stop it, or wait for it to exit, then re-run."
    ),
    KeepReason.YOUNG: (
        "It is too new to tell apart from one that just started: re-run once the minimum "
        "age has passed."
    ),
}

#: The reasons whose action is the clear route.
_CLEAR_ROUTE_REASONS: frozenset[KeepReason] = frozenset({KeepReason.DIRTY})

_REFUSAL_ADVICE = (
    "The work is accounted for when "
    "`git log --oneline <base>..<branch>` is empty AND every path listed "
    "above is generated output or a change already on the base. This command "
    "accepts the one proof `delete-branch` accepts (the tip is an ancestor of the "
    "remote default, or of a live, up-to-date remote holder); a rebased or "
    "cherry-picked commit is not that, and looks exactly like one that did not "
    "land, so it will not decide that for you."
)


def _advice_for(problems: Sequence[Problem]) -> str:
    """The agent action for each reason present, then the accounting rule."""
    reasons = {problem.reason for problem in problems}
    parts: list[str] = []
    if reasons & _CLEAR_ROUTE_REASONS:
        parts.append(_CLEAR_ROUTE_ADVICE)
    parts.extend(text for reason, text in _REASON_ACTIONS.items() if reason in reasons)
    parts.append(_REFUSAL_ADVICE)
    return ". " + " ".join(parts)


def problems_text(state: WorktreeState, problems: Sequence[Problem]) -> str:
    """The refusal text for ``problems`` of ``state`` (what ``reap_refusal_reason`` returns)."""
    return (
        f"{state.name} is not safe to reap: "
        + "; ".join(problem.text for problem in problems)
        + _advice_for(problems)
    )


def reap_refusal_reason(state: WorktreeState) -> str | None:
    """Why this worktree must be kept, or ``None`` when it is safe to remove.

    The side is read first: a worktree the other side of a shared checkout made is
    never reaped from here, whatever its placeholder counts say.
    """
    note = other_side_note(state.side, state.path)
    if note is not None:
        return (
            f"{state.name} is not reaped from this side: {note}. A worktree made on the "
            "other side of a checkout shared between a container and its host looks "
            "missing from here and is not stale; reaping or pruning it would delete "
            "work the other side may still be using."
        )
    problems = reap_problems(state)
    return problems_text(state, problems) if problems else None


def is_reapable(state: WorktreeState) -> bool:
    return reap_refusal_reason(state) is None


@dataclass(frozen=True)
class _WorktreeEntry:
    """One `git worktree list --porcelain` record, as far as this module reads it."""

    path: Path
    branch: str | None
    side: WorktreeSide


def _worktree_entries(
    classified: tuple[ClassifiedWorktree, ...], repo_root: Path
) -> list[_WorktreeEntry]:
    """The agent worktrees among the classified `git worktree list` records.

    The main checkout appears in that listing too and must never become a reap
    candidate, so records are kept only when their path sits under one of the
    sanctioned worktree directories — the same tuple the path-classifying
    helpers use. A ``foreign-side`` record is matched at the path it has on THIS
    side, since its recorded path is under the other side's root.

    The path and the branch are both taken from the listing rather than derived
    from the directory name afterwards. Git already answered both questions
    here; re-deriving either is a guess, and each has a wrong answer available
    (the other sanctioned root, and a same-named branch that is not this
    worktree's).
    """
    entries: list[_WorktreeEntry] = []
    # The shared parser attaches each branch line to ITS record, so the main
    # checkout's `refs/heads/main` cannot land on a neighbouring agent worktree.
    for item in classified:
        where = item.local_path or item.record.path
        relative = str(where)[len(str(repo_root)) :].lstrip("/")
        if any(relative.startswith(pattern) for pattern in WORKTREE_DIR_PATTERNS):
            entries.append(
                _WorktreeEntry(path=item.record.path, branch=item.record.branch, side=item.side)
            )
    return entries


def _classify_listing_output(
    repo_root: Path, listing: GitResult, run_fn: RunGit
) -> tuple[ClassifiedWorktree, ...] | None:
    """Classify a successful listing; None when git cannot name the common git dir."""
    common = read_common_git_dir(repo_root, run_fn)
    if common is None:
        return None
    return classify_listing(parse_worktree_porcelain(listing.stdout), common)


def _bare_prune_is_safe(repo_root: Path, run_fn: RunGit) -> bool:
    """Whether a bare ``git worktree prune`` can only drop records this side owns.

    False when any record is ``foreign-side`` or ``unverifiable``, and also when
    git cannot say: an unanswerable question never licenses a prune.
    """
    listing = run_fn(repo_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return False
    classified = _classify_listing_output(repo_root, listing, run_fn)
    return classified is not None and not holds_other_side_records(classified)


def _count(result: GitResult) -> int:
    """A git count, or :data:`UNKNOWN_COUNT` when git could not supply one.

    Covers both failure shapes: a non-zero exit, and a zero exit whose output
    is not an integer. Neither is treated as absence of divergence — that would
    turn a collection failure into a deletion.
    """
    if result.returncode != 0:
        return UNKNOWN_COUNT
    try:
        return int(result.stdout.strip())
    except ValueError:
        return UNKNOWN_COUNT


def _unlanded(result: GitResult) -> int:
    """`git cherry` lines marked `+`, or :data:`UNKNOWN_COUNT` on failure.

    `-` means git found an equivalent patch already on the base.
    """
    if result.returncode != 0:
        return UNKNOWN_COUNT
    return sum(1 for line in result.stdout.splitlines() if line.startswith("+"))


def _ignored_in_main(
    repo_root: Path,
    paths: tuple[str, ...],
    run_fn: RunGit,
) -> frozenset[str]:
    """Which of ``paths`` the MAIN checkout's ignore rules would exclude.

    Asked of ``repo_root`` rather than the worktree on purpose. A worktree's
    ``.gitignore`` is whatever its pinned commit carried, so a generated path
    added to the ignore list afterwards is invisible there — which is precisely
    how four worktrees came to be held by the daemon's own report file. Main is
    the current authority on what counts as generated.

    An empty set on failure, so an unanswerable question can never widen what
    gets reaped — the same doctrine as :data:`UNKNOWN_COUNT`.
    """
    if not paths:
        return frozenset()
    result = run_fn(repo_root, "check-ignore", *paths)
    if result.returncode != 0:
        # Exit 1 legitimately means "none of them", and any other failure means
        # "no answer". Both land here, and both correctly drop nothing.
        return frozenset()
    return frozenset(line for line in result.stdout.splitlines() if line)


def _work_paths(
    status: GitResult, repo_root: Path, run_fn: RunGit, allowed_seconds: float
) -> tuple[str, ...]:
    """Uncommitted paths that could be work, generated output excluded.

    An unreadable status is not an empty one, so it becomes a sentinel that
    keeps the refusal explicit and names why. The sentinel is a MESSAGE, not a
    path, so it is never handed to ``git check-ignore``.
    """
    if status.returncode == GIT_TIMED_OUT:
        return (
            f"<git status timed out after {allowed_seconds:g} s, so the "
            "worktree could not be checked: run `git status --porcelain` in it and retry>",
        )
    if status.returncode != 0:
        return ("<git status failed, so the worktree could not be checked>",)

    entries = [
        (line[:2], line[_STATUS_PREFIX_WIDTH:]) for line in status.stdout.splitlines() if line
    ]
    untracked = tuple(path for code, path in entries if code == _UNTRACKED_STATUS_CODE)
    generated = _ignored_in_main(repo_root, untracked, run_fn)
    return tuple(
        path for code, path in entries if not (code == _UNTRACKED_STATUS_CODE and path in generated)
    )


def collect_worktree_states(
    repo_root: Path,
    base_branch: str,
    *,
    run_fn: RunGit = run_git,
    process_cwds_fn: ProcessCwdsFn = default_process_cwds,
    age_fn: WorktreeAgeFn = default_worktree_age,
    landed_fn: LandedFn | None = None,
    landed_tip_fn: LandedTipFn | None = None,
    live_heads_fn: LiveHeadsFn | None = None,
    conceded_fn: ConcededFn | None = None,
    only: Collection[str] = (),
) -> tuple[WorktreeState, ...]:
    """Read each agent worktree's state from git, `/proc` and the filesystem.

    ``only`` limits the run to worktrees whose directory name or branch is in it (empty
    means all); any other worktree is skipped before a single git read or proof is made
    for it (#943). Choosing among the kept ones stays with the caller.

    ``landed_fn`` (see :func:`landed_proof_fn`) is asked only for a branch with
    commits ahead of the base or patches git cherry cannot find; None asks nothing.
    ``landed_tip_fn`` (see :func:`landed_tip_proof_fn`) is asked the same of a detached
    worktree, by its commit, since it has no branch to ask about.

    ``conceded_fn`` (see :func:`conceded_removals.conceded_removal_fn`, #696) is asked
    last, of a tip nothing else proved: a recorded no-value removal whose judged tip
    covers it is a :data:`CONCEDED_TIER` proof. A keep rule the delete decision applied
    to proven commits is never overridden. The newest commit only a detached worktree's
    reflog holds is asked the same; the check before the removal asks every one.

    A ``base_branch`` that is a remote-tracking ref is replaced, for the counts and
    ``git cherry``, by the commit the remote reports for that branch NOW
    (:func:`live_base_ref`, one read through ``live_heads_fn``): the ref as last fetched
    may hold a commit the remote has dropped. When that live tip cannot be had the counts
    are :data:`UNKNOWN_COUNT` and ``base_unread`` is set: nothing is proven.

    Read-only: this asks questions and removes nothing. Pair it with
    :func:`is_reapable` to decide, and leave acting to an explicit caller.

    Returns an empty tuple when the listing itself cannot be read — with no
    listing there are no candidates, which is the safe answer rather than a
    guess.
    """
    listing = run_fn(repo_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return ()
    # Classified ONCE for the whole run, not once per record.
    classified = _classify_listing_output(repo_root, listing, run_fn)
    if classified is None:
        return ()

    # One /proc scan serves every worktree in this run, not one per worktree.
    process_cwds = process_cwds_fn()

    entries = tuple(
        entry
        for entry in _worktree_entries(classified, repo_root)
        if not only or entry.path.name in only or entry.branch in only
    )
    judged_base: str | None = base_branch
    if any(entry.side is WorktreeSide.LIVE for entry in entries):
        judged_base = live_base_ref(
            repo_root,
            base_branch,
            live_heads_fn if live_heads_fn is not None else LiveReads(repo_root),
            run_fn=run_fn,
        )

    states = []
    for entry in entries:
        path = entry.path
        if entry.side is not WorktreeSide.LIVE:
            # Its path only looks missing from here. No git call is made at it, and
            # the placeholders below are never read: the side alone refuses the reap.
            states.append(
                WorktreeState(
                    name=path.name,
                    path=path,
                    branch=entry.branch,
                    uncommitted_paths=(),
                    commits_ahead_of_base=UNKNOWN_COUNT,
                    unlanded_patches=UNKNOWN_COUNT,
                    live_process_pids=(),
                    age_seconds=None,
                    side=entry.side,
                )
            )
            continue
        # The tip first: a commit landing during the reads below then shows as a later tip.
        head = run_fn(path, "rev-parse", "HEAD")
        allowed = worktree_status_seconds_allowed()
        status = run_worktree_status(run_fn, path)
        uncommitted = _work_paths(status, repo_root, run_fn, allowed)
        if judged_base is None:
            ahead = unlanded = UNKNOWN_COUNT
        else:
            ahead = _count(run_fn(path, "rev-list", "--count", f"{judged_base}..HEAD"))
            unlanded = _unlanded(run_fn(path, "cherry", judged_base, "HEAD"))
        diverged = ahead != 0 or unlanded != 0
        tip = head.stdout.strip() if head.returncode == 0 and head.stdout.strip() else None
        landed: LandedProof | None = None
        verdict: CommitVerdict | None = None
        if diverged and judged_base is not None:
            if entry.branch is not None and landed_fn is not None:
                answer = landed_fn(entry.branch)
                if isinstance(answer, CommitVerdict):
                    verdict = answer
                else:
                    landed = answer
            elif entry.branch is None and landed_tip_fn is not None and tip is not None:
                landed = _merged_below_the_top(repo_root, tip, judged_base) or landed_tip_fn(tip)
        if (
            diverged
            and conceded_fn is not None
            and tip is not None
            and landed is None
            and (verdict is None or verdict.reason)
        ):
            conceded = conceded_fn(tip, entry.branch)
            if conceded is not None:
                landed = LandedProof(
                    tier=CONCEDED_TIER, detail=conceded.describe(), tip=tip, targets=()
                )
                verdict = None
        reflog_unheld = (
            unheld_reflog_commit(
                lambda *argv, at=path: run_fn(at, *argv),
                landed_on=[judged_base] if judged_base is not None else [],
            )
            if entry.branch is None
            else ""
        )
        if reflog_unheld and conceded_fn is not None and conceded_fn(reflog_unheld, None):
            reflog_unheld = ""
        states.append(
            WorktreeState(
                name=path.name,
                path=path,
                branch=entry.branch,
                uncommitted_paths=uncommitted,
                commits_ahead_of_base=ahead,
                unlanded_patches=unlanded,
                live_process_pids=live_pids_under(path, process_cwds),
                age_seconds=age_fn(path),
                tip=tip,
                # Two checks cover each other: --all counts this worktree's own HEAD as a
                # holder, so a reflog-only commit below it reads as held, but <base>..HEAD
                # (ahead) still sees it; the reflog check catches what HEAD has left.
                reflog_unheld=reflog_unheld,
                landed=landed,
                commit_verdict=verdict,
                base_unread=judged_base is None,
                judged_base=judged_base,
            )
        )
    return tuple(states)


@dataclass(frozen=True)
class ReapOutcome:
    """What happened to one worktree, in terms a report can print directly."""

    name: str
    removed: bool
    branch_removed: bool
    detail: str
    #: True when the last blockers read kept the worktree: a keep, not a failure.
    blocked: bool = False


#: Paths a removal of the worktree at the given path would lose; empty when none.
BlockersFn = Callable[[Path], Sequence[str]]


def reap_worktree(
    repo_root: Path,
    state: WorktreeState,
    *,
    blockers_fn: BlockersFn,
    run_fn: RunGit = run_git,
    dry_run: bool = False,
    proof: WorktreeProof | None = None,
    delete_branch_fn: DeleteBranchFn | None = None,
    live_heads_fn: LiveHeadsFn | None = None,
    branches: BranchesConfig | None = None,
    conceded_fn: ConcededFn | None = None,
) -> ReapOutcome:
    """Remove one worktree and its branch, if the predicate cleared it.

    ``branches`` is the configuration a run already read; without it the project's is
    loaded when a landed branch is deleted.

    ``conceded_fn`` (#696) lets the last check before the removal count a commit a
    recorded no-value removal covers (same branch, or any for a detached worktree) as
    held. A worktree cleared only by such a removal keeps its branch: the removal
    recorded is of the branch as it was judged, and the branch is left to its own route.

    A remote-tracking ref holds a commit only while it equals its remote's live tip
    (``live_heads_fn``, a fresh :class:`LiveReads` by default; a run passes its own so
    the remote is read once). A commit only a stale ref holds keeps the worktree.

    ``delete_branch_fn`` deletes the branch of a worktree with no landed proof and
    returns None, or the reason it was kept; the default is
    :func:`decided_branch_delete`, the one delete decision.

    **Git is asked to disagree, twice.** ``git worktree remove`` runs WITHOUT
    ``--force``, so git refuses a worktree carrying modified or untracked
    files. A branch is proven only as an ancestor of the live default and is deleted
    by a conditional ``update-ref`` on the proven tip, so a branch that moved is
    kept. If :func:`is_reapable` were ever wrong, two
    independent checks still stand between it and lost work — a reap path whose
    only safety is the predicate has a single bug between it and a deletion.
    (``-D`` is a blocked operation in this project for the same reason.)

    A git refusal is REPORTED, never retried with force. That is the whole
    value of asking.

    Git's refusal does not cover IGNORED files: a plain remove deletes them.
    ``blockers_fn`` (required, so no caller can skip it) is therefore read as
    the last step before the removal; any path it names keeps the worktree,
    with ``blocked`` set. The gap between that read and git's delete remains.

    The removal runs under ``Timeout.GIT_WORKTREE_REMOVE``, not ``run_git``'s
    metadata default: it deletes the whole tree. If even that is exceeded, the
    outcome says the removal was interrupted and may be partial, and names the
    recovery (``git worktree prune``, then ``git branch -d``) rather than
    retrying or forcing.

    Both the worktree and the branch are addressed with what the collector read
    out of git, never with anything rebuilt from the directory name — see
    :class:`WorktreeState`.

    With a ``proof`` (Plan 00646 Task 2.2) the tip, status and untracked set are read
    again right after the blockers, and any change keeps the worktree (``blocked``);
    a removal's detail names the proof it rested on.
    """
    refusal = reap_refusal_reason(state)
    if refusal is not None:
        return ReapOutcome(state.name, removed=False, branch_removed=False, detail=refusal)

    if dry_run:
        return ReapOutcome(
            state.name,
            removed=False,
            branch_removed=False,
            detail=(
                f"would remove {state.path} and its branch {state.branch}"
                if state.branch is not None
                else f"would remove {state.path}, which has no branch attached"
            ),
        )

    removal_budget = scaled_timeout(Timeout.GIT_WORKTREE_REMOVE, Timeout.GIT_WORKTREE_REMOVE_MAX)
    # Plan 00627 finding 4: a plain remove deletes ignored files, which git's
    # refusal does not cover, so a file written since the caller's check would
    # go unarchived. Read last; this narrows that window and cannot close it.
    blockers = tuple(blockers_fn(state.path))
    if blockers:
        return ReapOutcome(
            state.name,
            removed=False,
            branch_removed=False,
            detail=f"{state.name}: a removal would now lose {', '.join(blockers)}",
            blocked=True,
        )
    if proof is not None:
        moved = proof_change(proof, read_proof(state.path, run_fn=run_fn))
        if moved is not None:
            return ReapOutcome(
                state.name,
                removed=False,
                branch_removed=False,
                detail=(
                    f"{state.name}: the proof ({proof.describe()}) changed before the "
                    f"removal: {moved}"
                ),
                blocked=True,
            )
    # The removal deletes the worktree's own HEAD, reflog and per-worktree refs, so a
    # commit only they hold is read last, the way a prune reads it, and keeps it.
    read_live = live_heads_fn if live_heads_fn is not None else LiveReads(repo_root)
    unique = unique_commit_reason(
        repo_root,
        state.path,
        timeout=removal_budget,
        live_heads_fn=read_live,
        landed_on=[state.judged_base] if state.judged_base is not None else [],
        covered_fn=(
            None if conceded_fn is None else lambda sha: conceded_fn(sha, state.branch) is not None
        ),
    )
    if unique is not None:
        return ReapOutcome(
            state.name,
            removed=False,
            branch_removed=False,
            detail=f"{state.name}: kept, {unique}{own_record_way_out(state.path, unique)}",
            blocked=True,
        )
    audit = f" (proof: {proof.describe()})" if proof is not None else ""
    removal = run_fn(repo_root, *worktree_remove_argv(state.path), timeout=removal_budget)
    if removal.returncode == GIT_TIMED_OUT:
        # git was killed part-way through deleting the tree, so what is on disk
        # is neither the worktree nor its absence. Retrying `worktree remove`
        # fails on the missing `.git`; `prune` forgets the registration instead.
        if _bare_prune_is_safe(repo_root, run_fn):
            recovery = "git worktree prune"
        else:
            # `prune` has no per-path form: with a record from the other side in
            # the list it would drop that too. Name no command rather than that one.
            recovery = (
                "no bare git worktree prune (a record here belongs to the other side or "
                "could not be verified; run `git worktree list --porcelain` and judge it "
                "from the other side)"
            )
        if state.branch is not None:
            recovery += ", then " + daemon_cli_command_for_docs(
                "delete-branch", shlex.quote(state.branch)
            )
        return ReapOutcome(
            state.name,
            removed=False,
            branch_removed=False,
            detail=(
                f"removal of {state.path} was interrupted at the "
                f"{removal_budget:.0f} s limit and may be partial: "
                f"{removal.stderr.strip()}. Recover with {recovery}"
            ),
        )
    if removal.returncode != 0:
        # git overruled the predicate. Leaving the branch alone is deliberate:
        # a branch whose worktree still exists is not clutter, it is in use.
        return ReapOutcome(
            state.name,
            removed=False,
            branch_removed=False,
            detail=f"git refused to remove {state.path}: {removal.stderr.strip()}",
        )

    if state.branch is None:
        # A detached worktree has no branch to delete, and deleting one named
        # after its directory would act on a ref the predicate never cleared.
        return ReapOutcome(
            state.name,
            removed=True,
            branch_removed=False,
            detail=f"removed {state.path}{audit}; it had no branch attached, so none was deleted",
        )

    # Task 2.3: a removed worktree that leaves its branch behind has only moved
    # the clutter from `git worktree list` to `git branch`. Addressed by the
    # BARE name, deliberately NOT `branch_ref()`: unlike the general
    # ref-resolving commands `branch_ref()` exists for (`rev-parse`, `cherry`,
    # `merge-base`), `git branch -d` resolves its argument only inside
    # `refs/heads/` and REJECTS an already-qualified `refs/heads/<name>`
    # outright — verified live (Plan 00372) after a full-ref argument here
    # made every branch delete fail with "not found", never once succeeding.
    #
    # Asked AFTER the removal, so this worktree no longer counts: any other worktree
    # still holding the branch, one `git worktree list` cannot see included, keeps it.
    held = checked_out_refusal(repo_root, state.branch, run_fn=run_fn)
    if held is not None:
        return ReapOutcome(
            state.name,
            removed=True,
            branch_removed=False,
            detail=f"removed {state.path}{audit}, but kept the branch {state.branch}: {held}",
        )
    if state.landed is not None and state.landed.tier == CONCEDED_TIER:
        return ReapOutcome(
            state.name,
            removed=True,
            branch_removed=False,
            detail=(
                f"removed {state.path}{audit}: {state.landed.detail}; kept the branch "
                f"{state.branch}, which "
                + daemon_cli_command_for_docs("delete-branch", shlex.quote(state.branch))
                + " judges on its own"
            ),
        )
    if state.landed is not None:
        return _delete_landed_branch(
            repo_root,
            state,
            state.landed,
            audit,
            (
                branches
                if branches is not None
                else Config.load_or_default(Config.project_config_path(repo_root)).branches
            ),
            read_live,
        )
    refusal = (delete_branch_fn or decided_branch_delete)(repo_root, state.branch)
    if refusal is not None:
        return ReapOutcome(
            state.name,
            removed=True,
            branch_removed=False,
            detail=(f"removed {state.path}{audit}, but kept the branch {state.branch}: {refusal}"),
        )

    return ReapOutcome(
        state.name,
        removed=True,
        branch_removed=True,
        detail=f"removed {state.path} and its branch {state.branch}{audit}",
    )


def _delete_suffix(report: DeletionReport) -> str:
    """`` (<what went>)``: a merged delete names its holder; any other tier its restore line."""
    parts = [*report.report_lines]
    if report.restore_commands:
        parts.append(f"restore: {'; '.join(report.restore_commands)}")
    return f" ({'; '.join(parts)})" if parts else ""


class LineHeldDelete(NamedTuple):
    """The delete of a branch a declared line holds: why it was kept, or the line."""

    refusal: str | None
    holder: str = ""


def delete_line_held_branch(
    repo_root: Path,
    branch: str,
    landed: LandedProof,
    branches: BranchesConfig,
    live_heads_fn: LiveHeadsFn,
) -> LineHeldDelete:
    """Delete a branch a reap judged held by a declared line, on the same reading of it.

    The worktree was cleared while it held the branch, so only a pushed, declared
    integration line could be its holder (owner ruling Q33). With the worktree gone the
    decision is asked again of the same remote reading, still restricted to those lines,
    and the delete is conditional on the tip the reap proved.
    """
    live = live_heads_fn(branches.remote)
    default = default_of_targets(landed.targets, branches.remote)
    if live is None:
        return LineHeldDelete("the remote could not be read live")
    try:
        decision = decide_deletions(
            repo_root,
            branches,
            default,
            [branch],
            scope=Scope.LOCAL,
            live_tips=live,
            refusals=standard_refusals(repo_root, remote=branches.remote),
            holder_lines=branches.integration_lines,
        ).get(branch)
    except GIT_COMMAND_ERRORS as exc:
        return LineHeldDelete(f"git failed ({exc})")
    if (
        decision is None
        or not decision.allowed
        or decision.proof != HOLDER_TIER
        or decision.tip != landed.tip
    ):
        return LineHeldDelete(
            (decision.refusal if decision else None)
            or "no pushed, declared integration line holds the tip the reap proved"
        )
    return LineHeldDelete(delete_local_branch(repo_root, branch, landed.tip), str(decision.holder))


def _delete_held_branch(
    repo_root: Path,
    state: WorktreeState,
    landed: LandedProof,
    audit: str,
    branches: BranchesConfig,
    live_heads_fn: LiveHeadsFn,
) -> ReapOutcome:
    """The outcome of a reap whose branch a declared line holds (:func:`delete_line_held_branch`)."""
    branch = state.branch or ""
    refusal, holder = delete_line_held_branch(repo_root, branch, landed, branches, live_heads_fn)
    if refusal is not None:
        return ReapOutcome(
            state.name,
            removed=True,
            branch_removed=False,
            detail=f"removed {state.path}{audit}, but kept the branch {branch}: {refusal}",
        )
    return ReapOutcome(
        state.name,
        removed=True,
        branch_removed=True,
        detail=(
            f"removed {state.path} and its branch {branch}, proven {landed.tier} "
            f"(held by {holder}){audit}; restore: git branch {branch} {landed.tip}"
        ),
    )


def _delete_landed_branch(
    repo_root: Path,
    state: WorktreeState,
    landed: LandedProof,
    audit: str,
    branches: BranchesConfig,
    live_heads_fn: LiveHeadsFn,
) -> ReapOutcome:
    """Delete a reaped worktree's branch through `delete-branch`'s engine (#596).

    ``git branch -d`` refuses a branch that is not merged into HEAD, a remote-held one
    included. The engine proves the branch again against the same targets (the content
    tier is off, so only ancestry counts) and deletes it with the flag its tier needs. A
    merged delete reports the ref that holds the branch; any other tier prints its
    restore line.
    """
    branch = state.branch or ""
    kept = f"removed {state.path}{audit}, but kept the branch {branch}"
    if landed.tier == HOLDER_TIER:
        return _delete_held_branch(repo_root, state, landed, audit, branches, live_heads_fn)
    try:
        report = delete_branches(
            repo_root,
            [branch],
            protected_ref=landed.targets[0],
            targets=landed.targets,
            content_tier=False,
        )
    except GIT_COMMAND_ERRORS as exc:
        return ReapOutcome(
            state.name, removed=True, branch_removed=False, detail=f"{kept}: git failed ({exc})"
        )
    if branch not in report.deleted:
        reasons = "; ".join(report.blockers) or "not deleted"
        return ReapOutcome(
            state.name, removed=True, branch_removed=False, detail=f"{kept}: {reasons}"
        )
    suffix = _delete_suffix(report)
    return ReapOutcome(
        state.name,
        removed=True,
        branch_removed=True,
        detail=(
            f"removed {state.path} and its branch {branch}, proven {landed.tier}{audit}{suffix}"
        ),
    )


def is_daemon_created_branch(name: str) -> bool:
    """Whether orphan pruning may consider ``name``: an agent or WorktreeCreate branch.

    Agent dispatch names ``agent-<hex>-<hex>``; WorktreeCreate ``<slug>-<8 hex>``.

    Scoped on purpose: Plans 00349 and 00048 declined a general branch-pruning
    policy, so only names the daemon or agent dispatch generate are eligible
    (Plan 00558 DESIGN.md section 8 adds the ``<slug>-<8 hex>`` names).
    """
    return name.startswith(AGENT_BRANCH_PREFIX) or is_worktree_create_name(name)


#: List with the FULL refname and strip it. `%(refname:short)` yields the
#: shortest UNAMBIGUOUS name, so a branch sharing its name with a tag comes back
#: as `heads/<name>` — a string no git command accepts, which silently breaks
#: every membership test and every `git branch -d` built from it. Plan 00254
#: reproduced the cost: a tag patch-equivalent to a protected ref got a branch
#: holding the only copy of a file force-deleted.
_BRANCH_FORMAT = "--format=%(refname)"


@dataclass(frozen=True)
class OrphanedBranch:
    """An agent or WorktreeCreate-recorded branch that no worktree points at.

    Attributes:
        name: The branch name.
        merged_into_base: Whether `git branch --merged <base>` lists it. False
            also covers "git could not tell us", because a branch we cannot
            classify must not be deleted.
    """

    name: str
    merged_into_base: bool


def _branch_names(result: GitResult) -> list[str] | None:
    """Bare branch names from a `--format=%(refname)` listing, or None on failure."""
    if result.returncode != 0:
        return None
    return [strip_branch_ref(line.strip()) for line in result.stdout.splitlines() if line.strip()]


def _attached_branches(listing: str) -> set[str]:
    """Branches that `git worktree list --porcelain` reports a worktree for."""
    return {
        record.branch for record in parse_worktree_porcelain(listing) if record.branch is not None
    }


def _prunable(repo_root: Path, name: str, base_branch: str, config: BranchesConfig) -> bool:
    """Whether orphan pruning may consider ``name``.

    The configured policy (default, integration lines, protected, exempt) always
    applies. An ``agent-*`` branch is then eligible by its name; any other branch
    only when its creator record says WorktreeCreate made it, because the
    ``<slug>-<8 hex>`` shape alone also matches ``release-20261104``.
    """
    if policy_refusal(name, config, base_branch, refuse_lines=True) is not None:
        return False
    if name.startswith(AGENT_BRANCH_PREFIX):
        return True
    try:
        return creator_route(repo_root, name) == WORKTREE_CREATE_ROUTE
    except RuntimeError:
        # An unreadable record proves nothing, and an unproven branch is kept.
        return False


def collect_orphaned_branches(
    repo_root: Path,
    base_branch: str,
    *,
    run_fn: RunGit = run_git,
    config: BranchesConfig | None = None,
) -> tuple[OrphanedBranch, ...]:
    """Agent and WorktreeCreate-recorded branches with no worktree, tagged with merge status.

    Read-only. Orphaned is defined as the agent branches git lists MINUS the
    branches a worktree points at — which is why this belongs beside the
    worktree collector rather than in a command of its own: the second set is
    exactly what `git worktree list` already had to be read for.

    Returns an empty tuple when either listing fails. Without the worktree
    listing every branch would look orphaned, and without the branch listing
    there is nothing to classify; in both cases no candidates is the safe answer
    rather than a guess.
    """
    unattached = _unattached_branches(repo_root, base_branch, run_fn)
    if unattached is None:
        return ()
    names, merged = unattached
    policy = config if config is not None else BranchesConfig()
    return tuple(
        OrphanedBranch(name=name, merged_into_base=name in merged)
        for name in names
        if is_daemon_created_branch(name) and _prunable(repo_root, name, base_branch, policy)
    )


def _unattached_branches(
    repo_root: Path, base_branch: str, run_fn: RunGit
) -> tuple[list[str], set[str]] | None:
    """``(branches no worktree points at, those merged into base)``; None on a git failure.

    An unreadable ``--merged`` listing means the merge status is UNKNOWN. Treating
    unknown as merged would turn a git failure into a deletion, so every branch is
    then reported unmerged and nothing is pruned.
    """
    listing = run_fn(repo_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return None
    listed = _branch_names(run_fn(repo_root, "branch", "--list", _BRANCH_FORMAT))
    if listed is None:
        return None
    merged_names = _branch_names(
        run_fn(repo_root, "branch", "--merged", base_branch, "--list", _BRANCH_FORMAT)
    )
    attached = _attached_branches(listing.stdout)
    names = [name for name in listed if name not in attached]
    return names, set(merged_names) if merged_names is not None else set()


def collect_skipped_merged_branches(
    repo_root: Path,
    base_branch: str,
    *,
    run_fn: RunGit = run_git,
    config: BranchesConfig | None = None,
) -> tuple[str, ...]:
    """Merged branches with no worktree that orphan pruning skips for their NAME.

    The policy names (default, integration lines, protected, exempt) are not
    skips and are left out; so is anything not merged into ``base_branch``. What
    remains is exactly what ``--reap-branches`` declines because it is not
    agent-owned (Plan 00571 Task 2.4): reported, never deleted here.
    """
    unattached = _unattached_branches(repo_root, base_branch, run_fn)
    if unattached is None:
        return ()
    names, merged = unattached
    policy = config if config is not None else BranchesConfig()
    return tuple(
        name
        for name in names
        if name in merged
        and policy_refusal(name, policy, base_branch, refuse_lines=True) is None
        and not (is_daemon_created_branch(name) and _prunable(repo_root, name, base_branch, policy))
    )


@dataclass(frozen=True)
class PruneOutcome:
    """What happened to one branch, in terms a report can print directly."""

    name: str
    deleted: bool
    detail: str
    #: A merged branch the delete was asked to remove and did not. Distinct from a
    #: dry run or an unmerged branch, which were never going to be deleted.
    kept: bool = False


def prune_branch(
    repo_root: Path,
    branch: OrphanedBranch,
    *,
    base_branch: str,
    dry_run: bool = False,
) -> PruneOutcome:
    """Delete one orphaned branch, if it is fully merged into the base.

    The delete goes through :func:`branch_safety.delete_branches`, the engine behind
    ``delete-branch``, so the two commands agree on every branch: containment is
    proved against ``base_branch`` (which also covers a branch merged but ahead of
    its upstream, where ``git branch -d`` refuses), git's own delete check still
    runs. A
    refusal is REPORTED as ``kept``, never retried with force. A git failure the engine
    cannot classify (an expired budget) propagates as ``CalledProcessError``; the caller
    reports it as kept.

    Raises:
        CalledProcessError: if git fails in a way the proof cannot classify.
    """
    if not branch.merged_into_base:
        return PruneOutcome(
            branch.name,
            deleted=False,
            detail=(
                f"{branch.name} is not fully merged into the base branch, or git "
                "could not say. Inspect it and delete it by hand if the work is "
                "accounted for."
            ),
        )

    if dry_run:
        return PruneOutcome(branch.name, deleted=False, detail=f"would delete branch {branch.name}")

    report = delete_branches(
        repo_root,
        [branch.name],
        protected_ref=base_branch,
        protected_names=(base_branch,),
        content_tier=False,
    )
    if branch.name not in report.deleted:
        return PruneOutcome(
            branch.name,
            deleted=False,
            kept=True,
            detail=f"kept the branch {branch.name}: {'; '.join(report.blockers) or 'not deleted'}",
        )
    suffix = _delete_suffix(report)
    return PruneOutcome(branch.name, deleted=True, detail=f"deleted branch {branch.name}{suffix}")
