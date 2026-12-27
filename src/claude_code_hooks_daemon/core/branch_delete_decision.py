"""The one decision every branch delete route asks: may these branches go?

A candidate may be deleted when its tip is an ancestor of the remote default, or of a
holder: another remote branch whose live tip (``git ls-remote``) equals its tracking
ref and contains the tip. On top of that:

* A branch checked out in the main checkout is refused. One checked out in a linked
  worktree may be proven only by the default or by the live remote copy of a declared
  integration line (an ordinary holder is refused), and then only while the worktree is
  not live and is clean apart from ignored files: it is then detached at the same
  commit (:func:`detach_for_delete`) and judged again.
* A LOCAL delete is also proved when the branch's own remote copy is at EXACTLY the local
  tip in the live ``ls-remote`` listing (never a tracking ref), for a caller that opts in
  (``own_copy_proves``; GitHub #817). A copy that is ahead, diverged, deleted or unlisted
  proves nothing, and the copy never proves its own REMOTE delete: it is not a holder.
* A holder is never a candidate of the same run, so two branches holding each other, or
  a chain, prove nothing: the decision is made over the WHOLE batch.
* The default, protected and exempt names, declared integration lines and ``release/*``
  are never candidates.
* A remote delete accepts only the default, a declared integration line or a
  ``release/*`` branch as ANCESTRY holder. Another work branch may prove a LOCAL delete
  by ancestry only.
* Failing both, a branch is ``superseded`` when every commit it has that the remote
  default lacks is patch-equivalent (as ``git cherry`` judges it) to a commit on a
  surviving remote ref: see :func:`_superseded`. The owner's rule (issue #628): as long
  as the work survives somewhere, removing the branch is not destructive.

Empty-tree commits at the top of a branch (one parent, that parent's tree: a park marker
is one) hold nothing, so every proof above judges the newest commit beneath them
(:func:`branch_park.empty_top_run`); the delete still removes the ref at its real tip.

Work proven only by a holder stays on that holder.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from enum import Enum
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final, Literal

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck
from claude_code_hooks_daemon.core.superseded_proof_records import (
    RECORDS_RELATIVE_PATH,
    HolderRecord,
    ProofRecords,
)
from claude_code_hooks_daemon.utils.clean_merge import is_clean_merge, merge_parents
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_TIMED_OUT,
    HEADS_PREFIX,
    git_deadline,
    parse_worktree_porcelain,
    run_git,
    run_worktree_status,
)
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

#: Release lines are never a candidate, and may hold work for a remote delete.
RELEASE_GLOB: Final[str] = "release/*"
_TRACKING: Final[str] = "refs/remotes/"
#: The :attr:`DeleteDecision.proof` of a tip held by a live remote branch.
HOLDER_TIER: Final[str] = "holder"
#: The :attr:`DeleteDecision.proof` of a LOCAL delete whose own live remote copy is at
#: exactly the local tip (GitHub #817). Only a caller that opts in
#: (``decide_deletions(own_copy_proves=True)``) can reach it.
OWN_COPY_TIER: Final[str] = "own-copy"
TAGS_PREFIX: Final[str] = "refs/tags/"


class Scope(Enum):
    """Which copy of the branch the delete removes."""

    LOCAL = "local"
    REMOTE = "remote"


@dataclass(frozen=True)
class DeleteDecision:
    """The verdict on one candidate.

    Attributes:
        name: The bare branch name.
        allowed: True when it may be deleted (after any ``checkout`` is detached).
        proof: ``default``, ``holder``, ``own-copy`` or ``superseded`` when allowed, else
            None.
        holder: The branch that proved it (the default itself for a default proof, the
            branch itself for an ``own-copy`` proof); for a ``superseded`` proof the first
            holding branch, None when only tags hold it.
        holder_tip: The holder's tracking tip the proof read.
        holders: Every ref that holds the work of a ``superseded`` proof, as
            ``<remote>/<branch>`` or ``tag <name>``.
        holder_anchors: The live-checked branch holders of a ``superseded`` proof, bare
            name to tracking tip, for a caller that re-reads the remote before it acts.
        tip: The commit the delete removes the branch at (local tip, or the tracking tip).
        checkout: The linked worktree to detach first, when the branch is checked out.
        refusal: Why not, when not allowed.
        unproven: True when the refusal is that nothing proved the branch merged (as
            opposed to a keep rule, a moved tip or an unreadable remote).
        effective_tip: The commit the proofs judged: ``tip`` with the empty-tree commits
            at its top dropped (``tip`` itself when there are none). The delete still
            removes the ref at ``tip``. None for a verdict made before a tip was read.
        empties_dropped: Those empty-tree commits, newest first.
        remaining: For an unproven refusal, the commits of the effective tip that the
            default lacks, newest first; empty when the work is held elsewhere.
        held_by: For an unproven refusal, the refs that hold the work elsewhere (a
            ``superseded`` search or an ordinary holder) that Q33 forbids as proof of a
            checked-out branch; wording only, never a proof.
        proof_blocked: True when a proof was found but a keep rule (a live, locked or
            unclean worktree) still refuses: the commits are not the problem.
        rebuilt_merges: For a ``superseded`` proof that rests on merges alone, those
            merges: each is exactly a clean re-merge of parents the default holds (#806).
    """

    name: str
    allowed: bool
    proof: str | None = None
    holder: str | None = None
    holder_tip: str | None = None
    tip: str | None = None
    checkout: Path | None = None
    refusal: str | None = None
    unproven: bool = False
    holders: tuple[str, ...] = ()
    holder_anchors: Mapping[str, str] = field(default_factory=dict)
    effective_tip: str | None = None
    empties_dropped: tuple[str, ...] = ()
    remaining: tuple[str, ...] = ()
    held_by: tuple[str, ...] = ()
    proof_blocked: bool = False
    rebuilt_merges: tuple[str, ...] = ()

    def proof_detail(self) -> str:
        """The proof in words, naming the ref(s) that hold the work (for a log or a report)."""
        if self.proof == "superseded" and self.rebuilt_merges:
            return (
                f"every commit of {self.name} the default lacks is a merge rebuilt exactly "
                f"from parents held by {', '.join(self.holders)}"
            )
        if self.proof == "superseded":
            return (
                f"every commit of {self.name} is patch-equivalent to a commit held by "
                f"{', '.join(self.holders)}"
            )
        if self.proof == "default":
            return f"an ancestor of the remote default {self.holder}"
        if self.proof == OWN_COPY_TIER:
            return f"its own live remote copy is at exactly the local tip of {self.name}"
        return f"held by the live remote branch {self.holder}"


def _glob(name: str, patterns: Sequence[str]) -> bool:
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def _never_rules(config: BranchesConfig, default: str) -> tuple[tuple[str, str], ...]:
    """The never-a-candidate rules in order: a name pattern, and why it refuses."""
    return (
        (default, "is the default branch"),
        # ``release/*`` is in the default protected names; it is kept until merged instead.
        *(
            (pattern, f"is protected or exempt: `{pattern}` in branches.{setting}")
            for setting, patterns in (
                ("protected_names", config.protected_names),
                ("exempt", config.exempt),
            )
            for pattern in patterns
            if pattern != RELEASE_GLOB
        ),
    )


def until_merged_reason(name: str, config: BranchesConfig) -> str | None:
    """Why ``name`` is kept until the DEFAULT holds it (an integration or release line)."""
    if _glob(name, config.integration_lines):
        return "is a declared integration line not yet merged into the default"
    if _glob(name, (RELEASE_GLOB,)):
        return "is a release line (release/*) not yet merged into the default"
    return None


def never_candidate_patterns(config: BranchesConfig, default: str) -> tuple[str, ...]:
    """Every name pattern :func:`never_a_candidate` refuses, for routes that take a glob list."""
    return tuple(pattern for pattern, _why in _never_rules(config, default))


def never_a_candidate(name: str, config: BranchesConfig, default: str) -> str | None:
    """Why ``name`` may never be deleted, whatever proves it, or None."""
    for pattern, why in _never_rules(config, default):
        if _glob(name, (pattern,)):
            return why
    return None


def standard_refusals(
    repo: Path, *, remote: str | None = None
) -> tuple[Callable[[str], str | None], ...]:
    """The keep rules every delete route passes as ``refusals``: the active-wip ledger.

    One builder, so no route can forget one. The ledger is read once per call.
    """
    from claude_code_hooks_daemon.core.active_wip import ledger_refuser

    return (ledger_refuser(repo, remote=remote),)


@dataclass(frozen=True)
class LiveRemote:
    """What one ``git ls-remote`` of a remote reported: every branch tip and its default.

    ``default`` is the branch the remote's ``HEAD`` names right now, None when it names
    none (a detached or empty remote).
    """

    heads: dict[str, str]
    default: str | None


#: The reads made so far in the current run, keyed by ``(repository, remote)``; None
#: outside a run, where nothing is cached. A failed read is cached too (as None), so a
#: run asks an unreadable remote once.
_RUN_READS: ContextVar[dict[tuple[str, str], LiveRemote | None] | None] = ContextVar(
    "branch_delete_decision_run_reads", default=None
)


@contextmanager
def live_read_run() -> Iterator[None]:
    """Make every live read inside the block share ONE ``git ls-remote`` per remote.

    A run is one command's proof: it must see one remote state, and it must not ask for
    the default once per branch. The cache lives only for the block (an inner block joins
    the outer run), so a later run, or a read after a push, always asks the remote again.
    """
    if _RUN_READS.get() is not None:
        yield
        return
    token = _RUN_READS.set({})
    try:
        yield
    finally:
        _RUN_READS.reset(token)


def _parse_live_remote(stdout: str) -> LiveRemote:
    """The branch tips and the ``HEAD`` symref of ``git ls-remote --symref <remote> HEAD refs/heads/*``."""
    heads: dict[str, str] = {}
    default: str | None = None
    for line in stdout.splitlines():
        if line.startswith("ref: "):
            target, _, subject = line.removeprefix("ref: ").partition("\t")
            if subject == "HEAD" and target.startswith(HEADS_PREFIX):
                default = target.removeprefix(HEADS_PREFIX)
            continue
        sha, _, ref = line.partition("\t")
        if ref.startswith(HEADS_PREFIX):
            heads[ref.removeprefix(HEADS_PREFIX)] = sha
    return LiveRemote(heads, default)


def read_live_remote(
    repo: Path, remote: str, *, timeout: float = Timeout.GIT_LS_REMOTE
) -> LiveRemote | None:
    """``remote``'s branches and default, live, or None when it cannot be read.

    The one place a "merged into the default" proof reads the remote. Inside
    :func:`live_read_run` the first read is kept and every later one (a failure too) is
    served from it, so a run makes one ``git ls-remote`` however many branches it judges.
    Outside a run every call reads afresh. A caller that already holds the map passes
    it to :func:`decide_deletions` as ``live_tips`` instead.
    """
    reads = _RUN_READS.get()
    key = (str(repo), remote)
    if reads is not None and key in reads:
        return reads[key]
    listing = run_git(
        repo,
        "ls-remote",
        "--symref",
        remote,
        "HEAD",
        f"{HEADS_PREFIX}*",
        timeout=timeout,
        env=remote_git_env(),
    )
    read: LiveRemote | None = None
    if listing.returncode == 0:
        read = _parse_live_remote(listing.stdout)
    else:
        logger.warning("branch delete decision: git ls-remote %s failed", remote)
    if reads is not None:
        reads[key] = read
    return read


def live_heads(
    repo: Path, remote: str, *, timeout: float = Timeout.GIT_LS_REMOTE
) -> dict[str, str] | None:
    """Every branch of ``remote`` at its LIVE tip (:func:`read_live_remote`), or None on failure."""
    read = read_live_remote(repo, remote, timeout=timeout)
    return None if read is None else read.heads


def live_default_branch(
    repo: Path, remote: str, *, timeout: float = Timeout.GIT_LS_REMOTE
) -> str | None:
    """The branch ``remote``'s ``HEAD`` names right now (:func:`read_live_remote`), or None."""
    read = read_live_remote(repo, remote, timeout=timeout)
    return None if read is None else read.default


def _refs(repo: Path, *patterns: str) -> dict[str, str] | None:
    """``refname -> commit`` for the commits under ``patterns``; None when git fails."""
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(objecttype) %(refname)",
        *patterns,
        timeout=Timeout.GIT_CONTEXT,
    )
    if listing.returncode != 0:
        return None
    found: dict[str, str] = {}
    for line in listing.stdout.splitlines():
        sha, _, rest = line.partition(" ")
        kind, _, ref = rest.partition(" ")
        if kind == "commit":
            found[ref] = sha
    return found


def _is_ancestor(repo: Path, tip: str, of: str) -> bool:
    done = run_git(repo, "merge-base", "--is-ancestor", tip, of, timeout=Timeout.GIT_CONTEXT)
    return done.returncode == 0


def _containing(repo: Path, tip: str, prefix: str) -> set[str] | None:
    """The tracking refs under ``prefix`` whose tip contains ``tip``; None when git fails."""
    found = run_git(
        repo,
        "for-each-ref",
        f"--contains={tip}",
        "--format=%(refname)",
        prefix.rstrip("/"),
        timeout=Timeout.GIT_CONTEXT,
    )
    if found.returncode != 0:
        return None
    return set(found.stdout.splitlines())


def _checkouts(repo: Path) -> dict[str, tuple[Path, bool, bool]] | None:
    """``branch -> (path, is_main_checkout, kept)`` of every worktree, None when git fails.

    ``kept`` is true for a locked or prunable worktree, which is never detached.
    """
    listing = run_git(repo, "worktree", "list", "--porcelain", timeout=Timeout.GIT_CONTEXT)
    if listing.returncode != 0:
        return None
    found: dict[str, tuple[Path, bool, bool]] = {}
    for index, record in enumerate(parse_worktree_porcelain(listing.stdout)):
        if record.branch is not None:
            found[record.branch] = (record.path, index == 0, record.locked or record.prunable)
    return found


def _tree_is_clean(path: Path) -> bool:
    """True when ``git status`` shows nothing: ignored files do not show."""
    status = run_worktree_status(run_git, path)
    return status.returncode == 0 and not status.stdout.strip()


def _process_live_check(branch: str, tree: Path | None) -> str | None:
    """The default liveness check: a process with its working directory inside the tree."""
    del branch
    if tree is None:
        return None
    from claude_code_hooks_daemon.core.merged_proof import live_refusal

    return live_refusal(tree, None)


def has_no_remote(repo: Path) -> bool:
    """True only when git reports an empty remote list; a git failure counts as a remote."""
    done = run_git(repo, "remote", timeout=Timeout.GIT_CONTEXT)
    return done.returncode == 0 and not done.stdout.strip()


def _local_default(repo: Path, config: BranchesConfig, heads: Mapping[str, str]) -> str | None:
    """The local default branch of a repository with no remote, or None when ambiguous.

    The project's ``branches.default`` when it names an existing branch, else
    ``init.defaultBranch`` when that branch exists, else the single one of main or master.
    """
    if config.default != "auto" and f"{HEADS_PREFIX}{config.default}" in heads:
        return config.default
    configured = run_git(repo, "config", "--get", "init.defaultBranch", timeout=Timeout.GIT_CONTEXT)
    name = configured.stdout.strip() if configured.returncode == 0 else ""
    if name and f"{HEADS_PREFIX}{name}" in heads:
        return name
    present = [n for n in ("main", "master") if f"{HEADS_PREFIX}{n}" in heads]
    return present[0] if len(present) == 1 else None


def _refuse(name: str, why: str, tip: str | None = None) -> DeleteDecision:
    return DeleteDecision(name=name, allowed=False, tip=tip, refusal=why)


def _blocked(name: str, why: str, tip: str) -> DeleteDecision:
    """A refusal by a keep rule of a branch some proof already covers."""
    return replace(_refuse(name, why, tip), proof_blocked=True)


def _remaining_commits(repo: Path, tip: str, default_ref: str) -> tuple[str, ...]:
    """The commits of ``tip`` the default lacks, newest first; empty when git cannot say."""
    done = run_git(repo, "rev-list", tip, f"^{default_ref}", timeout=Timeout.GIT_CONTEXT)
    return tuple(done.stdout.split()) if done.returncode == 0 else ()


def _checked_out_wording(name: str, labels: Sequence[str]) -> str:
    """Why a checked-out branch whose work is held elsewhere is still refused, and the route."""
    return (
        f"{name} is held elsewhere on {', '.join(labels)} but checked out here; only the "
        "default or a pushed, declared integration line may prove a checked-out branch "
        "(owner ruling Q33). Merge it into the default, or remove its worktree and then run "
        "delete-branch, which accepts patch-equivalent holders once it is not checked out"
    )


def decide_deletions(
    repo: Path,
    config: BranchesConfig,
    default: str,
    candidates: Collection[str],
    *,
    scope: Scope,
    live_tips: Mapping[str, str] | None = None,
    live_check: LiveCheck | None = None,
    refusals: Sequence[Callable[[str], str | None]],
    ignore_checkouts: bool = False,
    checkouts_gone: bool = False,
    word_stale_default: bool = True,
    holder_lines: Sequence[str] | None = None,
    own_copy_proves: bool = False,
    budget: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, DeleteDecision]:
    """Decide every one of ``candidates`` as one batch; one verdict per name.

    ``holder_lines``, when given, admits only a holder matching those globs, as a checked-out
    branch always does: a caller deleting a branch whose checkout it has just removed asks
    for the same durable holder the checkout was judged on.

    ``own_copy_proves`` lets a LOCAL delete be proved by the branch's own remote copy when
    the live listing (``live_tips``, never a tracking ref) has it at EXACTLY the local tip
    (GitHub #817). It is off by default, so no automatic route widens; it never applies to a
    REMOTE delete (the remote copy keeps its own proof), to a checked-out branch, or when
    ``holder_lines`` asks for a durable holder. A copy that is ahead, diverged, deleted or
    unlisted proves nothing.

    ``word_stale_default`` puts the stale-default note (#731) into an unproven
    refusal. A caller that words the stale default itself, with the live and tracking
    shas (:func:`remote_branch_proof.prove_remote_merged`), passes False, so the
    refusal it extends says it once. Text only: the verdict is the same either way.

    ``budget`` is the seconds the superseded proofs of the whole batch may spend between
    them (``clock`` times it); a branch the budget leaves unproven is refused and says so.
    None takes the budget of the enclosing :func:`proof_run` slice, else the hook budget.
    Inside a :func:`proof_run` the same batch is decided once a slice: a repeat call with
    the same arguments returns that decision.

    ``ignore_checkouts`` skips the worktree refusals for a DEFAULT proof. It exists
    only so a refusal can say what would prove the branch once its checkout is gone;
    no deletion may be made from such a verdict. A checked-out branch is still never
    proven by a holder.

    ``checkouts_gone`` answers what a delete would say once no worktree holds the branch, so
    every holder counts as it does for a branch that is not checked out. It is for a report
    and for the removal of the worktree alone; no deletion of the branch may be made from it.

    ``refusals`` are per-branch keep rules (R3), each ``name -> reason or None``, asked
    after the built-in never-a-candidate names; the first reason refuses the branch.

    ``live_tips`` is :func:`live_heads`, which a caller that already read it may pass.
    When None, this function reads it once for the call; a remote that cannot be read
    refuses every delete, because the default's tracking ref as last fetched is not the
    live default. The one exception is a LOCAL delete in a repository with no remote
    at all, which the local default proves. Every name of the batch is a candidate, so none can
    be a holder: no pair or chain of candidates vouches for each other.
    """
    names = sorted(set(candidates))
    run = _RUN.get()
    if budget is None:
        budget = (
            run.budget
            if run is not None and run.budget is not None
            else Timeout.CHAIN_DEADLINE_DEFAULT
        )
    memo_key = (
        None
        if run is None
        else (
            str(repo),
            config.model_dump_json(),
            default,
            tuple(names),
            scope,
            None if live_tips is None else tuple(sorted(live_tips.items())),
            tuple(refusals),
            live_check,
            ignore_checkouts,
            checkouts_gone,
            word_stale_default,
            None if holder_lines is None else tuple(holder_lines),
            own_copy_proves,
            budget,
            clock,
        )
    )
    if run is not None and memo_key in run.memo:
        # The same batch, decided already in this slice: one slice makes one decision.
        return dict(run.memo[memo_key])
    default_note: str | None = None
    prefix = f"{_TRACKING}{config.remote}/"
    snapshot_key = (str(repo), config.remote, scope.value)
    reused = (
        run.session.snapshots.get(snapshot_key)
        if run is not None and run.session is not None and not run.live
        else None
    )
    if reused is not None:
        # A reused snapshot only orders holders and chooses which to check; the last slice
        # of a run reads it live again, and every verdict comes from that slice.
        tracking: dict[str, str] | None = reused[0]
        checkouts: dict[str, tuple[Path, bool, bool]] | None = reused[1]
    else:
        tracking = _refs(repo, HEADS_PREFIX.rstrip("/"), prefix.rstrip("/"))
        if tracking is None:
            return {name: _refuse(name, "git could not list the refs") for name in names}
        checkouts = _checkouts(repo)
        if checkouts is None:
            return {name: _refuse(name, "git could not list the worktrees") for name in names}
        if run is not None and run.session is not None:
            run.session.snapshots[snapshot_key] = (tracking, checkouts)
    assert tracking is not None and checkouts is not None  # narrowed by the branches above
    if scope is Scope.LOCAL and has_no_remote(repo):
        local_default = _local_default(repo, config, tracking)
        if local_default is None:
            return {
                name: _refuse(name, "no remote is configured and the default branch is ambiguous")
                for name in names
            }
        default = local_default
        default_ref = f"{HEADS_PREFIX}{default}"
        default_fresh = default_ref in tracking
    else:
        default_ref = f"{prefix}{default}"
        default_tip = tracking.get(default_ref)
        live_tips = live_tips if live_tips is not None else live_heads(repo, config.remote)
        if live_tips is None:
            return {name: _refuse(name, "the remote could not be read live") for name in names}
        live_default = live_tips.get(default)
        default_fresh = default_tip is not None and live_default == default_tip
        if not default_fresh and word_stale_default:
            default_note = _stale_default_note(config.remote, default, live_default, default_tip)
    if live_tips is None and scope is Scope.REMOTE:
        return {name: _refuse(name, "the remote could not be read live") for name in names}
    records = ProofRecords.load(
        repo / RECORDS_RELATIVE_PATH, _record_context(repo, config, default, scope)
    )
    token = _RECORDS.set(records)
    try:
        check = live_check or _process_live_check
        batch = set(names)
        proofs = _ProofBudget(total=budget)
        wording: dict[str, Callable[[], str | None]] = {}
        labelling: dict[str, Callable[[], tuple[str, ...]]] = {}
        staleness: dict[str, tuple[str, Callable[[], tuple[str, bool] | None]]] = {}
        # The branch with the least recorded progress is judged first, not the first by
        # name, so no branch is starved by the ones before it.
        own_tips = {
            name: tracking.get(
                f"{HEADS_PREFIX}{name}" if scope is Scope.LOCAL else f"{prefix}{name}"
            )
            for name in names
        }
        order = sorted(names, key=lambda n: (records.progress(own_tips[n] or ""), n))

        def decide(name: str, until: float, plain: PlainMode) -> DeleteDecision:
            return _decide_one(
                repo,
                config,
                default,
                name,
                scope=scope,
                tracking=tracking,
                prefix=prefix,
                batch=batch,
                live_tips=live_tips,
                default_ref=default_ref,
                default_fresh=default_fresh,
                default_note=default_note,
                checkouts=checkouts,
                live_check=check,
                refusals=refusals,
                ignore_checkouts=ignore_checkouts or checkouts_gone,
                checkouts_gone=checkouts_gone,
                holder_lines=holder_lines,
                own_copy_proves=own_copy_proves,
                deadline=until,
                clock=clock,
                proofs=proofs,
                wording=wording,
                labelling=labelling,
                staleness=staleness,
                plain=plain,
            )

        # The plain not-merged pass first, over every branch, on its own time: a cheap answer
        # never waits behind a costly branch, and is never refused for the slice's budget. A
        # branch it answers stays a member of ``batch``, so it is still no one's holder.
        # Outside a ceiling run (the hook routes) there is ONE deadline for the whole batch,
        # set before the plain pass, so N branches never take N times the budget: a branch the
        # plain pass has no time left for goes to the walk, which refuses it out of time.
        judged_first: dict[str, DeleteDecision] = {}
        needs_walk: list[str] = []
        began = clock()
        batch_deadline = None if _ceiling_run() else began + budget
        for name in order:
            # Only time the batch has really spent counts: a zero budget still lets the cheap
            # plain pass answer, as the plain pass is never refused for a budget. So the
            # first branch's plain pass may run past a budget under the chain default; the
            # overrun is bounded to that one branch, as every later one shares the deadline.
            if batch_deadline is not None and clock() >= batch_deadline and clock() > began:
                needs_walk.append(name)
                continue
            plain_until = (
                batch_deadline
                if batch_deadline is not None and clock() > began
                else clock() + Timeout.CHAIN_DEADLINE_DEFAULT
            )
            try:
                judged_first[name] = decide(name, plain_until, "only")
            except WalkDeferred:
                needs_walk.append(name)
        deadline = batch_deadline if batch_deadline is not None else clock() + budget
        for name in needs_walk:
            judged_first[name] = decide(name, deadline, "skip")
        decisions = {name: judged_first[name] for name in names}
        # Second pass: every verdict is made. Wording may only use the time that is left, and
        # never re-decides: the refusal text alone changes.
        for name, find_labels in labelling.items():
            if clock() >= deadline:
                break
            labels = find_labels()
            if labels:
                decisions[name] = replace(
                    decisions[name],
                    refusal=_checked_out_wording(name, labels),
                    held_by=labels,
                    remaining=(),
                )
        for name, search in wording.items():
            if clock() >= deadline:
                break
            in_batch = search()
            if in_batch is not None:
                decisions[name] = replace(
                    decisions[name], refusal=_batch_holder_reason(name, in_batch)
                )
        # Last, and only over a refusal no wording above has already made more specific.
        for name, (plain, find_stale) in staleness.items():
            if clock() >= deadline:
                break
            if decisions[name].refusal != plain:
                continue
            stale = find_stale()
            if stale is not None:
                decisions[name] = replace(
                    decisions[name], refusal=_stale_holder_reason(name, config.remote, *stale)
                )
        generic = [n for n, (plain, _) in staleness.items() if decisions[n].refusal == plain]
        elsewhere = _other_remotes(repo, prefix) if generic and clock() < deadline else {}
        if elsewhere:
            for name in generic:
                note = _one_remote_note(name, own_tips[name], config.remote, elsewhere)
                decisions[name] = replace(
                    decisions[name], refusal=f"{decisions[name].refusal}; {note}"
                )
    finally:
        _RECORDS.reset(token)
        _flush_records(repo, config, records)
    if run is not None and memo_key is not None:
        run.memo[memo_key] = decisions
    return dict(decisions)


def _other_remotes(repo: Path, prefix: str) -> dict[str, str]:
    """``<remote>/<branch> -> commit`` for every remote-tracking ref not under ``prefix``."""
    listed = _refs(repo, _TRACKING.rstrip("/")) or {}
    return {
        ref.removeprefix(_TRACKING): sha
        for ref, sha in listed.items()
        if not ref.startswith(prefix)
    }


def _one_remote_note(name: str, tip: str | None, remote: str, elsewhere: Mapping[str, str]) -> str:
    """That only ``remote`` was asked, and who holds ``tip`` on another one (GitHub #955)."""
    asked = f"only the remote {remote} was asked (--on-remote NAME asks another)"
    same = sorted(
        ref for ref, sha in elsewhere.items() if sha == tip and not ref.endswith(f"/{name}")
    )
    if not same:
        return asked
    return f"{asked}, and {same[0]} on another remote was at the same commit when last fetched"


def _flush_records(repo: Path, config: BranchesConfig, records: ProofRecords) -> None:
    """Save the run's new holder checks, pruning those of branch tips that are gone."""
    if not records.dirty:
        return
    live = _refs(repo, HEADS_PREFIX.rstrip("/"), f"{_TRACKING}{config.remote}")
    if live is not None:
        records.flush(live_tips=set(live.values()))


@dataclass
class ProofRun:
    """What the decisions of one proof run saw: the branches left unjudged for time.

    ``unfinished`` maps a branch to how far its holder checks got; ``recorded`` counts the
    holder checks the run recorded, so a caller can tell a slice that moved from one that
    did not.
    """

    unfinished: dict[str, SupersededOutOfTime] = field(default_factory=dict)
    recorded: int = 0
    #: The branch tips (as judged) this slice recorded a check new to the run for: a branch
    #: in it made progress, so a slice at the ceiling did not record nothing for it.
    recorded_tips: set[str] = field(default_factory=set)
    #: How many times a branch's proof ran out of time at all, even when a later decision
    #: of the same run finished it: an earlier decision's verdict is then stale.
    cut: int = 0
    #: The slice's time budget for :func:`decide_deletions`; None leaves its own default.
    budget: float | None = None
    #: The longest a slice may grow to; a slice that ran this long and was cut says so.
    ceiling: float | None = None
    #: What the slices of one run share, and whether this slice reads admission live.
    session: ProofSession | None = None
    live: bool = True
    #: The batches this slice has decided, so one slice decides one batch once.
    memo: dict[tuple[object, ...], dict[str, DeleteDecision]] = field(default_factory=dict)


@dataclass
class ProofSession:
    """What the slices of one run share: the refs and worktrees the first slice read.

    A later slice that is not ``live`` reuses them, to order holders and to choose which to
    check. Never a proof: the last slice of a run is live, and every verdict is its.
    """

    snapshots: dict[
        tuple[str, str, str], tuple[dict[str, str], dict[str, tuple[Path, bool, bool]]]
    ] = field(default_factory=dict)
    #: The holder checks this RUN has recorded, keyed (branch tip, holder ref, holder tip,
    #: scope): progress is counted against these, never against what the disk kept.
    checked: set[tuple[str, str, str, str]] = field(default_factory=set)
    #: Every (branch tip, holder ref) pair any slice of the run has met: the slice bound's size.
    pairs: set[tuple[str, str]] = field(default_factory=set)
    #: Set before the run's last slice, so a branch it cannot settle says why.
    bound_hit: bool = False
    #: The slices the run has started, counting the current one: the number its refusal names.
    slices: int = 0


def slice_bound(session: ProofSession) -> int:
    """The most slices a run may take: twice its distinct branch-and-holder pairs, plus three.

    It scales with the batch, so a large batch is never refused for its size, and it holds
    whatever the progress accounting says. :data:`MAX_PROOF_SLICES` of the caller may be
    smaller; the smaller of the two applies.
    """
    return 2 * len(session.pairs) + 3


_RUN: ContextVar[ProofRun | None] = ContextVar("superseded_proof_run", default=None)


@contextmanager
def proof_run(
    session: ProofSession | None = None,
    *,
    live: bool = True,
    budget: float | None = None,
    ceiling: float | None = None,
) -> Iterator[ProofRun]:
    """Collect, over every :func:`decide_deletions` call inside the block, what it left unjudged.

    ``session`` carries a run's snapshots from slice to slice; a slice that is not ``live``
    reuses them, and a ``live`` slice reads them again. ``budget`` is the slice's time and
    ``ceiling`` the longest a slice may grow to.
    """
    run = ProofRun(budget=budget, ceiling=ceiling, session=session, live=live)
    token = _RUN.set(run)
    try:
        yield run
    finally:
        _RUN.reset(token)


def _ceiling_run() -> bool:
    """Whether the current slice belongs to a growing ``delete-branch`` run (has a ceiling)."""
    run = _RUN.get()
    return run is not None and run.ceiling is not None


def _ceiling_reached(slice_seconds: float) -> float | None:
    """The slice ceiling when this slice ran at it, else None."""
    run = _RUN.get()
    if run is not None and run.ceiling is not None and slice_seconds >= run.ceiling:
        return run.ceiling
    return None


def _note_unfinished(name: str, exc: SupersededOutOfTime) -> None:
    run = _RUN.get()
    if run is not None:
        run.unfinished[name] = exc
        run.cut += 1


def _note_settled(name: str) -> None:
    run = _RUN.get()
    if run is not None:
        run.unfinished.pop(name, None)


def _note_recorded(key: tuple[str, str, str, str]) -> None:
    """Count a holder check as progress only when this RUN has not recorded ``key`` before."""
    run = _RUN.get()
    if run is None:
        return
    if run.session is not None:
        if key in run.session.checked:
            return
        run.session.checked.add(key)
    run.recorded += 1
    run.recorded_tips.add(key[0])


def _note_pairs(tip: str, refs: Iterable[str]) -> None:
    run = _RUN.get()
    if run is not None and run.session is not None:
        run.session.pairs.update((tip, ref) for ref in refs)


def _stale_default_note(
    remote: str, default: str, live_default: str | None, tracking_default: str | None
) -> str:
    """Why the default proof was skipped: the tracking copy is not the live default.

    Never a proof: a stale tracking ref proves nothing, so this only words the refusal.
    """
    if live_default is None:
        return f"{remote} has no live {default}, so the default proof was skipped"
    if tracking_default is None:
        return (
            f"there is no local copy of {remote}/{default}, so the default proof was "
            f"skipped; run `git fetch {remote}` and retry"
        )
    return (
        f"{remote}/{default} has moved since the last fetch, so the default proof was "
        f"skipped; run `git fetch {remote}` and retry"
    )


def _holder_allowed(holder: str, config: BranchesConfig, scope: Scope) -> bool:
    """Whether ``holder`` may prove a delete of this scope."""
    if scope is Scope.LOCAL:
        return True
    return _glob(holder, [*config.integration_lines, RELEASE_GLOB])


def _decide_one(
    repo: Path,
    config: BranchesConfig,
    default: str,
    name: str,
    *,
    scope: Scope,
    tracking: Mapping[str, str],
    prefix: str,
    batch: Collection[str],
    live_tips: Mapping[str, str] | None,
    default_ref: str,
    default_fresh: bool,
    default_note: str | None = None,
    checkouts: Mapping[str, tuple[Path, bool, bool]],
    live_check: LiveCheck,
    refusals: Sequence[Callable[[str], str | None]],
    ignore_checkouts: bool = False,
    checkouts_gone: bool = False,
    holder_lines: Sequence[str] | None = None,
    own_copy_proves: bool = False,
    deadline: float,
    clock: Callable[[], float],
    proofs: _ProofBudget,
    wording: dict[str, Callable[[], str | None]],
    labelling: dict[str, Callable[[], tuple[str, ...]]],
    staleness: dict[str, tuple[str, Callable[[], tuple[str, bool] | None]]],
    plain: PlainMode = "both",
) -> DeleteDecision:
    """``name``'s verdict; ``plain="only"`` raises :class:`WalkDeferred` instead of walking."""
    entered = clock()
    never = never_a_candidate(name, config, default)
    if never is not None:
        return _refuse(name, f"{name} {never}")
    for refusal in refusals:
        reason = refusal(name)
        if reason is not None:
            return _refuse(name, f"{name}: {reason}")
    own = tracking.get(f"{HEADS_PREFIX}{name}") if scope is Scope.LOCAL else None
    remote_tip = tracking.get(f"{prefix}{name}")
    tip = own if scope is Scope.LOCAL else remote_tip
    if tip is None:
        where = "a local branch" if scope is Scope.LOCAL else "a remote-tracking branch"
        return _refuse(name, f"{name} is not {where} here")
    if scope is Scope.REMOTE and (live_tips is None or live_tips.get(name) != tip):
        return _refuse(
            name,
            f"the live remote tip of {name} differs from its tracking ref (fetch and retry)",
            tip,
        )

    until_merged = until_merged_reason(name, config)
    # A checked-out branch needs a holder as durable as the default: the live remote copy
    # of a declared integration line (owner ruling Q33), never an ordinary branch.
    held_names = checkouts if scope is Scope.LOCAL and not checkouts_gone else {}
    proof: str | None = None
    holder: str | None = None
    holder_tip: str | None = None
    default_tip = tracking.get(default_ref)
    on_default = default_fresh and default_tip is not None and _is_ancestor(repo, tip, default_ref)
    judged = tip
    dropped: tuple[str, ...] = ()
    if not on_default and default_tip is not None:
        # Empty-tree commits at the top hold nothing: the proofs judge what lies beneath.
        top = empty_top_run(repo, tip, default_ref)
        if top is not None and top.dropped:
            judged, dropped = top.effective_tip, top.dropped
            on_default = default_fresh and _is_ancestor(repo, judged, default_ref)

    def finish(decision: DeleteDecision) -> DeleteDecision:
        return replace(decision, effective_tip=judged, empties_dropped=dropped)

    if on_default and default_tip is not None:
        proof, holder, holder_tip = "default", default, default_tip
    elif until_merged is None and live_tips is not None:
        checked_out = name in held_names
        lines = config.integration_lines if checked_out else holder_lines
        found = _holder(
            repo, config, name, judged, scope, prefix, batch, tracking, live_tips, lines=lines
        )
        ordinary = (
            _holder(repo, config, name, judged, scope, prefix, batch, tracking, live_tips)
            if found is None and checked_out
            else None
        )
        if ordinary is not None:
            # Searched again only to word the refusal: an ordinary branch holds it.
            return finish(
                replace(
                    _refuse(
                        name,
                        _checked_out_wording(name, (f"{config.remote}/{ordinary}",)),
                        tip,
                    ),
                    held_by=(f"{config.remote}/{ordinary}",),
                )
            )
        if found is not None:
            proof, holder, holder_tip = HOLDER_TIER, found, tracking[f"{prefix}{found}"]
        elif (
            own_copy_proves
            and scope is Scope.LOCAL
            and not checked_out
            and holder_lines is None
            and live_tips.get(name) == tip
        ):
            # The live listing has the branch's own copy at exactly this tip: every commit
            # stays on the remote. Not a holder (``_holder`` never counts the own name), so
            # nothing here can make the remote copy deletable.
            proof, holder, holder_tip = OWN_COPY_TIER, name, tip
    if proof is None and until_merged is not None:
        return finish(_refuse(name, f"{name} {until_merged}", tip))
    held: _Held | None = None
    plain_no: PlainNotMerged | None = None
    if proof is None and live_tips is not None and default_fresh and name not in held_names:
        earlier = proofs.spent
        started = clock()
        if plain != "only" and _ceiling_run():
            # A delete-branch slice is time for the holder walk: what this branch spent
            # before it (its ancestry proofs, which no record saves) does not use it up.
            # The credit is capped so no slice's walk runs past the ceiling: the budget plus
            # every credit stays within ``ceiling``.
            run = _RUN.get()
            assert run is not None and run.ceiling is not None  # _ceiling_run() said so
            proofs.credit = min(
                proofs.credit + (started - entered), max(run.ceiling - proofs.total, 0.0)
            )
        try:
            held = _superseded(
                repo,
                config,
                name,
                judged,
                default_ref,
                batch,
                tracking,
                live_tips,
                scope,
                deadline + proofs.credit,
                clock,
                plain=plain,
            )
        except PlainNotMerged as exc:
            plain_no = exc
            _note_settled(name)
        except SupersededOutOfTime as exc:
            run_now = _RUN.get()
            session_now = run_now.session if run_now is not None else None
            bound_slices = (
                session_now.slices if session_now is not None and session_now.bound_hit else None
            )
            if not exc.shape and (
                _ceiling_reached(proofs.total) is not None or bound_slices is not None
            ):
                # A refusal at the ceiling names the branch's shape even when the slice's time
                # was gone before the search counted it: counted here, outside the deadline.
                holders = sum(
                    1
                    for h in live_tips
                    if h not in {name, "HEAD", *batch}
                    and live_tips[h] == tracking.get(f"{prefix}{h}")
                )
                exc.shape = _branch_shape(repo, judged, default_ref, holders)
            _note_unfinished(name, exc)
            # The ceiling wording says the slice recorded nothing: it is true only of a branch
            # this slice recorded no new check for (the run's own progress accounting).
            ceiling_stop = (
                None
                if run_now is not None and judged in run_now.recorded_tips
                else _ceiling_reached(proofs.total)
            )
            return finish(
                DeleteDecision(
                    name=name,
                    allowed=False,
                    tip=tip,
                    refusal=_out_of_time_refusal(
                        name,
                        len(batch),
                        earlier=earlier,
                        left=max(deadline - started, 0.0),
                        total=proofs.total,
                        progress=exc,
                        ceiling=ceiling_stop,
                        bound_slices=bound_slices,
                    ),
                    unproven=True,
                )
            )
        else:
            _note_settled(name)
        finally:
            if plain != "only":
                # The plain pass runs on its own time and is no part of the walk's budget.
                proofs.spent += clock() - started
    if held is not None:
        decision = DeleteDecision(
            name,
            True,
            "superseded",
            held.branches[0] if held.branches else None,
            tracking[f"{prefix}{held.branches[0]}"] if held.branches else None,
            tip,
            holders=held.labels,
            holder_anchors={b: tracking[f"{prefix}{b}"] for b in held.branches},
            rebuilt_merges=held.rebuilt,
        )
        decision = finish(decision)
        logger.info("branch delete decision: %s", decision.proof_detail())
        return decision
    if proof is None:
        if live_tips is not None and default_note is None and len(batch) > 1:
            # Wording only: searched after every verdict is made, on the time left over.
            tips = live_tips
            wording[name] = lambda: _batch_holder(
                repo,
                config,
                name,
                judged,
                default_ref,
                batch,
                tracking,
                tips,
                scope,
                prefix,
                held_names,
                default_fresh and default_note is None,
                deadline,
                clock,
            )
        unproven_why = _unproven_reason(name, scope, live_tips, batch, default_note)
        if plain_no is not None:
            unproven_why = f"{unproven_why}; {plain_no.wording()}"
        if live_tips is not None and default_note is None:
            # Wording only (#1014): a holder skipped for a stale tracking ref is named, with
            # the fix. Searched after every verdict is made, on the time left over.
            stale_tips = live_tips
            stale_lines = config.integration_lines if name in held_names else holder_lines
            staleness[name] = (
                unproven_why,
                lambda: _stale_holder(
                    repo,
                    config,
                    name,
                    judged,
                    scope,
                    prefix,
                    batch,
                    tracking,
                    stale_tips,
                    stale_lines,
                ),
            )
        unproven = DeleteDecision(
            name=name,
            allowed=False,
            tip=tip,
            refusal=unproven_why,
            unproven=True,
        )
        if name in held_names and until_merged is None:
            # Wording only, and the verdict stays a refusal: Q33 lets no holder prove it.
            # Searched after every verdict is made, on the time left over.
            labelling[name] = lambda: _held_labels(
                repo,
                config,
                name,
                judged,
                default_ref,
                tracking,
                live_tips,
                scope,
                default_fresh,
                deadline,
                clock,
            )
        unproven = replace(unproven, remaining=_remaining_commits(repo, judged, default_ref))
        return finish(unproven)

    if scope is Scope.REMOTE or ignore_checkouts or name not in checkouts:
        return finish(DeleteDecision(name, True, proof, holder, holder_tip, tip))
    path, is_main, kept = checkouts[name]
    if is_main:
        return finish(_blocked(name, f"{name} is checked out in the main checkout", tip))
    if kept:
        return finish(_blocked(name, f"its worktree {path} is locked or prunable", tip))
    live = live_check(name, path)
    if live is not None:
        return finish(_blocked(name, f"its worktree {path} is live: {live}", tip))
    if not _tree_is_clean(path):
        return finish(_blocked(name, f"its worktree {path} is not clean", tip))
    return finish(DeleteDecision(name, True, proof, holder, holder_tip, tip, checkout=path))


def _held_labels(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    default_ref: str,
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str] | None,
    scope: Scope,
    default_fresh: bool,
    deadline: float,
    clock: Callable[[], float],
) -> tuple[str, ...]:
    """The refs holding all of a checked-out branch's work as patch-equivalents (wording only)."""
    if live_tips is None or not default_fresh or scope is not Scope.LOCAL:
        return ()
    try:
        # No tag read: wording must not add a second remote read to a run that makes one.
        held = _superseded(
            repo,
            config,
            name,
            tip,
            default_ref,
            (),
            tracking,
            live_tips,
            scope,
            deadline,
            clock,
            with_tags=False,
        )
    except (SupersededOutOfTime, PlainNotMerged) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"no time left, or no holder, to name where {name}'s work is held; unworded",
            level=logging.DEBUG,
        )
        return ()
    return held.labels if held is not None else ()


def _holder(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    scope: Scope,
    prefix: str,
    batch: Collection[str],
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str],
    *,
    lines: Sequence[str] | None = None,
) -> str | None:
    """The first holder (by name) that contains ``tip`` and is live, or None.

    ``lines``, when given, admits only holders matching those globs. The candidate's own
    remote copy (``name``) is never a holder: only ANOTHER remote branch is. The refusal
    wording names a live own copy separately (``BranchClassification.own_remote_copy``).
    Never returns ``name``: the one place the own copy may prove anything is the
    ``own-copy`` proof of a LOCAL delete in :func:`_decide_one`, which does not go through
    here, so a remote delete (this function's other callers) cannot be vouched for by the
    copy it removes.
    """
    containing = _containing(repo, tip, prefix)
    if containing is None:
        return None
    for ref in sorted(containing):
        holder = ref.removeprefix(prefix)
        if holder in (name, "HEAD") or holder in batch:
            continue
        if not _holder_allowed(holder, config, scope):
            continue
        if lines is not None and not _glob(holder, lines):
            continue
        if live_tips.get(holder) != tracking.get(ref):
            continue
        return holder
    return None


def _stale_holder(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    scope: Scope,
    prefix: str,
    batch: Collection[str],
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str],
    lines: Sequence[str] | None,
) -> tuple[str, bool] | None:
    """A holder only a stale tracking ref sees: ``(name, still on the remote)``, or None.

    Only worded into a refusal, never a proof (GitHub #1014): the same candidates
    :func:`_holder` weighs, kept exactly where it skips one because the tracking ref
    is not the live tip, so the refusal can say "fetch" instead of "not held".
    """
    containing = _containing(repo, tip, prefix)
    if containing is None:
        return None
    for ref in sorted(containing):
        holder = ref.removeprefix(prefix)
        if holder in (name, "HEAD") or holder in batch:
            continue
        if not _holder_allowed(holder, config, scope):
            continue
        if lines is not None and not _glob(holder, lines):
            continue
        live = live_tips.get(holder)
        if live == tracking.get(ref):
            continue
        return holder, live is not None
    return None


def _stale_holder_reason(name: str, remote: str, holder: str, on_remote: bool) -> str:
    """The refusal for a branch held only by a tracking ref that is not the live tip."""
    where = f"{name} is held by {remote}/{holder} only by its local tracking ref"
    if on_remote:
        return (
            f"{where}, and the live remote tip of {holder} has moved since the last "
            f"fetch, so it proves nothing yet: run git fetch {remote} and retry"
        )
    return (
        f"{where}, and {holder} no longer exists on {remote}, so it holds nothing: run "
        f"git fetch {remote} --prune and retry, and {name} is judged on what remains"
    )


def declared_line_holder(
    repo: Path, config: BranchesConfig, tip: str, live_tips: Mapping[str, str]
) -> str | None:
    """The pushed, declared integration line that holds ``tip``, for a tip with no branch.

    A detached worktree has no branch name to decide on, so its commit is asked of the
    same durable holder a checked-out branch needs (owner ruling Q33): a remote branch
    matching ``config.integration_lines`` that contains ``tip`` and whose tracking ref
    is the live remote tip. An ordinary branch never counts. None when none holds it
    or git cannot list the refs.
    """
    prefix = f"{_TRACKING}{config.remote}/"
    tracking = _refs(repo, prefix.rstrip("/"))
    if tracking is None:
        return None
    return _holder(
        repo,
        config,
        "",
        tip,
        Scope.LOCAL,
        prefix,
        (),
        tracking,
        live_tips,
        lines=config.integration_lines,
    )


#: The most surviving refs one branch is compared against; a branch not covered by these
#: stays refused (fails closed), so a remote with hundreds of refs costs a bounded number
#: of ``git cherry`` calls per branch.
MAX_SUPERSEDED_HOLDERS: Final[int] = 100
_EQUIVALENT_MARK: Final[str] = "="

_PEELED: Final[str] = "^{}"


#: Which part of the superseded search a call makes: ``both`` is the whole search; ``only``
#: stops after the plain not-merged check (raising :class:`WalkDeferred` when the branch
#: needs a holder walk); ``skip`` is the walk alone, the plain check having been made.
PlainMode = Literal["both", "only", "skip"]


class WalkDeferred(Exception):
    """The plain not-merged pass found no answer: the branch needs the holder walk."""


class SupersededOutOfTime(Exception):
    """The superseded proof used its whole time budget without finding a holder.

    ``done`` of ``total`` holder checks were settled when it ran out (each recorded, so a
    re-run continues from there); ``shape`` words the branch (commits and holders). All
    zero or empty when the search was cut without that count.
    """

    def __init__(self, done: int = 0, total: int = 0, shape: str = "") -> None:
        super().__init__(f"{done} of {total} holder checks")
        self.done = done
        self.total = total
        self.shape = shape


#: Bump when the rule a recorded holder check stands for changes, so no old record is read.
PROOF_RECORD_VERSION: Final[str] = "v1"
_RECORDS: ContextVar[ProofRecords | None] = ContextVar("superseded_proof_records", default=None)


@functools.cache
def _git_version(repo: str) -> str:
    """git's own version text: ``patch-id --verbatim`` output is git's, so it is in the key."""
    done = run_git(Path(repo), "version", timeout=Timeout.GIT_CONTEXT)
    return done.stdout.strip() or "unknown"


def _record_context(repo: Path, config: BranchesConfig, default: str, scope: Scope) -> str:
    """The part of a record's key that names the rule: algorithm, git, scope, admission."""
    admission = json.dumps(
        [
            config.remote,
            sorted(config.integration_lines),
            list(never_candidate_patterns(config, default)),
        ],
        sort_keys=True,
    )
    digest = hashlib.sha1(admission.encode(), usedforsecurity=False).hexdigest()[:12]
    version = _git_version(str(repo)).replace(":", "_").replace(" ", "_")
    return f"{PROOF_RECORD_VERSION}:{version}:{scope.value}:{digest}"


#: Most unique commits, and most paths in all, the plain not-merged check looks at. It only
#: ever refuses, so a branch past either bound is simply walked as before.
MAX_PLAIN_NO_COMMITS: Final[int] = 20
MAX_PLAIN_NO_PATHS: Final[int] = 40


class PlainNotMerged(Exception):
    """A unique commit changes a path that no holder's history ever touched (Plan 00671).

    No holder can then carry a patch-equivalent of that commit, so the branch is not
    merged: a refusal found without walking a single holder.
    """

    def __init__(self, commit: str, path: str) -> None:
        super().__init__(f"{commit} changes {path}")
        self.commit = commit
        self.path = path

    def wording(self) -> str:
        """The refusal's tail: the commit, the path and why no holder can hold it."""
        return (
            f"not merged: {self.commit[:12]} changes {self.path}, which no holder's "
            "history touches"
        )


def _commit_paths(repo: Path, sha: str) -> list[str] | None:
    """Every path a non-merge commit changes, both sides of a rename; None when git fails."""
    done = run_git(
        repo,
        "diff-tree",
        "--no-commit-id",
        "-r",
        "-z",
        "--no-renames",
        "--root",
        "--name-only",
        sha,
        timeout=Timeout.GIT_CONTEXT,
    )
    if done.returncode != 0:
        return None
    return [path for path in done.stdout.split("\0") if path]


def _plain_not_merged(
    repo: Path, commits: Collection[str], refs: Sequence[str]
) -> PlainNotMerged | None:
    """The first unique commit whose path no ref's history touches, else None.

    ``refs`` must be a superset of every holder any proof could use. History is read with
    ``--full-history``: the default simplification hides a side-branch commit behind a
    merge that is TREESAME to the other parent, and a holder containing that commit by
    identity would be missed. Refusal-only: any doubt (git failing, an empty commit, a
    bound reached) returns None and the holders are walked.
    """
    chosen = sorted(commits)[:MAX_PLAIN_NO_COMMITS]
    changed: dict[str, list[str]] = {}
    for sha in chosen:
        paths = _commit_paths(repo, sha)
        if not paths:
            return None
        changed[sha] = paths
    budget = MAX_PLAIN_NO_PATHS
    for sha in chosen:
        for path in changed[sha][:budget]:
            seen = run_git(
                repo,
                "--literal-pathspecs",
                "rev-list",
                "-1",
                "--full-history",
                *refs,
                "--",
                path,
                timeout=Timeout.GIT_CONTEXT,
            )
            if seen.returncode != 0:
                return None
            if not seen.stdout.strip():
                return PlainNotMerged(sha, path)
        budget -= len(changed[sha][:budget])
        if budget <= 0:
            return None
    return None


@dataclass
class _ProofBudget:
    """One batch's superseded-proof budget: ``total`` seconds, ``spent`` by proofs so far."""

    total: float
    spent: float = 0.0
    #: Seconds the branches' own non-walk work took, added to the walk deadline in a
    #: ``delete-branch`` slice (see :func:`_ceiling_run`).
    credit: float = 0.0


def _out_of_time_refusal(
    name: str,
    batch_size: int,
    *,
    earlier: float,
    left: float,
    total: float,
    progress: SupersededOutOfTime | None = None,
    ceiling: float | None = None,
    bound_slices: int | None = None,
) -> str:
    """The refusal for a branch the superseded proof's budget left unjudged (GitHub #1039).

    ``bound_slices`` is set in the run's last slice, taken at the slice bound
    (:func:`slice_bound`, or the caller's slice limit when that is smaller): the branch was
    not settled within that many slices. It never says the run made no progress, because a
    run whose holders keep moving progresses in every slice and can still reach the bound.

    When the search counted its holder checks (``progress``), the refusal says how many
    are recorded against the branch's tip and the branch's shape: a re-run continues from
    there and repeats none of them, so it is never refused for time alone.

    Otherwise the budget belongs to the whole batch, so a branch whose proof began after
    earlier branches' proofs had spent some of it (``earlier`` seconds, leaving ``left`` of
    ``total``) had less than the whole. Re-running the same batch meets the same limit;
    deciding the branch on its own gives it all of ``total``. A branch whose proof had
    the whole budget gets no such advice: alone it would meet the same limit.

    ``ceiling`` is set when the slice ran at the slice ceiling (``delete-branch`` grows a
    slice up to it): a slice that long recorded nothing, so a single holder check exceeds
    it, and the refusal says so. It never blames a shared batch budget. It wins over
    ``bound_slices``: when the bound and the ceiling end the run on the same slice, the
    ceiling is the more specific true reason.
    """
    if ceiling is not None:
        shape = progress.shape if progress is not None and progress.shape else "shape not counted"
        return (
            f"{name} exceeds the slice ceiling of {ceiling:g} s: a slice at the ceiling "
            f"recorded nothing, so a single holder check ({shape}) takes longer than that "
            "and a re-run would stop here again; raise branches.delete.slice_ceiling_seconds "
            "(a project decision, since it lets one delete-branch run take longer) or prove "
            "it another way"
        )
    if bound_slices is not None:
        shape = progress.shape if progress is not None and progress.shape else "shape not counted"
        return (
            f"{name} was not settled within this run's slice bound ({bound_slices} slices): "
            f"its holder checks ({shape}) did not settle across the slices of this run, so it "
            "is refused rather than looped on; run delete-branch again (it continues from its "
            "records) or prove it another way"
        )
    if progress is not None and progress.total > 0:
        return (
            f"{name} is not yet judged: {progress.done} of {progress.total} holder checks "
            f"({progress.shape}) are recorded against its tip before this slice's time "
            "ran out; a re-run continues from there and repeats none of them, so run it "
            "again (delete-branch takes the next slice itself)"
        )
    head = (
        f"{name} is not proven held: the superseded proof ran out of its time budget "
        "before it found every commit on another branch"
    )
    if batch_size > 1 and earlier > 0:
        return (
            f"{head}; that budget is shared by this batch of {batch_size} branches, and "
            f"this branch's proof began with {left:.1f} s left of the {total:.1f} s, so "
            "it was not fully judged; decide it one branch per command for the whole "
            "budget, or prove it another way"
        )
    return f"{head}; retry, or prove it another way"


@dataclass(frozen=True)
class _Held:
    """The surviving refs that hold a branch's work: ``branches`` (bare names) and all labels.

    ``rebuilt`` names the merge commits held because each is exactly a clean re-merge of
    parents the default holds (#806); empty for a patch-equivalence proof.
    """

    branches: tuple[str, ...]
    labels: tuple[str, ...]
    rebuilt: tuple[str, ...] = ()


def read_live_tags(
    repo: Path, remote: str, *, timeout: float = Timeout.GIT_LS_REMOTE
) -> dict[str, str] | None:
    """``remote``'s tags at the commit each points to, live, or None when unreadable.

    An annotated tag is peeled to its commit. Shares :func:`live_read_run`'s cache under a
    key that cannot collide with a branch read.
    """
    reads = _RUN_READS.get()
    key = (str(repo), f"{remote}\0tags")
    if reads is not None and key in reads:
        cached = reads[key]
        return None if cached is None else cached.heads
    listing = run_git(
        repo,
        "ls-remote",
        "--tags",
        remote,
        timeout=timeout,
        env=remote_git_env(),
    )
    tags: dict[str, str] | None = None
    if listing.returncode == 0:
        tags = {}
        for line in listing.stdout.splitlines():
            sha, _, ref = line.partition("\t")
            if not ref.startswith(TAGS_PREFIX):
                continue
            tag = ref.removeprefix(TAGS_PREFIX)
            if tag.endswith(_PEELED):
                tags[tag.removesuffix(_PEELED)] = sha
            else:
                tags.setdefault(tag, sha)
    else:
        logger.warning("branch delete decision: git ls-remote --tags %s failed", remote)
    if reads is not None:
        reads[key] = None if tags is None else LiveRemote(tags, None)
    return tags


def _rev_list(repo: Path, *args: str) -> set[str] | None:
    """The commits ``git rev-list <args>`` names; None when git fails."""
    done = run_git(repo, "rev-list", *args, timeout=Timeout.GIT_CONTEXT)
    return set(done.stdout.split()) if done.returncode == 0 else None


def _all_rebuilt(repo: Path, merges: Collection[str], default_ref: str) -> bool:
    """Whether every one of ``merges`` is a clean merge of parents the default holds.

    Such a merge holds nothing a person wrote (:func:`is_clean_merge`), so the default,
    which holds both parents, holds every line of it (#806). A parent may also be another
    of ``merges`` (a chain of rebuilt merges, #1038): it is proven first, bottom up, and
    counts only once it is shown rebuilt itself, so every level gets its own tree check.
    Anything else (a parent the default lacks and no proven merge is, or a merge that is
    not clean) is not shown here and goes to the search.
    """
    pending = set(merges)
    if not pending:
        return False
    parents: dict[str, tuple[str, ...]] = {}
    for merge in pending:
        found = merge_parents(repo, merge)
        if found is None:
            return False
        parents[merge] = tuple(found)
    outside = {p for found in parents.values() for p in found if p not in pending}
    if not all(_is_ancestor(repo, p, default_ref) for p in outside):
        return False
    proven: set[str] = set()
    while pending:
        ready = {m for m in pending if all(p in proven or p in outside for p in parents[m])}
        if not ready or not all(is_clean_merge(repo, m, parents[m]) for m in ready):
            return False
        proven |= ready
        pending -= ready
    return True


def _shares_history(repo: Path, tip: str, default_ref: str) -> bool:
    """Whether ``tip`` and the default have a merge base.

    Without one (an orphan branch) ``git cherry`` compares against the default's whole
    history, so a match says nothing about the branch's work being held: never a proof.
    """
    done = run_git(repo, "merge-base", tip, default_ref, timeout=Timeout.GIT_CONTEXT)
    return done.returncode == 0 and bool(done.stdout.strip())


def _cherry(repo: Path, upstream: str, tip: str) -> tuple[set[str], set[str]] | None:
    """``git cherry``'s verdict on ``tip`` against ``upstream``: (unique ``+``, equivalent ``-``)."""
    done = run_git(repo, "cherry", upstream, tip, timeout=Timeout.GIT_CONTEXT)
    if done.returncode != 0:
        return None
    marked: dict[str, set[str]] = {"+": set(), "-": set()}
    for line in done.stdout.splitlines():
        mark, _, sha = line.partition(" ")
        if mark in marked and sha:
            marked[mark].add(sha.strip())
    return marked["+"], marked["-"]


def _verbatim_ids(repo: Path, commits: Collection[str]) -> dict[str, str] | None:
    """Each non-merge commit's whitespace-exact patch id; None when git cannot say.

    ``git cherry`` strips whitespace before comparing, which is a real change in Python or
    YAML, so equivalence is confirmed with ``git patch-id --verbatim`` (git >= 2.40).
    """
    if not commits:
        return {}
    diffs = run_git(
        repo,
        "diff-tree",
        "--stdin",
        "--root",
        "-p",
        timeout=Timeout.GIT_CONTEXT,
        stdin_text="".join(f"{sha}\n" for sha in sorted(commits)),
    )
    if diffs.returncode != 0:
        return None
    done = run_git(
        repo, "patch-id", "--verbatim", timeout=Timeout.GIT_CONTEXT, stdin_text=diffs.stdout
    )
    if done.returncode != 0:
        return None
    ids: dict[str, str] = {}
    for line in done.stdout.splitlines():
        patch_id, _, sha = line.partition(" ")
        if patch_id and sha:
            ids[sha.strip()] = patch_id
    return ids


def _exact_counterparts(repo: Path, ref: str, tip: str) -> set[str] | None:
    """Whitespace-exact patch ids of ``ref``'s commits that git marks equivalent to ``tip``'s.

    Only the commits ``git rev-list --cherry-mark`` marks ``=`` are diffed, never the whole
    ``tip..ref`` range, so the cost follows the branch's own size and not the holder's
    history. None when git cannot say.
    """
    marked = run_git(
        repo,
        "rev-list",
        "--cherry-mark",
        "--right-only",
        "--no-merges",
        f"{tip}...{ref}",
        timeout=Timeout.GIT_CONTEXT,
    )
    if marked.returncode != 0:
        return None
    equal = {
        line.removeprefix(_EQUIVALENT_MARK).strip()
        for line in marked.stdout.splitlines()
        if line.startswith(_EQUIVALENT_MARK)
    }
    ids = _verbatim_ids(repo, equal)
    return None if ids is None else set(ids.values())


def _inexact(
    repo: Path, ref: str, tip: str, equivalent: set[str], ours: Mapping[str, str] | None
) -> tuple[set[str], bool]:
    """The ``-`` commits with no whitespace-exact counterpart on ``ref``; all on doubt.

    ``ours`` is the branch's own verbatim patch ids, computed once by the caller. The flag
    is False on doubt (git could not say), so the caller never records a doubtful answer.
    """
    if not equivalent:
        return set(), True
    exact = None if ours is None else _exact_counterparts(repo, ref, tip)
    if ours is None or exact is None:
        return set(equivalent), False
    return {sha for sha in equivalent if ours.get(sha) not in exact}, True


def _local_tags(repo: Path) -> dict[str, str]:
    """Every local tag at the commit it points to (annotated tags peeled)."""
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(*objectname) %(refname)",
        TAGS_PREFIX.rstrip("/"),
        timeout=Timeout.GIT_CONTEXT,
    )
    found: dict[str, str] = {}
    if listing.returncode != 0:
        return found
    for line in listing.stdout.splitlines():
        sha, _, rest = line.partition(" ")
        peeled, _, ref = rest.partition(" ")
        found[ref.removeprefix(TAGS_PREFIX)] = peeled or sha
    return found


def _superseded(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    default_ref: str,
    batch: Collection[str],
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str],
    scope: Scope,
    deadline: float,
    clock: Callable[[], float],
    *,
    with_tags: bool = True,
    plain: PlainMode = "both",
) -> _Held | None:
    """The surviving refs holding all of ``name``'s work as patch-equivalents, or None.

    The owner's rule (issue #628): a branch whose work is held on another branch is
    removable, because as long as the work survives somewhere removing the branch is not
    destructive. Every commit of ``tip`` that the remote default lacks must be
    patch-equivalent (``git cherry <ref> <tip>`` marks it ``-``) to a commit on a
    surviving ref, the work being split across several refs when need be. ``git cherry``
    ignores whitespace, so each ``-`` commit must also match a commit of the holder under
    ``git patch-id --verbatim``; where that cannot be shown the commit is unheld.

    A surviving ref is a branch of the remote (or, for a local delete only, a tag on the
    remote: a tag is not re-read live before a remote delete), never ``name``
    itself, never a name of this removal pass (so two branches holding each other's work
    clear neither: the proof is not circular), and never a local-only ref. Its local copy
    must equal its live tip, the same live-versus-tracking rule the other proofs use. The
    remote default is such a ref too: a branch cherry-picked onto it afterwards is held.

    ``git cherry`` skips merge commits, so a merge among the unique commits is covered
    only when it is itself an ancestor of a holder: its content is then held exactly. A
    merge commit no holder contains refuses, whatever its parents' commits match, with
    one exception, checked before any search and in either scope (#806): when every
    unique commit is a merge that :func:`_all_rebuilt` shows is a clean merge of two
    parents the live remote default holds, the default holds every line, and it alone
    is the holder.

    A remote delete counts only the patch-equivalents (``-``): a commit an ordinary work
    branch merely contains is not a proof for it (only the default, a declared line or a
    ``release/*`` branch holds by ancestry, see :func:`_holder_allowed`), so there a
    merge commit counts only through that rebuilt-merge exception.

    The whole search runs inside :func:`git_deadline` (``deadline`` is an absolute reading of
    ``clock``): each git call is cut by what remains. A search the deadline cut short raises
    :class:`SupersededOutOfTime`, so the refusal says so; doubt never proves.
    """
    with git_deadline(deadline, clock):
        held = _search_holders(
            repo,
            config,
            name,
            tip,
            default_ref,
            batch,
            tracking,
            live_tips,
            scope,
            clock,
            deadline,
            with_tags=with_tags,
            plain=plain,
        )
    if held is None and clock() >= deadline:
        if plain == "only":
            # The plain pass was cut before it could answer: the branch is walked, not refused.
            raise WalkDeferred
        raise SupersededOutOfTime
    return held


def _shape_text(unique: int, merges: int, holders: int) -> str:
    """A branch's shape as a refusal words it: unique commits, merges and holders."""
    return f"{unique} unique commit(s), {merges} merge(s), {holders} holder(s)"


def _branch_shape(repo: Path, tip: str, default_ref: str, holders: int) -> str:
    """:func:`_shape_text` for ``tip``, counted outside any deadline; blank when git fails."""
    unique = _rev_list(repo, "--no-merges", tip, f"^{default_ref}")
    merges = _rev_list(repo, "--merges", tip, f"^{default_ref}")
    if unique is None or merges is None:
        return ""
    return _shape_text(len(unique), len(merges), min(holders, MAX_SUPERSEDED_HOLDERS))


def _search_holders(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    default_ref: str,
    batch: Collection[str],
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str],
    scope: Scope,
    clock: Callable[[], float],
    deadline: float,
    *,
    with_tags: bool = True,
    plain: PlainMode = "both",
) -> _Held | None:
    """:func:`_superseded`'s search; the caller bounds it with a git deadline.

    ``plain`` splits the search in two (see :data:`PlainMode`): the plain not-merged pass
    over every branch of a batch runs first, then the holder walk of the rest.
    """
    unique = _rev_list(repo, "--no-merges", tip, f"^{default_ref}")
    merges = _rev_list(repo, "--merges", tip, f"^{default_ref}")
    if unique is None or merges is None or not (unique or merges):
        return None
    if not _shares_history(repo, tip, default_ref):
        return None
    prefix = f"{_TRACKING}{config.remote}/"
    default = default_ref.removeprefix(prefix)
    skipped = {name, "HEAD", *batch}
    names = sorted(
        (h for h in live_tips if h not in skipped and live_tips[h] == tracking.get(f"{prefix}{h}")),
        key=lambda h: (h != default, h),
    )
    if not unique and default in names and _all_rebuilt(repo, merges, default_ref):
        # #806: nothing but merges the default's own commits rebuild exactly; no search.
        return _Held((default,), (f"{config.remote}/{default}",), tuple(sorted(merges)))
    candidates: list[tuple[str, str, str | None]] = [
        (f"{prefix}{h}", f"{config.remote}/{h}", h) for h in names
    ]
    # A tag is never re-read live before a remote delete, so only a local delete counts one.
    tags = read_live_tags(repo, config.remote) if scope is Scope.LOCAL and with_tags else None
    local_tags: dict[str, str] = {}
    if tags is not None:
        local = _local_tags(repo)
        local_tags = {f"{TAGS_PREFIX}{t}": local[t] for t in tags if local.get(t) == tags[t]}
        candidates += [
            (f"{TAGS_PREFIX}{t}", f"tag {t}", None) for t in sorted(tags) if local.get(t) == tags[t]
        ]
    if unique and plain != "skip":
        # Every holder any proof could use, and the batch's names too (a name of this run
        # may hold the path, which only words the refusal): a superset, so it only refuses.
        everywhere = [
            default_ref,
            *(
                f"{prefix}{h}"
                for h in sorted(live_tips)
                if h not in {name, "HEAD"} and f"{prefix}{h}" in tracking
            ),
            *(ref for ref, _label, branch in candidates if branch is None),
        ]
        plain_no = _plain_not_merged(repo, unique, list(dict.fromkeys(everywhere)))
        if plain_no is not None:
            raise plain_no
    if plain == "only":
        raise WalkDeferred
    remaining, loose_merges = set(unique), set(merges)
    branches: list[str] = []
    labels: list[str] = []
    held_ids = candidates[:MAX_SUPERSEDED_HOLDERS]
    _note_pairs(tip, (ref for ref, _label, _branch in held_ids))
    universe = frozenset(unique | merges)
    records = _RECORDS.get()
    holder_tips = {ref: tracking.get(ref) or local_tags.get(ref) for ref, _l, _b in held_ids}
    known = {
        ref: records.get(tip, ref, holder_tips[ref] or "")
        for ref, _l, _b in held_ids
        if records is not None and holder_tips[ref]
    }
    # A record stands in for a live check only to SKIP a holder that covered nothing, and
    # only when it looked at every commit this run has. A holder that covered something is
    # a hint: it is checked first, and live, since a proof never rests on a record.
    usable = {
        ref: rec for ref, rec in known.items() if rec is not None and universe <= rec.considered
    }
    hinted = [
        item for item in held_ids if usable.get(item[0]) and usable[item[0]].covered & universe
    ]
    ordered = [*hinted, *(item for item in held_ids if item not in hinted)]
    shape = _shape_text(len(unique), len(merges), len(held_ids))
    settled = 0
    ours: Mapping[str, str] | None = None
    ours_made = False
    for ref, label, branch in ordered:
        record = usable.get(ref)
        if record is not None and not record.covered & universe:
            settled += 1
            continue
        if clock() >= deadline:
            raise SupersededOutOfTime(settled, len(held_ids), shape)
        if not ours_made:
            # The branch's own patch ids are the same for every holder: diff them once.
            ours, ours_made = _verbatim_ids(repo, unique), True
        # Checked at the commit the record is keyed on, never the ref name: a holder that
        # moves after the run's snapshot must not be recorded under a tip it was not run at.
        target = holder_tips[ref] or ref
        verdict = _cherry(repo, target, tip)
        unheld = _rev_list(repo, "--merges", tip, f"^{default_ref}", f"^{target}")
        if verdict is None or unheld is None:
            continue
        plus, equivalent = verdict
        inexact, sound = _inexact(repo, target, tip, equivalent, ours)
        equivalent = equivalent - inexact
        full = set(unique & equivalent)
        if scope is Scope.LOCAL:
            # A local delete also accepts a commit the holder contains by identity.
            unequal = verdict[1] - equivalent
            full = (unique - plus - unequal) | (merges - unheld)
        if records is not None and sound and holder_tips[ref]:
            # Only a check git answered in full is recorded: a git call the deadline cut
            # fails, which leaves ``verdict``, ``unheld`` or ``sound`` saying doubt.
            records.put(tip, ref, holder_tips[ref] or "", HolderRecord(universe, full))
            # A hint is checked live again every slice, and a flush may fail: progress is
            # a check this run has not recorded, whatever the disk kept.
            _note_recorded((tip, ref, holder_tips[ref] or "", str(scope)))
        settled += 1
        covered = full & (remaining | loose_merges)
        if not covered:
            continue
        remaining -= covered
        loose_merges -= covered
        labels.append(label)
        if branch is not None:
            branches.append(branch)
        if not remaining and not loose_merges:
            return _Held(tuple(branches), tuple(labels))
    return None


def _batch_holder(
    repo: Path,
    config: BranchesConfig,
    name: str,
    tip: str,
    default_ref: str,
    batch: Collection[str],
    tracking: Mapping[str, str],
    live_tips: Mapping[str, str],
    scope: Scope,
    prefix: str,
    held_names: Collection[str],
    superseded_possible: bool,
    deadline: float,
    clock: Callable[[], float],
) -> str | None:
    """The name of this run that holds ``name``'s work, or None.

    Only worded into a refusal, never a proof: it re-runs the two holder searches without
    excluding the batch (``batch=()``), reusing :func:`_holder` and :func:`_superseded`,
    and keeps a holder only when it is a name of this run. A holder outside the run would
    already have proven the branch.
    """
    if name in held_names:
        # A checked-out branch is proven only by a declared line; its own refusal says so.
        return None
    found = _holder(repo, config, name, tip, scope, prefix, (), tracking, live_tips)
    if found is not None and found in batch:
        return found
    if not superseded_possible or clock() >= deadline:
        # Wording runs on leftover time: once it is spent, the rest go unworded quietly.
        return None
    try:
        held = _superseded(
            repo, config, name, tip, default_ref, (), tracking, live_tips, scope, deadline, clock
        )
    except (SupersededOutOfTime, PlainNotMerged) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"no in-run holder of {name} can be named (out of time, or held nowhere)",
            level=logging.DEBUG,
        )
        holders: tuple[str, ...] = ()
    else:
        holders = held.branches if held is not None else ()
    return next((b for b in holders if b in batch), None)


def _batch_holder_reason(name: str, holder: str) -> str:
    """The refusal for a name held only by another name of the same run."""
    return (
        f"{name} is held by {holder}, which is in this same run; a branch and its only "
        f"holder are never deleted together: delete {name} on its own and keep {holder}, "
        "or keep both"
    )


def _unproven_reason(
    name: str,
    scope: Scope,
    live_tips: Mapping[str, str] | None,
    batch: Collection[str],
    default_note: str | None = None,
) -> str:
    if live_tips is None:
        return f"{name} is not an ancestor of the default and the remote was not read live"
    if default_note is not None:
        return f"{name} is not proven merged: {default_note}"
    if scope is Scope.REMOTE:
        return (
            f"{name} is neither merged into the default nor held by a declared "
            "integration line or release/* branch, nor are all its commits held as "
            "patch-equivalents on other remote branches"
        )
    others = "; the other branches of this run never hold it" if len(batch) > 1 else ""
    # A branch's own remote copy never counts as a holder (see _holder), so only ANOTHER
    # live remote branch can hold it: the text must not read as "no remote copy exists".
    return (
        f"{name} is neither merged into the default nor held by another live remote "
        f"branch{others}"
    )


def _read_oid(path: Path, ref: str) -> str | None:
    found = run_git(path, "rev-parse", "--verify", "--quiet", ref, timeout=Timeout.GIT_CONTEXT)
    text = found.stdout.strip()
    return text if found.returncode == 0 and text else None


def detach_for_delete(repo: Path, decision: DeleteDecision) -> str | None:
    """Detach the worktree holding an allowed branch at the same commit; None, or why not.

    Only an allowed decision carrying a ``checkout`` is acted on; the decision allows a
    checked-out branch only on a default proof or a pushed, declared integration line
    holding it, so either proof qualifies here. HEAD must still
    be the branch tip and the tree still clean; no file is touched. The caller decides
    again afterwards, so a change after the detach deletes nothing.
    """
    del repo
    path = decision.checkout
    if path is None or decision.tip is None:
        return "nothing to detach"
    if not decision.allowed or decision.proof not in ("default", "holder"):
        return "only a branch the delete decision allows is detached"
    if _read_oid(path, f"{HEADS_PREFIX}{decision.name}") != decision.tip:
        return "the branch moved since it was proven"
    if _read_oid(path, "HEAD") != decision.tip or not _tree_is_clean(path):
        return "the worktree changed since it was proven"
    return _detach_at(path, decision.tip)


def _detach_at(path: Path, tip: str) -> str | None:
    """``git switch --detach <tip>`` in ``path`` and check it took; None, or why not."""
    switched = run_git(path, "switch", "--detach", tip, timeout=Timeout.GIT_WORKTREE_SWITCH)
    if switched.returncode != 0:
        return f"git refused to detach {path}: {switched.stderr.strip()}"
    still_on = run_git(path, "symbolic-ref", "--quiet", "HEAD", timeout=Timeout.GIT_CONTEXT)
    if still_on.returncode == 0 or _read_oid(path, "HEAD") != tip:
        return f"{path} changed after the detach"
    return None


def reattach_worktree(path: Path, branch: str, tip: str | None) -> str | None:
    """Put ``path`` back on ``branch`` after a detach whose delete did not complete.

    The tree was clean and the branch ref was kept, so ``git switch <branch>`` touches
    no file. ``tip`` is the commit the detach left HEAD at; the switch happens only while
    HEAD is still detached at exactly that commit. A commit made in the window would be
    left reachable from the reflog alone, and a worktree moved to another branch would be
    moved back, so either is left as it is. None when the worktree is on the branch
    again, else why it is not.
    """
    if tip is None:
        return f"{path} was left as it is: the commit the detach left it at is unknown"
    still_on = run_git(path, "symbolic-ref", "--quiet", "HEAD", timeout=Timeout.GIT_CONTEXT)
    if still_on.returncode == 0 or _read_oid(path, "HEAD") != tip:
        return f"{path} moved on after the detach, so it was left as it is"
    switched = run_git(path, "switch", branch, timeout=Timeout.GIT_WORKTREE_SWITCH)
    if switched.returncode != 0:
        return (
            f"{path} is still detached and could not be put back on {branch}: "
            f"{switched.stderr.strip() or 'no detail'}"
        )
    return None


def undo_detach_note(path: Path, branch: str, tip: str | None) -> str:
    """Re-attach ``path`` to ``branch`` after a failed delete; a note to append to a report.

    The one undo every route that detaches uses (GitHub #833), so no worktree is left
    detached by a delete that did not complete. ``tip`` is the commit the detach left
    HEAD at (see :func:`reattach_worktree`).
    """
    failure = reattach_worktree(path, branch, tip)
    if failure is None:
        return f"; {path} was put back on {branch}"
    logger.warning("%s", failure)
    return f"; {failure}"


@dataclass(frozen=True)
class HolderJudgement:
    """The verdict on a voted delete's holder worktree: why not, or what to warn about."""

    #: Why the worktree may not be detached; None when it may.
    refusal: str | None = None
    #: Things the user should know although the delete may go ahead.
    warnings: tuple[str, ...] = ()


def judge_worktree_holder(repo: Path, path: Path) -> HolderJudgement:
    """Judge the worktree ``path`` for a voted delete; the dry run and the delete share it.

    Only a worktree with no change, nothing staged and no untracked file (ignored files
    do not count) that no process works in, holds a file of open or names in its command
    line is touched. A refusal NAMES each holder (pid and program), or the reason liveness
    is unknown. The holders are those ``scratch_archive_facts.entry_holders`` finds: what
    runs now. The record of a background command is not read, because it outlives the
    command (GitHub #1126). A process whose working directory cannot be read
    (``reading.unreadable``) is warned about, not refused on (GitHub #868), because this
    delete only detaches a clean worktree and puts it back if the delete fails. A process
    table nothing could be read from still refuses.
    """
    # Function-local: the scratch modules import the daemon package at load time.
    from claude_code_hooks_daemon.core.scratch_archive_facts import entry_holders
    from claude_code_hooks_daemon.core.scratch_liveness import (
        checkout_owner_uids,
        read_process_cwds,
    )

    status = run_worktree_status(run_git, path)
    if status.returncode == GIT_TIMED_OUT:
        return HolderJudgement(
            f"worktree {path} could not be checked: git status timed out, the second time "
            f"after {Timeout.GIT_WORKTREE_STATUS_RETRY} seconds. That says nothing about its "
            "files; run the same command again when the host is less busy"
        )
    if status.returncode != 0:
        detail = status.stderr.strip() or f"exit status {status.returncode}"
        return HolderJudgement(f"worktree {path} could not be checked: git status failed: {detail}")
    if status.stdout.strip():
        return HolderJudgement(
            f"worktree {path} is dirty: it has tracked changes, staged files or untracked files"
        )
    reading = read_process_cwds(checkout_owners=checkout_owner_uids(repo, path))
    holders = entry_holders(
        path.name,
        root=path.parent.resolve(),
        relative_root=None,
        reading=replace(reading, unreadable=()),
    )
    if holders.held:
        return HolderJudgement(f"worktree {path} is in use: {holders.describe()}")
    if reading.unreadable:
        pids = ", ".join(str(pid) for pid in reading.unreadable)
        noun = "process" if len(reading.unreadable) == 1 else "processes"
        return HolderJudgement(
            warnings=(
                f"{noun} {pids} could not be read, so {path} was judged on the processes "
                "that could be",
            )
        )
    return HolderJudgement()


def detach_worktree_at(path: Path, branch: str, tip: str) -> str | None:
    """Detach ``path`` at ``tip`` while it is still on ``branch`` at ``tip``; None, or why not."""
    if _read_oid(path, f"{HEADS_PREFIX}{branch}") != tip:
        return f"{branch} moved since it was proven"
    if _read_oid(path, "HEAD") != tip:
        return f"worktree {path} is no longer at the proven tip"
    return _detach_at(path, tip)
