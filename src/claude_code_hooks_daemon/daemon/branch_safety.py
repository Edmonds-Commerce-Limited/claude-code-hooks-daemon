"""Deterministic proof engine for safe local-branch deletion (Plan 00206).

``destructive_git`` blocks the force branch delete because it destroys a branch
without checking anything. Git's own safe delete refuses any branch whose tip is
not an ancestor of a protected ref — which, after a history rewrite, is *every*
branch. Between the two sits a large class of branches that legitimately need
deleting and have no route to it but escalation to a human.

This module supplies the missing route. It never relaxes the guard: it performs
strictly MORE verification than the flag it replaces, refuses by default, and
deletes only what it can positively prove is recoverable.

The ancestry proof and the remote-held proof are the only ones that delete:

``merged``
    The tip is an ancestor of the protected ref. Nothing can be lost. This is
    what git's own safe delete proves.

``remote-held``
    The remote holds the tip, or a descendant of it, under a ref this clone does
    not fetch.

``unproven``
    Everything else. Reported with the files whose CONTENT exists nowhere else,
    so the decision is informed rather than blind.

The proof is deliberately blob identity and never path presence. A path
existing in the protected ref's history says nothing about the content at that
path, so a path-level tier could approve a deletion that destroys the only copy
of a file version. Path-level uniqueness is still reported, but only as context
— a new path whose bytes already exist upstream loses nothing, and conflating
the two makes an alarming path count look like data loss when it is not.
"""

from __future__ import annotations

import logging
import shlex
import subprocess  # nosec B404 - trusted system tool (git), list form, no shell
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from claude_code_hooks_daemon.config.models import BranchDeleteConfig, BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_records
from claude_code_hooks_daemon.core.branch_delete_decision import (
    OWN_COPY_TIER,
    DeleteDecision,
    ProofSession,
    Scope,
    decide_deletions,
    declared_line_holder,
    detach_worktree_at,
    has_no_remote,
    judge_worktree_holder,
    proof_run,
    slice_bound,
    standard_refusals,
    undo_detach_note,
)
from claude_code_hooks_daemon.core.branch_delete_exec import delete_local_branch
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.core.worktree_side import MetaBranch, resolve_meta_branch
from claude_code_hooks_daemon.utils.cli_command import (
    WHOLE_REAP_DOES,
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    AGENT_BRANCH_PREFIX,
    GIT_COMMAND_ERRORS,
    HEADS_PREFIX,
    branch_ref,
    parse_worktree_porcelain,
    run_git,
    strip_branch_ref,
)
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import (
    LazyRemoteRefs,
    RemoteRefs,
    RemoteSource,
    made_listing,
    resolve_source,
)

if TYPE_CHECKING:
    # ``branch_reject`` is a large module only the no-value removal route needs, and this
    # module is on the daemon's start path through the handlers; each use imports it locally.
    from claude_code_hooks_daemon.core.branch_reject import RejectRoute, RemovalApproval

logger = logging.getLogger(__name__)

# Proof tiers, strongest first.
TIER_MERGED = "merged"
TIER_UNPROVEN = "unproven"
#: The remote holds the tip, or a descendant of it, under a ref this clone does not
#: fetch (an archive namespace). Proved by ONE ``ls-remote`` the explicit command
#: makes; never reached from a hook path (issue #166).
TIER_REMOTE_HELD = "remote-held"
#: Merged into the protected ref, but AHEAD of its own remote-tracking ref.
#: Same ancestry proof as ``merged``; a separate tier only because git's safe
#: delete refuses it, so it needs a different flag and a different explanation
#: (Plan 00249).
TIER_MERGED_UNPUSHED = "merged-unpushed"
#: Merged into the protected ref, has NO upstream, and is not an ancestor of
#: ``HEAD`` — so git measures it against HEAD and refuses. Same ancestry proof as
#: ``merged`` again; a THIRD name rather than a widened ``merged-unpushed``
#: because no push is involved and saying otherwise would be the kind of
#: inaccurate label this tier exists to remove (Plan 00253).
TIER_MERGED_NOT_IN_HEAD = "merged-not-in-head"

#: Tiers whose every commit is reachable from the protected ref: a delete at one of
#: these reports its holder and prints no restore command.
MERGED_TIERS = frozenset({TIER_MERGED, TIER_MERGED_UNPUSHED, TIER_MERGED_NOT_IN_HEAD})

# Blocking preconditions. A refusal is absolute — no tier is computed.
REFUSAL_CURRENT_BRANCH = "current-branch"
REFUSAL_WORKTREE = "checked-out-in-worktree"
REFUSAL_PROTECTED = "protected-branch"
REFUSAL_NOT_A_BRANCH = "not-a-local-branch"
REFUSAL_UNMERGED_LINE = "integration-line-unmerged"

# Branch names never deletable by this command regardless of proof. The model
# default of `branches.protected_names` is the single source (Plan 00558).
DEFAULT_PROTECTED_NAMES: tuple[str, ...] = tuple(BranchesConfig().protected_names)

# The ref every proof is measured against.
DEFAULT_PROTECTED_REF = "main"

# ``git cherry`` marks a commit whose patch-id is absent upstream with this.
_CHERRY_UNIQUE_MARKER = "+"

# ``git ls-tree`` emits "<mode> <type> <sha>\t<path>" — three metadata fields
# before the tab.
_LS_TREE_META_FIELDS = 3

# The reference git's safe delete falls back to when a branch has no upstream.
# Named because `_tier_for_merged_branch` compares against it to decide WHICH
# refusal reason to report, and the two must not drift apart.
_HEAD_REF = "HEAD"

# `core.quotePath` defaults to ON, so `ls-tree` emits `"caf\303\251.txt"` while
# `rev-list --objects` emits the raw bytes. The two are set-differenced against
# each other, so for ANY non-ASCII path they could never match and the "N path(s)
# are new" count was wrong (Plan 00253 finding F). Disabling it on the `ls-tree`
# side makes both listings speak the same language. Verified by execution: the two
# outputs are byte-identical with this set.
_NO_QUOTE_PATH: tuple[str, ...] = ("-c", "core.quotePath=false")

#: Abbreviation width for shas quoted in a blocker. Full shas make the message
#: unreadable; git's own default short form is this long.
_SHA_DISPLAY_LEN = 7

#: Appended when a branch moved between its proof and its delete. Deliberately
#: NOT `_REFUSAL_DIAGNOSIS`: that one tells the reader our model of git's delete
#: rule disagreed with git and sends them to inspect the predicate. This is an
#: ordinary concurrent edit — the predicate was correct when it ran — so pointing
#: at the predicate would aim them at the wrong thing entirely.
#:
#: Says "changed", not "advanced": a peer that DELETES the branch mid-run reaches
#: this same path, and "advanced" would have been simply false there. Found by
#: exercising that branch of the guard rather than by reading it.
_MOVED_TIP_DIAGNOSIS = (
    "Another process changed this branch after it was proved safe, so the proof no "
    "longer describes it. Nothing was deleted for this branch. Re-run to "
    "reclassify against the current tip; do not force the delete to get past it."
)

# Appended to every "git refused the delete" blocker. Once the predicate mirrors
# git's rule on BOTH axes (Plan 00249 upstream, Plan 00253 HEAD), a refusal at
# this point means our model of git's own rule disagreed with git — and there are
# exactly two ways that happens. Reporting the FACT without the DIAGNOSIS makes
# every occurrence a puzzle instead of a bug report, so the text names both causes
# and how to tell them apart.
#
# The concurrent case is REPRODUCED, not theorised: advancing a branch with an
# unmerged commit between `classify_branch` and the delete makes git refuse, and
# the proof describes the tip before that commit existed. That is why the advice
# is to re-run rather than to force.
#
# Plan 00254 narrowed which causes can still reach here. `tip_moved_since_proof`
# now checks the BRANCH's own sha before git is asked, so a moved branch is
# normally refused earlier with `_MOVED_TIP_DIAGNOSIS` instead — it can only reach
# git's refusal by moving inside the residual window between that check and the
# delete. A moved UPSTREAM is not covered by that check at all (it compares the
# branch, not its remote-tracking ref), so it remains a live cause here.
_REFUSAL_DIAGNOSIS = (
    "This means our model of git's delete rule disagreed with git. Either its "
    "UPSTREAM moved since this branch was classified — or the branch itself did, in "
    "the moment between the tip re-check and this delete — which means a concurrent "
    "agent in this checkout, so re-run. Otherwise this is a gap in the "
    "daemon's predicate and is worth reporting upstream. Do not force the delete to "
    "get past it."
)


def tip_moved_since_proof(repo: Path, classification: BranchClassification) -> str | None:
    """A blocker if the branch no longer points where its proof was made, else None.

    A tier is a statement about a COMMIT, not about a name, so it expires the
    instant the branch moves. Between the proof and the delete there is a real
    window: a commit arriving inside it is not covered by the proof, and on the
    four tiers that force the delete git checks nothing, so the loss is
    silent (Plan 00254).

    Applied to EVERY tier rather than only the forcing ones. "Never delete a ref
    whose value differs from the one the proof was made against" needs no reader to
    know which tiers force, and on ``merged`` it replaces git's generic "not fully
    merged" with a message naming both shas.

    This is an early, friendly report only. It does not close the window: the delete
    itself is :func:`delete_local_branch`, a compare-and-delete on the proven commit
    that also makes the worktree and symref checks immediately before it.
    """
    if not classification.tip:
        return None
    current = _git(repo, "rev-parse", branch_ref(classification.name), check=False)
    now = current.stdout.strip() if current.returncode == 0 else ""
    if now == classification.tip:
        return None
    return (
        f"{classification.name}: the branch moved after it was proved safe — "
        f"classified against {classification.tip[:_SHA_DISPLAY_LEN]}, "
        f"now at {now[:_SHA_DISPLAY_LEN] or '(no longer a branch)'}"
        f"\n      {_MOVED_TIP_DIAGNOSIS}"
    )


_REFUSAL_DETAIL = {
    REFUSAL_CURRENT_BRANCH: "is the currently checked-out branch",
    REFUSAL_WORKTREE: "is checked out in a linked worktree",
    REFUSAL_PROTECTED: "is a protected branch name",
    REFUSAL_NOT_A_BRANCH: "does not resolve to a local branch",
}
_PROTECTED_SETTINGS = (
    " (the default branch, or a name in branches.protected_names or branches.exempt)"
)

_TIER_DETAIL = {
    TIER_MERGED: "tip is an ancestor of the protected ref — nothing can be lost",
    TIER_MERGED_UNPUSHED: (
        "tip is an ancestor of the protected ref — nothing can be lost — but the "
        "branch is ahead of its own upstream, so git's safe delete refuses it "
        "until those commits are pushed; deleting is still lossless because they "
        "are already in the protected ref"
    ),
    TIER_MERGED_NOT_IN_HEAD: (
        "tip is an ancestor of the protected ref — nothing can be lost — but it "
        "has no upstream and is not an ancestor of the checked-out HEAD, which is "
        "what git's safe delete measures it against, so git refuses it; deleting "
        "is still lossless because every commit is already in the protected ref"
    ),
    TIER_REMOTE_HELD: (
        "the live remote holds this tip: on another branch, or on the branch's own "
        "remote copy at exactly this tip"
    ),
}


@dataclass(frozen=True)
class BranchClassification:
    """The verdict for one branch, carrying the evidence behind it."""

    name: str
    tier: str | None = None
    refusal: str | None = None
    unique_paths: tuple[str, ...] = ()
    content_unique_paths: tuple[str, ...] = ()
    unique_commits: int = 0
    detail: str = ""
    #: The sha this verdict was proved against, "" when the branch does not
    #: resolve. A proof is a statement about a COMMIT, so it expires the moment
    #: the branch moves — `delete_branches` re-reads this before deleting.
    tip: str = ""
    #: The target ref that proved a merged tier, e.g.
    #: ``refs/heads/main`` or ``refs/heads/release/x``; "" otherwise.
    proven_against: str = ""
    #: ``<remote>: <ref>`` that proved ``remote-held``; "" otherwise.
    held_by: str = ""
    #: ``<remote>/<name>`` when the branch's own remote copy is live and holds this tip
    #: (equal to it, or descending from it); "" otherwise. Wording on an unproven verdict:
    #: only a copy at EXACTLY the tip proves anything (``remote-held``), and then
    #: ``held_by`` says so; a copy that is merely ahead is named here and proves nothing.
    own_remote_copy: str = ""

    @property
    def delete_report_line(self) -> str:
        """``<branch> at <short tip>, held by <ref>``: what a merged delete reports.

        It is a record of what went and where its content is, never a command that
        brings the branch back.
        """
        if self.proven_against:
            holder = self.proven_against.removeprefix("refs/heads/").removeprefix("refs/remotes/")
        elif self.held_by:
            holder = self.held_by  # ``<remote>: <ref>``, kept as proven
        else:
            holder = "the protected ref"
        return f"{self.name} at {self.tip[:12]}, held by {holder}"

    @property
    def is_safe(self) -> bool:
        """True only when a proof tier was reached and nothing refused it."""
        return self.refusal is None and self.tier in (
            TIER_MERGED,
            TIER_MERGED_UNPUSHED,
            TIER_MERGED_NOT_IN_HEAD,
            TIER_REMOTE_HELD,
        )


@dataclass(frozen=True)
class DeletionReport:
    """The outcome of a delete request across every requested branch."""

    classifications: tuple[BranchClassification, ...] = ()
    deleted: tuple[str, ...] = ()
    refused: bool = False
    blockers: tuple[str, ...] = field(default_factory=tuple)
    #: Things to tell the user although nothing refused (a holder process that could not be read).
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def _deleted_with_tip(self, *, merged: bool) -> list[BranchClassification]:
        """Deleted classifications that carry a tip, split by merged tier or any other."""
        by_name = {c.name: c for c in self.classifications}
        found = (by_name.get(name) for name in self.deleted)
        return [c for c in found if c is not None and c.tip and (c.tier in MERGED_TIERS) is merged]

    @property
    def restore_commands(self) -> tuple[str, ...]:
        """One ``git branch <name> <sha>`` per deleted branch whose tier is not a merged one.

        The machine-written record of what each such delete removed: its content is held
        by a copy, a patch or a net change (or by no ref, for a no-value verdict), so
        this is a pointer back to the exact tip, valid while git still holds the commit.
        A merged delete gets none: see :attr:`report_lines`.
        """
        return tuple(
            f"git branch {shlex.quote(c.name)} {c.tip}"
            for c in self._deleted_with_tip(merged=False)
        )

    @property
    def report_lines(self) -> tuple[str, ...]:
        """One line per merged delete: the branch, its short tip, and the ref that holds it.

        There is no restore command: every commit of a merged branch is reachable from
        the ref named, so the line is a record of what went, not a way back.
        """
        return tuple(c.delete_report_line for c in self._deleted_with_tip(merged=True))


def _git(
    repo: Path,
    *args: str,
    check: bool = True,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run git in ``repo`` on a budget sized for object walks.

    SECURITY: fixed argv list, never a shell string, and the binary is the
    trusted system git. Branch names arrive as separate argv entries so a name
    containing shell metacharacters cannot be interpreted.

    The budget is NOT ``run_git``'s default. Everything here walks objects —
    ``cherry`` computes a patch-id per commit, ``rev-list --objects`` and
    ``ls-tree -r`` enumerate every tree and blob in a ref — so the cost scales
    with the repository, and a five-second hook-context budget turns a large repo
    into a ``CalledProcessError`` (Plan 00248 F1). The default is the base scaled
    by host load up to ``Timeout.GIT_BRANCH_SAFETY_MAX``, because a timeout is a
    hard failure here (Plan 00474 N622). ``timeout`` is overridable per call.
    """
    if timeout is None:
        timeout = _safety_timeout()
    result = run_git(repo, *args, timeout=timeout)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode, result.args, result.stdout, result.stderr
        )
    return result


def current_branch(repo: Path) -> str | None:
    """Return the checked-out branch name, or None on a detached HEAD."""
    result = _git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    name = result.stdout.strip()
    return name or None


def local_branches(repo: Path) -> set[str]:
    """Every local branch name in ``repo``.

    Uses the FULL refname and strips the prefix, never ``%(refname:short)``.
    ``:short`` yields the shortest UNAMBIGUOUS name, so a branch that shares its
    name with a tag comes back as ``heads/<name>`` — the caller then fails to find
    ``<name>``, and ``delete-branch`` reports "does not resolve to a local branch"
    about a branch that plainly exists. Fail-safe but false, and it made the
    command unusable for such a branch (found by executing the ambiguity, Plan
    00254; ``worktree_branches`` below already read the full refname).
    """
    result = _git(repo, "for-each-ref", "--format=%(refname)", "refs/heads")
    return {strip_branch_ref(line) for line in result.stdout.splitlines() if line}


def _safe_delete_reference(repo: Path, name: str) -> str:
    """The ref ``git branch -d`` will measure ``name`` against.

    Git applies ONE rule with two references, and which one it picks is not a
    preference — it is exclusive. Established by executing real git rather than
    read off the documentation (Plan 00253):

    - an upstream that RESOLVES is used on its own, and ``HEAD`` is then
      irrelevant: a branch level with ``origin/<name>`` is deleted with only a
      "has been merged to" warning even when it is absent from ``HEAD``;
    - with no resolvable upstream, ``HEAD`` is the sole reference — including a
      DETACHED ``HEAD``, which refuses exactly as an attached one does.

    Returning the ref rather than a boolean keeps that choice in one place, so
    the caller cannot accidentally answer a different question from git's.
    """
    upstream = _git(
        repo,
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        f"{name}@{{upstream}}",
        check=False,
    )
    tracking = upstream.stdout.strip() if upstream.returncode == 0 else ""
    # `HEAD` resolves on a detached HEAD too, so one expression covers both.
    return tracking or "HEAD"


def _tier_for_merged_branch(repo: Path, name: str) -> str:
    """Which ``merged`` tier applies, given what git's safe delete will accept.

    Ancestry to the protected ref has already settled SAFETY. This settles only
    which FLAG git will accept, so the dry run can state what the real run will
    do — the whole point of Plan 00249, extended in Plan 00253 to the reference
    git actually uses.

    The uncovered case that made this necessary: a branch merged into ``main``
    with no upstream, while ``HEAD`` sits on another branch. The previous code
    returned "git will accept it" for every upstream-less branch, reasoning that
    git falls back to ``HEAD`` and the caller's ancestry proof covers that. It
    does not — the caller's proof is against ``protected_ref``, which is not
    ``HEAD`` whenever another branch is checked out. So ``--dry-run`` promised a
    delete the real run could not perform, which is precisely the contradiction
    Plan 00249 existed to remove, on the other axis of git's single rule.
    """
    reference = _safe_delete_reference(repo, name)
    accepted = _git(repo, "merge-base", "--is-ancestor", branch_ref(name), reference, check=False)
    if accepted.returncode == 0:
        return TIER_MERGED
    # Name the ACTUAL reason git will refuse. "unpushed" is true only when an
    # upstream exists; claiming it for the HEAD case would put a wrong
    # explanation in front of a user, which is the defect, not a rounding error.
    return TIER_MERGED_UNPUSHED if reference != _HEAD_REF else TIER_MERGED_NOT_IN_HEAD


def worktree_branches(repo: Path) -> set[str]:
    """Branch names checked out in any linked worktree (including the main one).

    A branch checked out elsewhere cannot be deleted, and discovering that by
    letting git fail would conflate it with every other failure.
    """
    result = _git(repo, "worktree", "list", "--porcelain")
    names: set[str] = set()
    for line in result.stdout.splitlines():
        if line.startswith("branch "):
            ref = line.split(" ", 1)[1].strip()
            names.add(ref.removeprefix("refs/heads/"))
    return names


#: A symbolic HEAD file's prefix: ``ref: refs/heads/<name>``.
_SYMREF_PREFIX = "ref: "


class GitOutcome(Protocol):
    """The three fields the holder checks read off a finished git command.

    Structural, so a caller's runner need not return a ``CompletedProcess``
    (``core.worktree_reaping.GitResult`` has the same shape).
    """

    returncode: int
    stdout: str
    stderr: str


#: A caller's own git runner, ``(cwd, *args, timeout=...) -> GitOutcome``.
GitRunner = Callable[..., GitOutcome]


def _holder_git(
    repo: Path, *args: str, run_fn: GitRunner | None, timeout: float | None
) -> GitOutcome:
    """Run one of the holder checks' git calls: the caller's runner when given, else :func:`_git`.

    A caller that removed a worktree through its own runner must ask the SAME runner
    whether the branch is still held, or the answer describes a different git.
    """
    if run_fn is None:
        return _git(repo, *args, check=False, timeout=timeout)
    return run_fn(repo, *args, timeout=_safety_timeout() if timeout is None else timeout)


def _listed_holder(
    repo: Path, name: str, *, timeout: float | None = None, run_fn: GitRunner | None = None
) -> str | None:
    """The ``git worktree list`` record holding ``name``, locked and prunable included."""
    listing = _holder_git(repo, "worktree", "list", "--porcelain", run_fn=run_fn, timeout=timeout)
    if listing.returncode != 0:
        return f"could not list the worktrees: {listing.stderr.strip() or 'no detail'}"
    for record in parse_worktree_porcelain(listing.stdout):
        if record.branch != name:
            continue
        state = " (prunable: its directory is gone from here)" if record.prunable else ""
        state += " (locked)" if record.locked else ""
        return f"{name} is checked out in the worktree {record.path}{state}"
    return None


def _admin_dir_holder(admin: Path, name: str) -> str | None:
    """Why the worktree admin dir ``admin`` holds ``name``; None when it does not.

    Read from disk, because git's own checks trust ``git worktree list``, which an
    admin dir that lost its ``gitdir`` file (missing or empty) is absent from. Two
    kinds of record:

    - the dir's own ``HEAD`` naming ``refs/heads/<name>``. That worktree still
      works, so a delete leaves it on an unborn branch whose next commit has no
      parent. The main checkout's HEAD (the common dir) counts too;
    - a rebase or bisect with HEAD detached, which ``worktree list`` has no
      ``branch`` line for, yet git refuses to force-delete the branch and the
      operation writes it back at the end: ``rebase-merge`` or ``rebase-apply``
      ``/head-name`` (full ref), ``rebase-merge/update-refs`` (every third line a
      full ref) and ``BISECT_START`` (short name). A merge, cherry-pick or revert
      keeps HEAD attached, so the ``branch`` line already covers it.

    Raises ``OSError`` for a file it cannot read; the caller turns that into a refusal.
    """
    ref = branch_ref(name)
    head = _read_state_file(admin / "HEAD")
    if head is not None and head.strip() == f"{_SYMREF_PREFIX}{ref}":
        return f"{name} is checked out by the worktree recorded at {admin}"
    for state in ("rebase-merge", "rebase-apply"):
        head_name = _read_state_file(admin / state / "head-name")
        if head_name is not None and head_name.strip() == ref:
            return f"{name} is being rebased in the worktree recorded at {admin}"
    update_refs = _read_state_file(admin / "rebase-merge" / "update-refs")
    if update_refs is not None and ref in update_refs.splitlines()[::3]:
        return f"{name} is being rebased (--update-refs) in the worktree at {admin}"
    bisect = _read_state_file(admin / "BISECT_START")
    if bisect is not None and branch_ref(bisect.strip().removeprefix("refs/heads/")) == ref:
        return f"{name} is being bisected in the worktree recorded at {admin}"
    return None


def _admin_holder(
    repo: Path, name: str, *, timeout: float | None = None, run_fn: GitRunner | None = None
) -> str | None:
    """The worktree admin dir (the common dir included) holding ``name``; None if none.

    One pass over the common dir and ``worktrees/*``, asking :func:`_admin_dir_holder`
    of each.

    Fails closed: an unreadable git dir, admin dir or state file, one that is not
    UTF-8 included, is returned as a reason. Such a file could name any branch, so
    it refuses every branch rather than crashing the caller.
    """
    common = _holder_git(
        repo,
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
        run_fn=run_fn,
        timeout=timeout,
    )
    if common.returncode != 0:
        return f"could not read the git dir to look for worktrees: {common.stderr.strip()}"
    common_dir = Path(common.stdout.strip())
    try:
        linked = common_dir / "worktrees"
        admin_dirs = [common_dir]
        if linked.is_dir():
            admin_dirs += sorted(p for p in linked.iterdir() if p.is_dir())
        for admin in admin_dirs:
            held = _admin_dir_holder(admin, name)
            if held is not None:
                return held
    except OSError as exc:
        return f"could not read the worktree records under {common_dir}: {exc}"
    return None


def checked_out_refusal(
    repo: Path, name: str, *, timeout: float | None = None, run_fn: GitRunner | None = None
) -> str | None:
    """Why a worktree holds ``name`` so it must not be deleted; None when none does.

    The one check every branch delete in this module makes, at classification and
    again immediately before the delete itself, so no route can remove a branch a
    worktree has checked out. Three sources, any one refuses:

    - ``git worktree list``: every record naming the branch, a ``locked`` and a
      ``prunable`` one included. A prunable record is kept: its directory is gone
      from THIS side, which on a checkout shared between a host and a container is
      a live worktree on the other side (Plan 00646), and git itself refuses it;
    - every admin dir's HEAD file read from disk, which the listing and git's own
      delete check both miss when ``gitdir`` is lost;
    - a rebase or bisect holding it with HEAD detached;

    the last two in one pass over the admin dirs (:func:`_admin_holder`).

    ``timeout`` bounds each of the two git calls (default: the branch-safety
    budget). A call that times out is a failed call, which is a refusal, so a
    short budget can only refuse a delete, never allow one.

    ``run_fn`` replaces the git runner for both calls (default: this module's own).
    """
    return _listed_holder(repo, name, timeout=timeout, run_fn=run_fn) or _admin_holder(
        repo, name, timeout=timeout, run_fn=run_fn
    )


def _has_merge_commits(repo: Path, target: str, tip: str) -> bool | None:
    """Whether ``target..tip`` holds a merge commit; None when git fails.

    ``git cherry`` never lists merges, so content a merge adds (a conflict
    resolution, an "evil merge") is invisible to patch-ids; a range holding one
    is never patch-equivalent (Plan 00558, the same rule the inventory applies).
    """
    result = _git(repo, "rev-list", "--merges", f"{target}..{tip}", check=False)
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def matches_any_glob(name: str, patterns: Sequence[str]) -> bool:
    """Whether a branch name matches any glob; ``*`` spans ``/``.

    A plain name is a glob that matches only itself (git forbids ``*``, ``?``
    and ``[`` in branch names), so a list of literal protected names keeps its
    exact-match meaning. One definition for the inventory and the delete
    refusal, so ``release/*`` cannot mean two things (Plan 00558).
    """
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def cherry_unique_shas(
    repo: Path, upstream: str, head: str, *, timeout: float | None = None
) -> list[str] | None:
    """Commits on ``head`` whose patch-id is absent from ``upstream``; None when git fails.

    The patch-equivalence step of the branch inventory and of
    :func:`classify_branch` (Plan 00558). It fails CLOSED: a failed ``git
    cherry`` is None, never an empty list, so a caller cannot read "git broke"
    as "nothing is unique".
    """
    result = _git(repo, "cherry", upstream, head, check=False, timeout=timeout)
    if result.returncode != 0:
        return None
    return [
        line.split()[1]
        for line in result.stdout.splitlines()
        if line.startswith(_CHERRY_UNIQUE_MARKER) and len(line.split()) > 1
    ]


def _paths_in_tree(repo: Path, ref: str) -> set[str]:
    """Every path present in ``ref``'s tip tree.

    Emitted UNQUOTED so it is comparable with :func:`_paths_in_history`, which
    reads ``rev-list --objects`` — see :data:`_NO_QUOTE_PATH`.
    """
    result = _git(repo, *_NO_QUOTE_PATH, "ls-tree", "-r", "--name-only", ref, check=False)
    return {line for line in result.stdout.splitlines() if line}


def _blobs_in_tree(repo: Path, ref: str, *, check: bool = False) -> dict[str, str]:
    """Map every path in ``ref``'s tip tree to its blob sha.

    Blob sha IS content identity in git: two files with the same sha are
    byte-identical no matter where they sit or how they got there. The sha is what
    the safety proof rests on, so quoting cannot affect the VERDICT — but these
    paths are also printed to a human deciding whether to abandon work, so they
    are emitted unquoted too (:data:`_NO_QUOTE_PATH`).
    """
    result = _git(repo, *_NO_QUOTE_PATH, "ls-tree", "-r", ref, check=check)
    blobs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        if len(parts) == _LS_TREE_META_FIELDS and parts[1] == "blob" and path:
            blobs[path] = parts[2]
    return blobs


def reachable_object_shas(repo: Path, ref: str) -> set[str]:
    """Every object sha reachable from ``ref``, including long-deleted blobs."""
    result = _git(repo, "rev-list", "--objects", ref, check=False)
    shas: set[str] = set()
    for line in result.stdout.splitlines():
        sha = line.partition(" ")[0]
        if sha:
            shas.add(sha)
    return shas


def _paths_in_history(repo: Path, ref: str) -> set[str]:
    """Every path that has EVER existed anywhere in ``ref``'s history.

    ``rev-list --objects`` emits ``<sha> <path>`` for every tree and blob
    reachable from the ref, which covers paths deleted long ago — the tip tree
    alone would report them as unique to the branch.
    """
    result = _git(repo, "rev-list", "--objects", ref, check=False)
    paths: set[str] = set()
    for line in result.stdout.splitlines():
        _, _, path = line.partition(" ")
        if path:
            paths.add(path)
    return paths


def content_unique_paths_of(repo: Path, tip_ref: str, reachable: set[str]) -> tuple[str, ...]:
    """Paths of ``tip_ref``'s tree whose blob is absent from ``reachable`` (sorted).

    Empty means every file version on the branch is byte-identical to one still
    reachable from the protected refs. That alone proves nothing is lost only when
    no deletion or revert to an older version is involved, which adds no bytes.
    ``reachable`` is :func:`reachable_object_shas` of every base, computed once by
    the caller so a batch of branches shares one walk.

    Raises:
        subprocess.CalledProcessError: ``ls-tree`` failed. An empty listing from a
            failed call must never read as "nothing is unique", i.e. as a proof.
    """
    blobs = _blobs_in_tree(repo, tip_ref, check=True)
    return tuple(sorted(path for path, sha in blobs.items() if sha not in reachable))


def _protected_base_ref(repo: Path, protected_ref: str) -> str:
    """The ref to measure every proof against, preferring the LOCAL branch.

    ``protected_ref`` defaults to a BARE name, and a bare name is ambiguous: git
    resolves ``refs/tags/<name>`` ahead of ``refs/heads/<name>``. With a tag named
    ``main``, every proof in this module describes the TAG — the ancestry test,
    ``cherry``, the object walk and the path walk alike — while the delete acts on
    the branch.

    Plan 00254 qualified the branch under test and Plan 00255 qualified
    ``git_sync``'s merge base for the same reason. This is the third axis, and it
    is the one that matters most: until ``merged-unpushed`` and
    ``merged-not-in-head`` existed, a mis-verdict here came out as ``merged`` and
    git's own check refused the safe delete, so the bug was contained. Those tiers
    force, so the containment is gone and the mis-proof reaches a real deletion.

    Falls back to the value as given when no local branch of that name exists,
    because a protected ref is legitimately not always one: ``origin/main``, a
    sha and ``HEAD~3`` are all supported, and ``refs/heads/origin/main`` is a
    malformed object name. Probed exactly as :func:`git_sync._merged_base_ref`.
    """
    qualified = branch_ref(protected_ref)
    probe = _git(repo, "show-ref", "--verify", "--quiet", qualified, check=False)
    if probe.returncode == 0:
        return qualified
    return protected_ref


def patch_equivalent(repo: Path, target: str, tip_ref: str) -> tuple[bool, int | None]:
    """Whether every patch of ``tip_ref`` is in ``target``, and the unique count.

    The empty-tree commits at the TOP of the branch (``branch_park.empty_top_run``, the
    run the delete decision drops, a park marker among them) carry no patch, so they
    are not counted as unique; every other commit still needs its patch in ``target``.

    An empty commit beneath real work is NOT excused here. A patch-id ignores
    whitespace, and with no merge base ``git cherry`` matches against the whole
    history, so this count can pass content the target lacks. It is evidence for a
    refusal only.

    A patch-id cannot see a submodule pointer git is told to ignore, so this is
    never a proof alone, and no delete route accepts it as one.

    Fails CLOSED: a failed ``git cherry``, range walk or merge listing is never
    equivalent, and a range holding a merge commit is never equivalent.
    """
    unique = cherry_unique_shas(repo, target, tip_ref)
    if unique is None:
        return False, None
    if unique:
        tip = _git(repo, "rev-parse", "--verify", "--quiet", f"{tip_ref}^{{commit}}", check=False)
        top = (
            empty_top_run(repo, tip.stdout.strip(), target, timeout=_safety_timeout())
            if tip.returncode == 0
            else None
        )
        if top is None:
            return False, len(unique)
        unique = [sha for sha in unique if sha not in top.dropped]
    if unique:
        return False, len(unique)
    return _has_merge_commits(repo, target, tip_ref) is False, 0


def _safety_timeout() -> float:
    """The object-walk budget of :func:`_git`, scaled by host load."""
    return scaled_timeout(Timeout.GIT_BRANCH_SAFETY, Timeout.GIT_BRANCH_SAFETY_MAX)


def _remote_unchecked_note(listing: RemoteRefs | None) -> str:
    """The sentence naming a remote that could not be listed, or "" when it was or was not asked."""
    if listing is None or listing.failure is None:
        return ""
    return (
        f"; the remote could not be checked (`git ls-remote {listing.remote}` failed: "
        f"{listing.failure}), so only local refs were considered"
    )


def classify_branch(
    repo: Path,
    name: str,
    *,
    protected_ref: str = DEFAULT_PROTECTED_REF,
    protected_names: Sequence[str] = DEFAULT_PROTECTED_NAMES,
    targets: Sequence[str] | None = None,
    ignore_worktree: bool = False,
    worktree_gone: bool = False,
    content_tier: bool = True,
    line_names: Sequence[str] = (),
    line_targets: Sequence[str] | None = None,
    remote_listing: RemoteSource | None = None,
    meta_branch: MetaBranch | None = None,
    other_candidates: Collection[str] = (),
    refusals: Sequence[Callable[[str], str | None]] | None = None,
) -> BranchClassification:
    """Classify one branch, returning its tier or the reason it is refused.

    Only ancestry proves a branch: its tip an ancestor of a target (``merged``), or, for
    a typed local delete with a ``remote_listing``, of a live remote holder the one
    delete decision accepts (``remote-held``). Anything else is ``unproven``.

    Args:
        refusals: Per-branch keep rules (the active-wip ledger); None builds
            :func:`standard_refusals` for this repository. A branch one refuses is
            ``protected-branch``, whatever proves it.
        other_candidates: The other branches judged in the same run. A remote ref
            of one never vouches for this branch (``remote-held``), so two branches
            holding each other prove neither.
        meta_branch: The plans meta branch, resolved once by a caller judging many
            branches. None resolves it for this call.
        line_names: Globs naming integration lines. A branch matching one is proved
            merged against ``line_targets`` ONLY (the default branch; ``protected_ref``
            when None), never against another line, and is otherwise refused with
            :data:`REFUSAL_UNMERGED_LINE`. Such a name must not also be in
            ``protected_names``, which would refuse it outright.
        protected_ref: The single target when ``targets`` is not given.
        targets: Every ref a merge into counts as safe: the default ref plus the
            integration-line refs (Plan 00558, DESIGN.md section 2). The first
            target that proves a tier is recorded in ``proven_against``.
        ignore_worktree: Skip ONLY the linked-worktree refusal, for the proof
            made before that worktree is removed. A classification made with it
            never authorises a delete on its own: the delete step asks
            :func:`checked_out_refusal` again for a held branch, whatever the
            classification said.
        worktree_gone: As ``ignore_worktree``, and a remote holder counts too: the verdict
            the branch will get once its worktree is removed. It never authorises a
            delete either.
        remote_listing: One ``ls-remote`` of the remote, made by the caller (never by a
            hook). A ref at or descending from the tip proves ``remote-held`` when
            ancestry into the default fails, for a typed local delete only: never for a
            branch checked out in a worktree, and never through another candidate's
            ref. A listing that failed is never proof and is named in an
            ``unproven`` verdict.
        content_tier: Selects only the EVIDENCE of an ``unproven`` verdict, never a
            proof. When False the blob walk of every reachable object (the paths
            holding bytes found nowhere in a target) is skipped, which is too slow
            for a hook (Plan 00558 cleanup).

    Raises:
        ValueError: ``targets`` is given but empty.
    """
    if targets is not None and not targets:
        raise ValueError("classify_branch needs at least one target ref")
    if name not in local_branches(repo):
        from claude_code_hooks_daemon.core.submodule_names import branch_note

        return BranchClassification(
            name=name,
            refusal=REFUSAL_NOT_A_BRANCH,
            detail=_REFUSAL_DETAIL[REFUSAL_NOT_A_BRANCH] + branch_note(repo, name),
        )
    if name == current_branch(repo):
        return BranchClassification(
            name=name,
            refusal=REFUSAL_CURRENT_BRANCH,
            detail=_REFUSAL_DETAIL[REFUSAL_CURRENT_BRANCH],
        )
    if matches_any_glob(name, protected_names) or (
        meta_branch or resolve_meta_branch(repo)
    ).is_branch(name):
        return BranchClassification(
            name=name,
            refusal=REFUSAL_PROTECTED,
            detail=_REFUSAL_DETAIL[REFUSAL_PROTECTED] + _PROTECTED_SETTINGS,
        )
    keep_rules = (
        refusals
        if refusals is not None
        else standard_refusals(repo, remote=getattr(made_listing(remote_listing), "remote", None))
    )
    for keep_rule in keep_rules:
        kept = keep_rule(name)
        if kept is not None:
            return BranchClassification(
                name=name,
                refusal=REFUSAL_PROTECTED,
                detail=f"{_REFUSAL_DETAIL[REFUSAL_PROTECTED]}: {kept}",
            )
    aside = ignore_worktree or worktree_gone
    held = None if aside else checked_out_refusal(repo, name)
    if held is not None:
        return BranchClassification(
            name=name,
            refusal=REFUSAL_WORKTREE,
            detail=f"{_REFUSAL_DETAIL[REFUSAL_WORKTREE]}: {held}",
        )

    # Read AFTER the refusal checks (the branch is known to resolve here) and
    # BEFORE any proof is computed, so the recorded sha is the one every tier below
    # is actually reasoning about.
    tip = _git(repo, "rev-parse", branch_ref(name)).stdout.strip()

    # Resolve the BASE once, here, so every proof below measures against the same
    # unambiguous ref. Passing the bare name to git would let a same-named tag
    # answer for it — see :func:`_protected_base_ref`.
    is_line = matches_any_glob(name, line_names)
    if is_line:
        # None falls back to the protected ref; an empty list means the caller has
        # no default ref to offer, so nothing proves the line and it is refused.
        proof_targets: Sequence[str] = (protected_ref,) if line_targets is None else line_targets
    else:
        proof_targets = targets or (protected_ref,)
    bases = [_protected_base_ref(repo, ref) for ref in proof_targets]

    # The one delete decision proves the branch: ancestry into the default (the remote
    # default's tracking ref, or the local default when no remote is configured), or a
    # live remote holder for a typed local delete. A branch checked out in a worktree
    # was refused above, so the holder path never takes one.
    listing: RemoteRefs | None = None
    # A typed route (a caller that offers a remote) proves against the LIVE tip of the
    # default: the tracking ref as last fetched may be stale. A failed read refuses.
    if remote_listing is not None:
        listing = resolve_source(remote_listing)
    # Asked once, for the decision and for the refusal's wording alike (GitHub #1004).
    withheld = _own_copy_withheld(repo, name) if listing is not None else None
    decide = partial(
        _local_decision,
        repo,
        name,
        protected_ref=protected_ref,
        protected_names=protected_names,
        line_names=line_names,
        batch={name, *other_candidates},
        refusals=keep_rules,
        ignore_checkouts=ignore_worktree,
        checkouts_gone=worktree_gone,
        own_copy_withheld=withheld,
    )
    decision = decide(listing)
    if decision.allowed and decision.proof == "default":
        # Ancestry settles SAFETY. It does not settle which flag git will accept:
        # `-d` measures against the branch's own upstream if one resolves and against
        # HEAD otherwise (Plan 00249, Plan 00253), so the tier says what the real run
        # will do.
        tier = _tier_for_merged_branch(repo, name)
        return BranchClassification(
            name=name,
            tier=tier,
            detail=_TIER_DETAIL[tier],
            tip=tip,
            proven_against=bases[0] if bases else "",
        )
    if is_line:
        # An integration line is deletable only once the DEFAULT holds every commit.
        return BranchClassification(
            name=name,
            refusal=REFUSAL_UNMERGED_LINE,
            detail=f"is an integration line not yet merged into the default branch ({', '.join(bases)})",
        )
    if decision.allowed and decision.proof == "superseded" and listing is not None:
        held_by = f"{listing.remote}: {', '.join(decision.holders)}"
        return BranchClassification(
            name=name,
            tier=TIER_REMOTE_HELD,
            detail=f"the work is held on the remote: {decision.proof_detail()}",
            tip=tip,
            held_by=held_by,
        )
    if decision.allowed and decision.proof == OWN_COPY_TIER and listing is not None:
        # The live listing has the branch's own copy at exactly this tip (GitHub #817).
        held_by = f"{listing.remote}: own remote copy {listing.remote}/{name}"
        return BranchClassification(
            name=name,
            tier=TIER_REMOTE_HELD,
            detail=f"{_TIER_DETAIL[TIER_REMOTE_HELD]} ({held_by})",
            tip=tip,
            held_by=held_by,
            own_remote_copy=f"{listing.remote}/{name}",
        )
    if (
        decision.allowed
        and decision.proof == "holder"
        and decision.holder is not None
        and listing is not None
    ):
        held_by = f"{listing.remote}: {HEADS_PREFIX}{decision.holder}"
        return BranchClassification(
            name=name,
            tier=TIER_REMOTE_HELD,
            detail=f"{_TIER_DETAIL[TIER_REMOTE_HELD]} ({held_by})",
            tip=tip,
            held_by=held_by,
        )
    own_copy = _own_remote_copy(repo, name, tip, listing)
    exact_copy = bool(own_copy) and _live_own_sha(listing, name) == tip
    return _unproven(
        repo,
        name,
        tip,
        bases,
        (
            f"is not merged into {', '.join(bases)}: "
            f"{decision.refusal or 'no holder proves it'}"
            f"{_remote_unchecked_note(listing)}"
            f"{_own_copy_note(own_copy, exact=exact_copy, withheld=withheld)}"
        ),
        with_content=content_tier,
        own_remote_copy=own_copy,
    )


def _live_own_sha(listing: RemoteRefs | None, name: str) -> str | None:
    """The sha ``name`` has in the live listing; None when unlisted or the listing failed."""
    if listing is None or listing.failure is not None:
        return None
    return dict(listing.refs).get(f"{HEADS_PREFIX}{name}")


def _own_remote_copy(repo: Path, name: str, tip: str, listing: RemoteRefs | None) -> str:
    """``<remote>/<name>`` when the LIVE remote copy of ``name`` holds ``tip``, else "".

    Held means the live tip equals ``tip`` or descends from it, read from the listing
    (``ls-remote``), never from a tracking ref that may be stale. This only names the
    copy: the proof of a copy at exactly the tip is the decision's ``own-copy`` proof.
    """
    live = _live_own_sha(listing, name)
    if listing is None or live is None:
        return ""
    if live != tip:
        # A live tip this clone does not hold cannot be compared: not named.
        ancestry = _git(repo, "merge-base", "--is-ancestor", tip, live, check=False)
        if ancestry.returncode != 0:
            return ""
    return f"{listing.remote}/{name}"


def _own_copy_withheld(repo: Path, name: str) -> str | None:
    """Why ``name``'s own remote copy may not prove a local delete, or None when it may.

    An agent branch goes to the no-value vote (GitHub #817): the harness's ``agent-``
    name, a creator record naming a sub-agent (a main-thread creator does not, #1005), or
    a creator record that could not be read, which counts as one so an unproven branch is
    never deleted.
    """
    if name.startswith(AGENT_BRANCH_PREFIX):
        return (
            f"{name} carries the harness's {AGENT_BRANCH_PREFIX} name, so it is "
            "an agent branch, which goes to the no-value vote"
        )
    try:
        creator = branch_records.agent_creator(repo, name)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"the creator record of {name} could not be read, so it counts as an agent "
            "branch and its own remote copy does not prove a local delete",
        )
        return (
            f"the creator record of {name} could not be read ({exc}), so it counts as an "
            "agent branch, which goes to the no-value vote; retry once git is responsive"
        )
    if creator is not None:
        return (
            f"{name} has a creator record naming the sub-agent {creator}, so it is an agent "
            "branch, which goes to the no-value vote"
        )
    return None


def _own_copy_note(own_copy: str, *, exact: bool, withheld: str | None = None) -> str:
    """The sentence saying why a live own remote copy did not prove the delete.

    A copy AHEAD of the tip proves nothing. A copy at exactly the tip proves the delete
    unless ``withheld`` says why it may not (GitHub #1004), and the note names that reason
    so a later stop is never the only reason a refusal gives. Empty for no copy, and for
    a copy at exactly the tip that was allowed to prove (any refusal then has another
    cause the refusal text already gives).
    """
    if own_copy and exact and withheld is not None:
        return (
            f"; its own remote copy {own_copy} is at exactly this tip but did not prove "
            f"the delete: {withheld}"
        )
    if not own_copy or exact:
        return ""
    return (
        f"; its own remote copy {own_copy} is ahead of this tip and holds it, but only an "
        "own remote copy at exactly the local tip (read live) proves a local delete, so "
        "another live remote branch must hold it"
    )


def _unproven(
    repo: Path,
    name: str,
    tip: str,
    bases: Sequence[str],
    detail: str,
    *,
    with_content: bool,
    own_remote_copy: str = "",
) -> BranchClassification:
    """An ``unproven`` verdict carrying the evidence a reader needs to judge the branch.

    The evidence proves nothing: it is the unique commit count (patch-id) and, when
    ``with_content``, the paths holding bytes found in no base. Skipping the blob walk
    of every reachable object keeps a hook's call cheap.
    """
    tip_ref = branch_ref(name)
    counts = [
        count
        for count in (patch_equivalent(repo, base, tip_ref)[1] for base in bases)
        if count is not None
    ]
    unique_commits = min(counts) if counts else 0
    if not with_content:
        return BranchClassification(
            name=name,
            tier=TIER_UNPROVEN,
            unique_commits=unique_commits,
            tip=tip,
            detail=detail,
            own_remote_copy=own_remote_copy,
        )
    reachable: set[str] = set()
    history: set[str] = set()
    for base in bases:
        reachable |= reachable_object_shas(repo, base)
        history |= _paths_in_history(repo, base)
    return BranchClassification(
        name=name,
        tier=TIER_UNPROVEN,
        unique_paths=tuple(sorted(_paths_in_tree(repo, tip_ref) - history)),
        content_unique_paths=content_unique_paths_of(repo, tip_ref, reachable),
        unique_commits=unique_commits,
        tip=tip,
        detail=detail,
        own_remote_copy=own_remote_copy,
    )


def _default_name(protected_ref: str, remote: str) -> str:
    """The bare default branch name behind a ``protected_ref`` such as ``origin/main``."""
    bare = protected_ref.removeprefix(HEADS_PREFIX).removeprefix(f"refs/remotes/{remote}/")
    return bare.removeprefix(f"{remote}/")


def _merged_into_a_line(
    repo: Path, tip: str, listing: RemoteRefs | None, line_names: Sequence[str]
) -> bool:
    """Whether a declared integration line on the remote, as it is now, contains ``tip``."""
    if listing is None or not line_names:
        return False
    config = BranchesConfig(remote=listing.remote, integration_lines=list(line_names))
    return declared_line_holder(repo, config, tip, _live_heads(listing)) is not None


def _unmerged_copy_refusal(
    repo: Path, c: BranchClassification, listing: RemoteRefs | None, line_names: Sequence[str]
) -> str | None:
    """Why the merged agent branch ``c`` stays: its remote copy holds work that is not merged.

    The copy is read from the live listing. A commit this clone does not have counts as
    not merged.
    """
    copy = _live_own_sha(listing, c.name)
    if listing is None or copy is None or copy == c.tip:
        return None
    for holder in (c.tip, c.proven_against):
        if holder and _contains(repo, holder, copy):
            return None
    if _merged_into_a_line(repo, copy, listing, line_names):
        return None
    if not branch_records.is_agent_branch_fail_closed(repo, c.name):
        return None
    spec = shlex.quote(f"{c.name}:{c.name}")
    return (
        f"{c.name} is merged, but its remote copy {listing.remote}/{c.name} at {copy[:12]} "
        "holds other work that is not; deleting the local branch would leave that work with no "
        "record of who made it. Take it into the local branch, then merge the branch or send "
        f"it for the no-value vote: `git fetch {shlex.quote(listing.remote)} {spec}` does "
        "the first when the copy is only ahead"
    )


def _contains(repo: Path, holder: str, commit: str) -> bool:
    """Whether ``commit`` is in the history of ``holder``."""
    return _git(repo, "merge-base", "--is-ancestor", commit, holder, check=False).returncode == 0


def _live_heads(listing: RemoteRefs) -> dict[str, str]:
    """Each branch of the remote with the commit it is at."""
    return {
        ref.removeprefix(HEADS_PREFIX): sha
        for ref, sha in listing.refs
        if ref.startswith(HEADS_PREFIX)
    }


def _local_decision(
    repo: Path,
    name: str,
    listing: RemoteRefs | None,
    *,
    protected_ref: str,
    protected_names: Sequence[str],
    line_names: Sequence[str],
    batch: Collection[str],
    refusals: Sequence[Callable[[str], str | None]],
    own_copy_withheld: str | None,
    ignore_checkouts: bool = False,
    checkouts_gone: bool = False,
) -> DeleteDecision:
    """``name``'s verdict from the one delete decision over the whole batch, local scope.

    ``listing`` None means the caller read no remote: the decision reads the live
    default itself and refuses when it cannot. The branch's own live remote copy proves a
    local delete only when a listing was offered (the typed route) and
    ``own_copy_withheld`` (:func:`_own_copy_withheld`, an agent branch) gives no reason it
    may not (GitHub #817, #1004).
    """
    heads: dict[str, str] | None = None
    remote = "origin"
    if listing is not None and listing.failure is not None and has_no_remote(repo):
        # No remote exists to read: the local default proves (see decide_deletions).
        listing = None
    if listing is not None:
        if listing.failure is not None:
            return DeleteDecision(
                name=name,
                allowed=False,
                refusal=f"the remote could not be read ({listing.failure})",
            )
        remote = listing.remote
        heads = _live_heads(listing)
    config = BranchesConfig(
        default=_default_name(protected_ref, remote),
        remote=remote,
        protected_names=list(protected_names),
        integration_lines=list(line_names),
    )
    return decide_deletions(
        repo,
        config,
        config.default,
        batch,
        scope=Scope.LOCAL,
        live_tips=heads,
        refusals=refusals,
        ignore_checkouts=ignore_checkouts,
        checkouts_gone=checkouts_gone,
        # An agent branch goes to the no-value vote, so its own remote copy must not prove
        # it for delete-branch, branch-reject request or the sub-agent-stop filing alike
        # (GitHub #817).
        own_copy_proves=listing is not None and own_copy_withheld is None,
    )[name]


def _rejected_voted(
    classification: BranchClassification, approval: RemovalApproval
) -> BranchClassification:
    """The classification an approved no-value removal reports (Plan 00620, 00637)."""
    from claude_code_hooks_daemon.core import branch_reject

    reviewers = ", ".join(v.reviewer.identity for v in approval.verdicts)
    reasons = approval.reasons or "(none recorded)"
    # A vote-3 removal carries the decider's verdict alone: nobody need have conceded (#847).
    at_vote_3 = any(v.vote == branch_reject.VOTE_DECIDE for v in approval.verdicts)
    who = "decided at vote 3 by the decider" if at_vote_3 else "conceded by the defender"
    return replace(
        classification,
        tier=branch_reject.TIER_REJECTED_VOTED,
        detail=f"{who} {reviewers}; requester's reasons: {reasons}",
    )


def _read_state_file(path: Path) -> str | None:
    """A git state file's text; None when absent. Any other read failure raises ``OSError``."""
    text: str | None = None
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{path.name} is absent, so it records no operation",
            level=logging.DEBUG,
        )
    except UnicodeDecodeError as exc:
        # Not UTF-8, so it could name any branch: an unreadable file, which the
        # callers refuse on, never a crash.
        raise OSError(f"{path} is not UTF-8 text: {exc.reason}") from exc
    return text


def _delete_rejected(
    repo: Path,
    classification: BranchClassification,
    approval: RemovalApproval,
    route: RejectRoute,
) -> str | None:
    """Ledger line, then the compare-and-delete; a failure message, or None when it went.

    The line goes in BEFORE git is asked (RULINGS.md section 1 item 5). Should git
    then refuse, a ``git-refused`` line cancels it, so the ledger never reports a
    removal that did not happen; if even that append fails, the message says so. The
    delete is keyed to ``approval.tip``, the exact sha the verdicts cover.
    """
    from claude_code_hooks_daemon.core import branch_reject

    try:
        line = branch_reject.record_removal(approval, route)
    except branch_reject.RejectError as exc:
        return f"{classification.name}: nothing deleted; the no-value route refused: {exc}"
    refused = delete_local_branch(repo, classification.name, approval.tip)
    if refused is None:
        return None
    detail = f"git refused the delete: {refused}"
    message = f"{classification.name}: {detail} (proven {classification.tier})"
    try:
        branch_reject.record_git_refusal(line, detail, route)
    except branch_reject.RejectError as exc:
        return (
            f"{message}\n      AND the git-refused line could not be appended ({exc}); "
            f"the ledger {route.ledger_path} wrongly records this branch as removed"
        )
    return f"{message}; the ledger records the refusal"


class _HolderRefused(Exception):
    """A held branch's vote does not carry: the vote refused, or the holder is dirty or in use."""


def _delete_voted_held(
    repo: Path,
    classification: BranchClassification,
    approval: RemovalApproval,
    route: RejectRoute,
    worktree: Path,
    warnings: list[str],
) -> str | None:
    """Detach the clean, idle holder at the proven tip, delete, and undo the detach on failure.

    The holder is judged again here, immediately before the detach, and what the
    judgement warns about is added to ``warnings``. A worktree this left
    detached after a failed delete would be half done, so every failure after the detach
    puts it back on the branch (GitHub #833). A failure message, or None when it went.
    """
    name = classification.name
    judgement = judge_worktree_holder(repo, worktree)
    warnings.extend(judgement.warnings)
    refusal = judgement.refusal
    if refusal is None:
        refusal = detach_worktree_at(worktree, name, approval.tip)
    if refusal is not None:
        return f"{name}: nothing deleted; {refusal}"
    try:
        held = checked_out_refusal(repo, name)
        outcome = (
            f"{name}: nothing deleted; {held}"
            if held is not None
            else _delete_rejected(repo, classification, approval, route)
        )
    except Exception as exc:
        # Any failure after the detach (a git timeout, an OSError) must not leave the
        # worktree half done: put it back, say so, and let the error go on.
        logger.error("%s: voted delete failed after the detach: %s", name, exc)
        logger.error("%s%s", name, undo_detach_note(worktree, name, approval.tip))
        raise
    if outcome is not None:
        return f"{outcome}{undo_detach_note(worktree, name, approval.tip)}"
    return outcome


def _worktree_holding(repo: Path, name: str) -> tuple[Path, bool] | None:
    """``(path, is_main_checkout)`` of the worktree that has ``name`` checked out, or None."""
    listing = _git(repo, "worktree", "list", "--porcelain", check=False)
    if listing.returncode != 0:
        return None
    records = parse_worktree_porcelain(listing.stdout)
    for index, record in enumerate(records):
        if record.branch == name:
            return record.path, index == 0
    return None


def _explain_worktree_refusal(
    repo: Path,
    refused: BranchClassification,
    proof: BranchClassification,
    rerun_options: Sequence[str],
) -> BranchClassification:
    """``refused`` with its detail naming the proof found and the step that unblocks it.

    The refusal itself never changes: git will not delete a checked-out branch, and
    the delete re-proves with the worktree gone. ``proof`` is the same classification
    made with ``worktree_gone``; only a SAFE one earns a removal step, and never for
    the main checkout, which cannot be removed. The step is ``worktree-reap --reap
    --whole --only <name>``, not a bare ``git worktree remove``: the reaper accepts the same
    proof, moves the worktree's ``untracked/scratch/`` entries (which the force-removal guard
    blocks a bare remove on) to the main checkout, and deletes a merged branch with the same
    engine (#596). It leaves a branch that only the remote holds, so that text names this verb
    for it (#807).
    """
    if not proof.is_safe:
        return refused
    holding = _worktree_holding(repo, refused.name)
    rerun = daemon_cli_command_for_docs("delete-branch", *rerun_options, shlex.quote(refused.name))
    proven = f"proven {proof.tier} ({proof.detail})"
    if holding is None:
        return replace(refused, detail=f"{refused.detail}; {proven}")
    path, is_main = holding
    if is_main:
        step = f"switch the main checkout {path} to another branch, then run `{rerun}`"
    elif proof.tier == TIER_REMOTE_HELD:
        step = (
            f"run `{whole_reap_command(path.name)}`, which {WHOLE_REAP_DOES}, "
            f"then `{rerun}` if the branch is still there"
        )
    else:
        reap = whole_reap_command(path.name)
        step = (
            f"run `{reap}`, which {WHOLE_REAP_DOES} "
            f"and deletes the branch (if it keeps the branch, run `{rerun}`)"
        )
    return replace(refused, detail=f"{refused.detail} ({path}); {proven}; to delete it, {step}")


#: The most slices one ``delete-branch`` run takes; each slice records new holder checks or
#: the loop has already stopped, so this only bounds a run that keeps finding more.
MAX_PROOF_SLICES: Final[int] = 500

#: The ceiling a slice may grow to when the caller names none: the default of
#: ``branches.delete.slice_ceiling_seconds``, read from the config model.
DEFAULT_SLICE_CEILING: Final[float] = float(
    BranchDeleteConfig.model_fields["slice_ceiling_seconds"].default
)


def _classify_in_slices(
    names: Sequence[str],
    classify_all: Callable[[bool], tuple[BranchClassification, ...]],
    *,
    until_judged: bool,
    progress: Callable[[str], None] | None,
    slice_budget: float,
    slice_ceiling: float,
) -> tuple[BranchClassification, ...]:
    """``classify_all(live)``, repeated slice by slice while it leaves branches unjudged.

    After each slice, with ``cut`` the branches left unjudged and ``recorded`` the new
    holder checks it recorded: nothing cut ends the loop; a slice that recorded something
    runs the next at the same time (a moving run is not slowed); one that recorded nothing
    doubles the next, from ``slice_budget`` up to ``slice_ceiling``, and at the ceiling
    ends the loop (a single check exceeds it; the branches left say so). Without
    ``until_judged`` (a hook call) there is one slice, at ``slice_budget``, never grown.
    The first slice reads admission (the remote listing, the refs, the worktrees) live and
    the slices after it reuse that read, which only orders holders and chooses which to
    check. The LAST slice is always live, and every verdict returned is its: a loop that
    ends on a reused slice takes one more, live. A branch judged in an early slice and
    unchanged is simply decided again from its records, and never delete more than a cold
    run would (a record never allows a delete by itself).
    """
    recorded_total = 0
    named: set[str] = set()
    classifications: tuple[BranchClassification, ...] = ()
    session = ProofSession()
    live = True
    limit = MAX_PROOF_SLICES if until_judged else 1
    budget = slice_budget
    for number in range(limit):
        # The last slice is the one the structural bound (or MAX_PROOF_SLICES, whichever is
        # smaller) allows: live, and a branch it leaves unsettled is refused naming the count.
        last = number == limit - 1 or (until_judged and number + 1 >= slice_bound(session))
        live = live or last
        session.bound_hit = until_judged and last and number > 0
        session.slices = number + 1
        with proof_run(
            session, live=live, budget=budget, ceiling=slice_ceiling if until_judged else None
        ) as run:
            classifications = classify_all(live)
        recorded_total += run.recorded
        if progress is not None and until_judged:
            # Named once each, so a run a time limit ends has said what it found (#818).
            news = [
                f"{c.name} ({c.refusal or c.tier})"
                for c in classifications
                if c.name not in run.unfinished and c.name not in named
            ]
            named.update(c.name for c in classifications if c.name not in run.unfinished)
            progress(
                f"judged {len(names) - len(run.unfinished)} of {len(names)} branches, "
                f"{recorded_total} holder checks recorded"
                + (f"; settled: {', '.join(news)}" if news else "")
            )
        ended = run.cut == 0
        if not ended and run.recorded == 0:
            if budget >= slice_ceiling:
                ended = True
            else:
                budget = min(budget * 2, slice_ceiling)
        if last or (ended and live):
            break
        # A loop that ends on a reused slice takes one more, live; otherwise the next
        # slice reuses what the first read.
        live = ended
    return classifications


def delete_branches(
    repo: Path,
    names: Sequence[str],
    *,
    protected_ref: str = DEFAULT_PROTECTED_REF,
    protected_names: Sequence[str] = DEFAULT_PROTECTED_NAMES,
    dry_run: bool = False,
    targets: Sequence[str] | None = None,
    content_tier: bool = True,
    line_names: Sequence[str] = (),
    line_targets: Sequence[str] | None = None,
    remote: str | None = None,
    reject_route: RejectRoute | None = None,
    skip_refused: bool = False,
    ignore_worktree: bool = False,
    worktree_gone: bool = False,
    rerun_options: Sequence[str] = (),
    until_judged: bool = False,
    progress: Callable[[str], None] | None = None,
    slice_budget: float = Timeout.CHAIN_DEADLINE_DEFAULT,
    slice_ceiling: float = DEFAULT_SLICE_CEILING,
) -> DeletionReport:
    """Classify every branch, then delete the batch.

    Nothing is deleted until EVERY branch has been classified and every blocker
    resolved, so by default a batch containing one unsafe branch removes none of
    the others. That is the all-or-nothing property worth having, and it is the
    one this function can actually guarantee. With ``skip_refused`` the names the
    guard refuses are reported as blockers and left alone, and every name it
    proves is deleted (the remote path's behaviour); ``refused`` is still set.

    What it cannot guarantee is atomicity across the deletes themselves: git may
    refuse an individual branch on grounds this engine does not model, and a ref
    already removed cannot be un-removed by unwinding. When that happens the
    report says so — ``refused`` is set, ``deleted`` lists exactly the branches
    that went, and ``blockers`` carries git's own words for each that did not
    (Plan 00249). A docstring promising more than the code delivers is worse than
    an honest one.

    An ``unproven`` branch is never deleted: only a machine-checked tier deletes,
    and the caller's own assertion is not a tier. The one exception is the no-value
    route (Plan 00620), consulted only when ``reject_route`` is given: it needs a valid
    reviewer verdict for the current tip (no recovery copy is kept), and reports the
    removal as ``rejected-voted``.

    Args:
        reject_route: The no-value route's store, ledger and config. None, the
            default, never consults a verdict, so every other caller keeps today's
            behaviour. A dry run validates the verdicts and writes nothing.
        targets: Passed to :func:`classify_branch`; the default ref plus the
            integration-line refs. ``protected_ref`` alone when None.
        content_tier: Passed to :func:`classify_branch`.
        line_names: Passed to :func:`classify_branch`; integration lines.
        line_targets: Passed to :func:`classify_branch`; the default ref(s) only.
        remote: Name of the remote to ask, ONCE for the whole batch, what it holds
            outside the fetched refs. None makes no network call.
        skip_refused: Delete the proven names even when others are refused.
        until_judged: Run proof slices back to back until every branch is judged (Plan
            00671): a slice is one ``decide_deletions`` time budget, each continues from
            the holder checks the last recorded, and a slice that recorded nothing new
            stops the loop. Off, one slice is made and an unjudged branch says a re-run
            continues from where it got to.
        progress: Told one line after each slice (``judged 2 of 3 branches, ...``).
        slice_budget: The first slice's time, the hook budget by default. With
            ``until_judged`` a slice that recorded nothing doubles the next one's time up
            to ``slice_ceiling`` (``branches.delete.slice_ceiling_seconds``); a slice that
            recorded something keeps its time. Without it the single slice is never grown.
        slice_ceiling: The longest a slice may grow to; a branch still needing more is
            refused naming it.
        ignore_worktree: Classify as if no linked worktree held the branch, for a dry
            run that only admits a review (``branch-reject request``). Only a dry run
            may pass it (``ValueError`` otherwise); a voted delete finds its own
            holder (detach, delete, re-attach), so it never needs it.
        worktree_gone: Passed to :func:`classify_branch`, for a dry run that asks what a
            delete would say once the worktree is removed.
        rerun_options: The options a printed ``delete-branch`` needs to judge as this run does.

    Raises:
        ValueError: ``ignore_worktree`` or ``worktree_gone`` without ``dry_run``.
    """
    if (ignore_worktree or worktree_gone) and not dry_run:
        raise ValueError("ignore_worktree is for a dry run only; a delete re-checks the holder")
    listing = LazyRemoteRefs(repo, remote) if remote is not None else None
    meta_branch = resolve_meta_branch(repo)
    keep_rules = standard_refusals(repo, remote=remote)

    def classify(
        name: str,
        *,
        ignore_worktree: bool = ignore_worktree,
        worktree_gone: bool = worktree_gone,
    ) -> BranchClassification:
        return classify_branch(
            repo,
            name,
            protected_ref=protected_ref,
            protected_names=protected_names,
            targets=targets,
            ignore_worktree=ignore_worktree,
            worktree_gone=worktree_gone,
            content_tier=content_tier,
            line_names=line_names,
            line_targets=line_targets,
            remote_listing=listing,
            meta_branch=meta_branch,
            other_candidates=names,
            refusals=keep_rules,
        )

    def explained(verdict: BranchClassification) -> BranchClassification:
        # A worktree refusal stays a refusal; the proof made with the worktree
        # ignored only decides what the message tells the human to do next.
        if verdict.refusal != REFUSAL_WORKTREE:
            return verdict
        try:
            proof = classify(verdict.name, worktree_gone=True)
        except GIT_COMMAND_ERRORS as exc:
            return replace(
                verdict,
                detail=f"{verdict.detail}; the proof with the worktree ignored failed ({exc})",
            )
        return _explain_worktree_refusal(repo, verdict, proof, rerun_options)

    def classify_slice(live: bool) -> tuple[BranchClassification, ...]:
        nonlocal listing
        if live and remote is not None and listing is not None and listing.resolved is not None:
            # A live slice asks the remote again; a slice that reuses admission keeps the
            # listing the last live one made.
            listing = LazyRemoteRefs(repo, remote)
        return tuple(explained(classify(name)) for name in names)

    classifications = _classify_in_slices(
        names,
        classify_slice,
        until_judged=until_judged,
        progress=progress,
        slice_budget=slice_budget,
        slice_ceiling=slice_ceiling,
    )

    from claude_code_hooks_daemon.core import branch_reject

    approvals: dict[str, RemovalApproval] = {}
    #: Voted branches a clean, idle linked worktree holds: name -> that worktree.
    voted_holders: dict[str, Path] = {}
    blocker_list: list[str] = []
    refused_names: set[str] = set()
    #: What the holder judgement warns about, from the proof and again from the delete.
    warnings: list[str] = []

    def warned() -> tuple[str, ...]:
        return tuple(dict.fromkeys(warnings))

    def refuse(name: str, reason: str) -> None:
        blocker_list.append(f"{name}: {reason}")
        refused_names.add(name)

    def vote_for_holder(held: BranchClassification) -> BranchClassification | None:
        """The unproven classification of a worktree-held branch a vote approved, else None.

        None leaves the worktree refusal as it was: no route, no vote, a merged tier (the
        reaper's), the main checkout, or a holder that is dirty or in use.
        """
        if reject_route is None:
            return None
        holding = _worktree_holding(repo, held.name)
        if holding is None or holding[1]:
            return None
        try:
            proof = classify(held.name, ignore_worktree=True)
        except GIT_COMMAND_ERRORS as exc:
            log_and_continue(logger, exc, reason=f"{held.name}: no proof with its worktree ignored")
            return None
        if proof.refusal is not None or proof.tier != TIER_UNPROVEN:
            return None
        try:
            approval = branch_reject.approve_removal(
                repo,
                held.name,
                proof.tip,
                reject_route,
                default_ref=reject_route.default_ref or protected_ref,
                pending=sum(1 for a in approvals.values() if not a.backlog),
                pending_backlog=sum(1 for a in approvals.values() if a.backlog),
            )
        except (branch_reject.RejectError, branch_reject.RejectRefusedError) as exc:
            raise _HolderRefused(f"the no-value route refused: {exc}") from exc
        judgement = judge_worktree_holder(repo, holding[0])
        if judgement.refusal is not None:
            raise _HolderRefused(
                f"{judgement.refusal}; with nothing using it and a vote on any changes in it, "
                f"`{whole_reap_command(holding[0].name)}` removes it and leaves the branch"
            )
        warnings.extend(judgement.warnings)
        approvals[held.name] = approval
        voted_holders[held.name] = holding[0]
        return proof

    reclassified: list[BranchClassification] = []
    for candidate in classifications:
        if candidate.refusal != REFUSAL_WORKTREE:
            reclassified.append(candidate)
            continue
        try:
            proof = vote_for_holder(candidate)
        except _HolderRefused as exc:
            reclassified.append(replace(candidate, detail=f"{candidate.detail}; {exc}"))
            continue
        reclassified.append(candidate if proof is None else proof)
    classifications = tuple(reclassified)

    for c in classifications:
        if c.refusal is not None:
            refuse(c.name, c.detail)
        elif c.name in voted_holders:
            continue
        elif c.tier == TIER_UNPROVEN:
            if reject_route is None:
                # An unproven agent branch with a remote copy is named the vote, the
                # one route that leaves a record (Plan 00665 A3).
                orphaning = branch_records.agent_remote_copy_refusal(repo, c.name)
                refuse(c.name, c.detail if orphaning is None else f"{c.detail}; {orphaning}")
                continue
            try:
                approvals[c.name] = branch_reject.approve_removal(
                    repo,
                    c.name,
                    c.tip,
                    reject_route,
                    default_ref=reject_route.default_ref or protected_ref,
                    pending=sum(1 for a in approvals.values() if not a.backlog),
                    pending_backlog=sum(1 for a in approvals.values() if a.backlog),
                )
            except (branch_reject.RejectError, branch_reject.RejectRefusedError) as exc:
                refuse(c.name, f"{c.detail}; the no-value route refused: {exc}")
        elif not c.is_safe:
            # Fail closed: only a proof tier deletes on its own, and unproven work only
            # through the votes above (Plan 00637 Task 4.9 pin), whatever tier is reported.
            refuse(c.name, f"{c.tier} is not a proof that nothing is lost")
        else:
            # An agent branch whose remote copy a local-only delete would orphan (Plan
            # 00665 A3): the branch or the copy holds work that is not merged. A merged
            # copy is no orphan, it goes as any merged remote branch does (GitHub #1200).
            live = listing.resolved if listing is not None else None
            merged = c.tier in MERGED_TIERS or _merged_into_a_line(repo, c.tip, live, line_names)
            if not merged:
                orphaning = branch_records.agent_remote_copy_refusal(repo, c.name)
            else:
                orphaning = _unmerged_copy_refusal(repo, c, live, line_names)
            if orphaning is not None:
                refuse(c.name, orphaning)
    if blocker_list and not skip_refused:
        return DeletionReport(
            classifications=classifications,
            refused=True,
            blockers=tuple(blocker_list),
            warnings=warned(),
        )
    classifications = tuple(
        _rejected_voted(c, approvals[c.name]) if c.name in approvals else c for c in classifications
    )

    # Only ``skip_refused`` reaches here with refused names; they are left alone below.
    if dry_run:
        return DeletionReport(
            classifications=classifications,
            refused=bool(blocker_list),
            blockers=tuple(blocker_list),
            warnings=warned(),
        )

    deleted: list[str] = []
    failures: list[str] = list(blocker_list)
    for classification in classifications:
        if classification.name in refused_names:
            continue
        # Re-read the tip BEFORE the delete: the proof above was made against a
        # sha, so a branch that moved since is no longer covered by it (Plan 00254).
        moved = tip_moved_since_proof(repo, classification)
        if moved is not None:
            failures.append(moved)
            continue
        # Asked again HERE, the one point every delete below passes: a worktree may
        # have checked the branch out since it was classified, and git's own delete
        # check misses a worktree whose admin dir lost its gitdir file.
        approval = approvals.get(classification.name)
        holding_tree = voted_holders.get(classification.name)
        if approval is not None and reject_route is not None and holding_tree is not None:
            outcome = _delete_voted_held(
                repo, classification, approval, reject_route, holding_tree, warnings
            )
            if outcome is None:
                deleted.append(classification.name)
            else:
                failures.append(outcome)
            continue
        held = checked_out_refusal(repo, classification.name)
        if held is not None:
            failures.append(f"{classification.name}: nothing deleted; {held}")
            continue
        if approval is not None and reject_route is not None:
            outcome = _delete_rejected(repo, classification, approval, reject_route)
            if outcome is None:
                deleted.append(classification.name)
            else:
                failures.append(outcome)
            continue
        # Defer to git's own check whenever it is capable of making it — and
        # ACCEPT a refusal rather than raising on it (Plan 00249). git's `-d`
        # refuses on conditions this engine does not model, and a refusal from
        # the tool whose whole job is to refuse clearly must not arrive as a
        # traceback. `check=False` keeps git's own words available to say why.
        if not classification.tip:
            failures.append(f"{classification.name}: no proven commit to delete at")
            continue
        refused_by = delete_local_branch(repo, classification.name, classification.tip)
        if refused_by is None:
            deleted.append(classification.name)
            continue
        failures.append(
            f"{classification.name}: nothing deleted (proven {classification.tier}) — "
            f"{refused_by}\n      {_REFUSAL_DIAGNOSIS}"
        )

    if failures:
        # Report what ACTUALLY happened. The all-or-nothing intent is enforced by
        # classifying everything before touching anything, but git can still
        # refuse a single branch mid-loop, and claiming a clean batch then would
        # be a lie about the repository's state.
        return DeletionReport(
            classifications=classifications,
            deleted=tuple(deleted),
            refused=True,
            blockers=tuple(failures),
            warnings=warned(),
        )

    return DeletionReport(
        classifications=classifications,
        deleted=tuple(deleted),
        warnings=warned(),
    )
