"""Deterministic proof engine for safe local-branch deletion (Plan 00206).

``destructive_git`` blocks the force branch delete because it destroys a branch
without checking anything. Git's own safe delete refuses any branch whose tip is
not an ancestor of a protected ref — which, after a history rewrite, is *every*
branch. Between the two sits a large class of branches that legitimately need
deleting and have no route to it but escalation to a human.

This module supplies the missing route. It never relaxes the guard: it performs
strictly MORE verification than the flag it replaces, refuses by default, and
deletes only what it can positively prove is recoverable.

Four tiers, evaluated cheapest-first and short-circuiting on the first that
holds:

``merged``
    The tip is an ancestor of the protected ref. Nothing can be lost. This is
    what git's own safe delete proves.

``patch-equivalent``
    Every commit's diff is already upstream by patch-id, even though no sha
    matches. This is the shape a history rewrite produces, and it is the tier
    git has no built-in check for.

``content-preserved``
    Every file version on the branch is byte-identical to a blob still
    reachable from the protected ref, AND a first-parent commit of the protected
    ref holds the branch's per-path net change (each added or changed path at the
    same blob and mode, each deleted path absent). This is the shape a squash
    merge leaves, and neither of the tiers above detects it. Bytes alone are not
    enough: a deletion, or a file set back to an older version, adds no new bytes
    and exists only on the branch (Plan 00618 B-1).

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
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_park import is_content_free, walk_park_range
from claude_code_hooks_daemon.core.worktree_side import MetaBranch, resolve_meta_branch
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_COMMAND_ERRORS,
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
    holder_of,
    resolve_source,
)

if TYPE_CHECKING:
    # ``branch_reject`` is a large module only the no-value removal route needs, and this
    # module is on the daemon's start path through the handlers; each use imports it locally.
    from claude_code_hooks_daemon.core.branch_reject import RejectRoute, RemovalApproval

logger = logging.getLogger(__name__)

# Proof tiers, strongest first.
TIER_MERGED = "merged"
TIER_PATCH_EQUIVALENT = "patch-equivalent"
TIER_CONTENT_PRESERVED = "content-preserved"
TIER_UNPROVEN = "unproven"
#: REMOTE-delete evidence only (``core/remote_branch_proof``): an unmerged branch whose
#: every added or changed file already has the same mode and blob at the SAME path on
#: the remote default's tip or a declared integration line's remote tip, so deleting it
#: loses no file content. Never cached and never a local-delete tier; the deleting
#: agent's own claim is not an input to it.
TIER_SURVIVING_CONTENT = "surviving-content"
#: Only park markers (empty ``Parked-*`` commits) are ahead of the default: the work is in
#: the default and the ref holds nothing else. Decided by ``branch_park.is_park_residue``.
TIER_PARK_CARRIED = "park-carried"
#: Every commit ahead of the default is empty (one parent, that parent's tree), whatever
#: its message: the tip's tree is in the default's history and a delete loses only
#: those commits' messages (Plan 00622). Decided by ``branch_park.is_content_free``.
TIER_EMPTY_COMMITS_ONLY = "empty-commits-only"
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

    This narrows the window to a single git invocation; it does not close it.
    ``git update-ref -d <ref> <expected-sha>`` would, being a compare-and-swap, but
    it bypasses the checks git's own branch deletes make at DELETE time — notably
    the refusal to remove a branch checked out in a linked worktree, which a peer
    can create after classification WITHOUT moving the tip, making it invisible to
    this check. Keeping git's own delete keeps every such check; see Plan 00254
    Decision 1. The no-value route (Plan 00620) is the exception: its ``unproven``
    branch holds work no ref keeps, so it uses the compare-and-delete and makes the
    worktree and symref checks itself, immediately before (``_compare_and_delete``).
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


def delete_argv_for_tier(tier: str | None) -> tuple[str, ...]:
    """Git flags used to delete a branch proven at ``tier``.

    A ``merged`` branch is removed with the SAFE lowercase delete, never the
    force flag. Git then re-runs its own merged-ancestry check independently of
    ours, so a bug in ``classify_branch`` cannot cause a silent loss — git
    simply refuses and the command fails loudly. Prefer the battle-tested check
    wherever it is capable of doing the job.

    ``merged-unpushed`` and ``merged-not-in-head`` are the two cases where it is
    NOT capable of doing the job, and the distinction is worth stating precisely.
    Git's ``-d`` does not run our check: it measures the branch against its
    upstream when one RESOLVES, and against ``HEAD`` when none does. So it refuses
    a branch fully contained in the protected ref that is either ahead of its own
    remote-tracking ref — its warning says so, "even though it is merged to HEAD"
    (Plan 00249) — or absent from the checked-out ``HEAD`` while having no
    upstream at all (Plan 00253). Those are statements about whether a PUSH
    happened and about where ``HEAD`` is standing; neither is about whether
    anything can be lost. The ancestry proof for both tiers is identical to
    ``merged``: every commit is reachable from the protected ref, so a commit
    absent from it would have failed that test and never arrived here.

    The remaining tiers describe branches git will always call unmerged
    (a rewrite or a squash merge severs ancestry), so there the force flag is
    unavoidable — and it is exactly there that our extra proof has to earn its
    keep, because nothing else is checking.
    """
    if tier == TIER_MERGED:
        return ("branch", "--delete")
    return ("branch", "--delete", "--force")


_REFUSAL_DETAIL = {
    REFUSAL_CURRENT_BRANCH: "is the currently checked-out branch",
    REFUSAL_WORKTREE: "is checked out in a linked worktree",
    REFUSAL_PROTECTED: "is a protected branch name",
    REFUSAL_NOT_A_BRANCH: "does not resolve to a local branch",
}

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
        "the remote holds this tip, or a commit descending from it, outside the refs "
        "this clone fetches"
    ),
    TIER_PATCH_EQUIVALENT: (
        "every commit is already upstream by patch-id — the shape a history rewrite produces"
    ),
    TIER_PARK_CARRIED: (
        "every commit the default branch lacks is an empty park commit the park writer "
        "made — the work is in the default, only the park markers go"
    ),
    TIER_EMPTY_COMMITS_ONLY: (
        "every commit the default branch lacks changes no file (one parent, the same "
        "tree) — the work is in the default, only those empty commits and their "
        "messages go"
    ),
    TIER_CONTENT_PRESERVED: (
        "a commit on the protected ref holds this branch's whole net change — every "
        "added or changed file at the same bytes, every deleted file absent — the "
        "shape a squash merge leaves"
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
    #: The target ref that proved a merged or patch-equivalent tier, e.g.
    #: ``refs/heads/main`` or ``refs/heads/release/x``; "" otherwise.
    proven_against: str = ""
    #: ``<remote>: <ref>`` that proved ``remote-held``; "" otherwise.
    held_by: str = ""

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
            TIER_PATCH_EQUIVALENT,
            TIER_PARK_CARRIED,
            TIER_EMPTY_COMMITS_ONLY,
            TIER_REMOTE_HELD,
            TIER_CONTENT_PRESERVED,
        )


@dataclass(frozen=True)
class DeletionReport:
    """The outcome of a delete request across every requested branch."""

    classifications: tuple[BranchClassification, ...] = ()
    deleted: tuple[str, ...] = ()
    refused: bool = False
    blockers: tuple[str, ...] = field(default_factory=tuple)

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
    reachable from the protected refs. That is necessary for the ``content-preserved``
    tier but not sufficient: a deletion or a revert to an older version adds no
    bytes, so the tier also needs the per-path net change (:func:`_net_change_held`).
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

    A park commit (``branch_park.walk_park_range``: the park writer's message on a
    tree identical to its single parent) carries no patch, so it is not counted as
    unique; every other commit still needs its patch in ``target``.

    Other empty commits are NOT excused here (Plan 00622 D1). A patch-id ignores
    whitespace, and with no merge base ``git cherry`` matches against the whole
    history, so this tier can pass content the target lacks; excusing every empty
    commit would extend that to any branch carrying one. An empty commit is proven
    lossless only by ``empty-commits-only`` (the tip's tree is in the target's
    history) or by the net-change proof.

    A patch-id cannot see a submodule pointer git is told to ignore, so this is
    never a proof alone: the remote proof requires the net change held first, and
    :func:`classify_branch` requires :func:`_gitlinks_held`.

    Fails CLOSED: a failed ``git cherry``, range walk or merge listing is never
    equivalent, and a range holding a merge commit is never equivalent.
    """
    unique = cherry_unique_shas(repo, target, tip_ref)
    if unique is None:
        return False, None
    if unique:
        walked = walk_park_range(repo, target, tip_ref, timeout=_safety_timeout())
        if walked is None:
            return False, len(unique)
        unique = [sha for sha in unique if sha not in walked.parks]
    if unique:
        return False, len(unique)
    return _has_merge_commits(repo, target, tip_ref) is False, 0


def _gitlinks_held(repo: Path, target: str, tip_ref: str) -> bool:
    """``remote_branch_proof.gitlink_change_held`` from the top level; any failure is False.

    Imported here, not at module level, because that module imports this one.
    """
    from claude_code_hooks_daemon.core import remote_branch_proof

    top = _git(repo, "rev-parse", "--show-toplevel", check=False)
    top_level = top.stdout.strip() if top.returncode == 0 else ""
    if not top_level:
        return False
    try:
        return remote_branch_proof.gitlink_change_held(
            Path(top_level), target, tip_ref, timeout=_safety_timeout()
        )
    except remote_branch_proof.ProofUnavailableError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"branch_safety: submodule pointers of {tip_ref} unchecked, so the branch "
                "is reported NOT held and stays refused; an unproven delete fails closed"
            ),
            level=logging.INFO,
        )
        return False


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


def _net_change_held(repo: Path, bases: Sequence[str], tip_ref: str) -> tuple[bool, str]:
    """Whether some base's history holds the branch's per-path net change, and why not.

    The proof is ``remote_branch_proof.holds_net_change``, the one every remote delete
    rests on. Imported here, not at module level, because that module imports this one.
    It reads root-relative paths, so it runs from the repository top level, on the
    same load-scaled git budget as :func:`_git`. Every failure (no top level, a git
    error or timeout) is a reason, never a pass.
    """
    from claude_code_hooks_daemon.core import remote_branch_proof

    top = _git(repo, "rev-parse", "--show-toplevel", check=False)
    top_level = top.stdout.strip() if top.returncode == 0 else ""
    if not top_level:
        return False, "the repository top level could not be read, so the net change is unchecked"
    budget = scaled_timeout(Timeout.GIT_BRANCH_SAFETY, Timeout.GIT_BRANCH_SAFETY_MAX)
    try:
        for base in bases:
            if remote_branch_proof.holds_net_change(Path(top_level), base, tip_ref, timeout=budget):
                return True, ""
    except remote_branch_proof.ProofUnavailableError as exc:
        return False, f"the net change could not be checked ({exc})"
    return False, (
        f"every byte exists in {', '.join(bases)}, but no commit there holds this "
        "branch's net change (a deleted file, or a file set back to an older version, "
        "exists only here)"
    )


#: Most empty commits stripped from a tip when looking for the commit beneath them.
_MAX_EMPTY_COMMITS: int = 50


def _below_empty_commits(repo: Path, tip: str) -> str | None:
    """The commit under the run of EMPTY commits at the top of ``tip``, else None.

    An empty commit has exactly one parent and its parent's tree. A merge never
    counts (it can bring in a second history), and a tip that is not empty has
    nothing stripped, so None. Any git failure, or a run longer than
    ``_MAX_EMPTY_COMMITS``, is None: unproven, the safe direction.
    """
    current = tip
    for _ in range(_MAX_EMPTY_COMMITS + 1):
        shown = _git(
            repo, "rev-list", "--parents", "--max-count=1", current, check=False
        ).stdout.split()
        if len(shown) != 2:  # `<sha> <parent>`: a root or a merge is not empty
            break
        parent = shown[1]
        trees = _git(
            repo, "rev-parse", f"{current}^{{tree}}", f"{parent}^{{tree}}", check=False
        ).stdout.split()
        if len(trees) != 2 or trees[0] != trees[1]:
            break
        current = parent
    else:
        return None
    return current if current != tip else None


def classify_branch(
    repo: Path,
    name: str,
    *,
    protected_ref: str = DEFAULT_PROTECTED_REF,
    protected_names: Sequence[str] = DEFAULT_PROTECTED_NAMES,
    targets: Sequence[str] | None = None,
    ignore_worktree: bool = False,
    content_tier: bool = True,
    line_names: Sequence[str] = (),
    line_targets: Sequence[str] | None = None,
    remote_listing: RemoteSource | None = None,
    meta_branch: MetaBranch | None = None,
    other_candidates: Collection[str] = (),
) -> BranchClassification:
    """Classify one branch, returning its tier or the reason it is refused.

    Args:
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
            made before that worktree is removed. A delete never passes it, so
            it re-classifies with the worktree gone.
        remote_listing: One ``ls-remote`` of the remote, made by the caller (never by a
            hook). A ref at or descending from the tip proves ``remote-held`` after
            ``patch-equivalent`` fails, for a typed local delete only: never for a
            branch checked out in a worktree, and never through another candidate's
            ref. A listing that failed is never proof and is named in an
            ``unproven`` verdict.
        content_tier: When False, a branch neither merged nor patch-equivalent
            is ``unproven`` without the blob walk of every reachable object,
            which is too slow for a hook (Plan 00558 cleanup).

    Raises:
        ValueError: ``targets`` is given but empty.
    """
    if targets is not None and not targets:
        raise ValueError("classify_branch needs at least one target ref")
    if name not in local_branches(repo):
        return BranchClassification(
            name=name,
            refusal=REFUSAL_NOT_A_BRANCH,
            detail=_REFUSAL_DETAIL[REFUSAL_NOT_A_BRANCH],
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
            detail=_REFUSAL_DETAIL[REFUSAL_PROTECTED],
        )
    held = None if ignore_worktree else checked_out_refusal(repo, name)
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
    tip_ref = branch_ref(name)

    for base in bases:
        ancestor = _git(repo, "merge-base", "--is-ancestor", tip_ref, base, check=False)
        if ancestor.returncode == 0:
            # Ancestry to a target settles SAFETY. It does not settle which flag
            # git will accept: `-d` measures against the branch's own upstream if
            # one resolves and against HEAD otherwise, so a branch fully contained
            # in a target is still refused when it is ahead of `origin/<name>`
            # (Plan 00249) or when HEAD is on another branch (Plan 00253).
            # Splitting the tier here keeps the dry run honest — it can say what
            # the real run will do, and say why.
            tier = _tier_for_merged_branch(repo, name)
            return BranchClassification(
                name=name, tier=tier, detail=_TIER_DETAIL[tier], tip=tip, proven_against=base
            )

    if is_line:
        # An integration line is deletable only once the DEFAULT holds every commit.
        # Not patch-equivalence, not content: nothing else proves a line.
        return BranchClassification(
            name=name,
            refusal=REFUSAL_UNMERGED_LINE,
            detail=f"is an integration line not yet merged into the default branch ({', '.join(bases)})",
        )

    # Only park commits beyond the DEFAULT (never another line, as in the inventory):
    # the work is in the default and the delete loses nothing but the markers.
    default_refs = (protected_ref,) if line_targets is None else line_targets
    # Then any other empty commits (one parent, its tree, any message): the same walk
    # answers both (Plan 00622). A failed walk is None and proves nothing here.
    for base in (_protected_base_ref(repo, ref) for ref in default_refs):
        walked = walk_park_range(repo, base, tip, timeout=_safety_timeout())
        if walked is None:
            continue
        free_tier = (
            TIER_PARK_CARRIED
            if walked.is_residue
            else TIER_EMPTY_COMMITS_ONLY if walked.is_content_free else None
        )
        if free_tier is not None:
            return BranchClassification(
                name=name,
                tier=free_tier,
                detail=_TIER_DETAIL[free_tier],
                tip=tip,
                proven_against=base,
            )

    known_counts: list[int] = []
    for base in bases:
        equivalent, count = patch_equivalent(repo, base, tip_ref)
        if equivalent and _gitlinks_held(repo, base, tip_ref):
            return BranchClassification(
                name=name,
                tier=TIER_PATCH_EQUIVALENT,
                detail=_TIER_DETAIL[TIER_PATCH_EQUIVALENT],
                tip=tip,
                proven_against=base,
            )
        if count is not None:
            known_counts.append(count)
    unique_commits = min(known_counts) if known_counts else 0
    # A branch checked out in a worktree is never taken by the holder path, and a
    # branch another candidate's ref holds is not held by anything that survives.
    holder_allowed = remote_listing is not None and checked_out_refusal(repo, name) is None
    listing = resolve_source(remote_listing) if remote_listing is not None else None
    if listing is not None and holder_allowed:
        skipped = {branch_ref(other) for other in other_candidates if other != name}
        held = holder_of(repo, listing, tip, ignore=skipped)
        if held is None:
            # A tip that is only EMPTY commits above a commit a remote ref holds has
            # nothing of its own to lose (the park-commit residual of ledger N751).
            # The walk only NAMES the candidate; the hardened rule (commit-graph off,
            # trees and parents read from the stored objects) decides it is empty.
            below_empties = _below_empty_commits(repo, tip)
            if below_empties is not None and is_content_free(repo, tip, below_empties) is True:
                held = holder_of(repo, listing, below_empties, ignore=skipped)
        if held is not None:
            held_by = f"{listing.remote}: {held}"
            return BranchClassification(
                name=name,
                tier=TIER_REMOTE_HELD,
                detail=f"{_TIER_DETAIL[TIER_REMOTE_HELD]} ({held_by})",
                tip=tip,
                held_by=held_by,
            )
    remote_note = _remote_unchecked_note(listing)
    patch_summary = (
        f"{unique_commits} commit(s) not upstream by patch-id"
        if known_counts
        else "patch-ids could not be compared (git cherry failed)"
    )

    if not content_tier:
        return BranchClassification(
            name=name,
            tier=TIER_UNPROVEN,
            unique_commits=unique_commits,
            tip=tip,
            detail=f"{patch_summary}; the content tier was not run{remote_note}",
        )

    # Two proofs, BOTH required. Blob identity says every byte on the branch
    # survives somewhere; it cannot see a deletion or a revert to an older version,
    # which add no bytes. The per-path net change says a target's history once held
    # exactly the branch's result (Plan 00618 B-1). Requiring both keeps this tier
    # strictly narrower than the blob-only proof it replaces.
    reachable: set[str] = set()
    for base in bases:
        reachable |= reachable_object_shas(repo, base)
    content_unique_paths = content_unique_paths_of(repo, tip_ref, reachable)
    if not content_unique_paths:
        net_held, net_note = _net_change_held(repo, bases, tip_ref)
        if net_held:
            return BranchClassification(
                name=name,
                tier=TIER_CONTENT_PRESERVED,
                unique_commits=unique_commits,
                detail=_TIER_DETAIL[TIER_CONTENT_PRESERVED],
                tip=tip,
            )
        return BranchClassification(
            name=name,
            tier=TIER_UNPROVEN,
            unique_commits=unique_commits,
            tip=tip,
            detail=f"{patch_summary}; {net_note}{remote_note}",
        )

    history: set[str] = set()
    for base in bases:
        history |= _paths_in_history(repo, base)
    unique_paths = tuple(sorted(_paths_in_tree(repo, tip_ref) - history))
    where = ", ".join(bases)
    return BranchClassification(
        name=name,
        tier=TIER_UNPROVEN,
        unique_paths=unique_paths,
        content_unique_paths=content_unique_paths,
        unique_commits=unique_commits,
        tip=tip,
        detail=(
            f"{patch_summary}; "
            f"{len(content_unique_paths)} file(s) hold content found nowhere "
            f"in {where} ({len(unique_paths)} path(s) are new, but a "
            f"new path whose bytes already exist in {where} loses "
            f"nothing){remote_note}"
        ),
    )


def _rejected_voted(
    classification: BranchClassification, approval: RemovalApproval
) -> BranchClassification:
    """The classification an approved no-value removal reports (Plan 00620, 00637)."""
    from claude_code_hooks_daemon.core import branch_reject

    reviewers = ", ".join(v.reviewer.identity for v in approval.verdicts)
    reasons = approval.reasons or "(none recorded)"
    return replace(
        classification,
        tier=branch_reject.TIER_REJECTED_VOTED,
        detail=f"conceded by the defender {reviewers}; requester's reasons: {reasons}",
    )


def _remove_branch_config(repo: Path, name: str) -> None:
    """Drop ``branch.<name>.*`` as ``git branch -D`` does; never raises.

    Called only after the ref is gone, so a failure here cannot undo the removal and
    must not be reported as a refusal (that would cancel a real removal in the rate).
    It is logged instead: a stale section is inherited by a later branch of the name.
    """
    listing = _git(repo, "config", "--local", "--name-only", "--list", check=False)
    if listing.returncode != 0:
        logger.warning(
            "branch %s removed, but its config could not be listed: %s",
            name,
            listing.stderr.strip() or "no detail",
        )
        return
    prefix = f"branch.{name}."
    if not any(key.startswith(prefix) for key in listing.stdout.splitlines()):
        return
    result = _git(repo, "config", "--remove-section", f"branch.{name}", check=False)
    if result.returncode != 0:
        logger.warning(
            "branch %s removed, but its config section branch.%s could not be removed: %s",
            name,
            name,
            result.stderr.strip() or "no detail",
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


def _compare_and_delete(repo: Path, name: str, tip: str) -> str | None:
    """Delete ``refs/heads/<name>`` only while it is still ``tip``; None when it went.

    ``git update-ref --no-deref -d <ref> <tip>`` is a compare-and-delete: git refuses
    under the ref's lock when the ref no longer equals ``tip``, so a branch moved after
    the tip re-check keeps the commits no verdict covered (D-EXEC F1). It skips two
    checks ``git branch -D`` makes, so they are made here, immediately before it:

    - a symbolic ref is refused. ``--no-deref`` removes only the alias, never its
      target, but it also skips the old-value compare for a symref (measured on git
      2.47), so a symref is never what the verdict judged;
    - a branch any worktree holds is refused by :func:`checked_out_refusal`: the
      listing, every admin dir's HEAD, and a rebase or bisect in progress.

    Returns git's or the re-check's reason when nothing was deleted.
    """
    ref = branch_ref(name)
    symref = _git(repo, "symbolic-ref", "--quiet", ref, check=False)
    if symref.returncode == 0:
        return f"{ref} is now a symbolic ref to {symref.stdout.strip()}"
    if symref.returncode != 1:
        return f"could not tell whether {ref} is a symbolic ref: {symref.stderr.strip()}"
    held = checked_out_refusal(repo, name)
    if held is not None:
        return held
    result = _git(repo, "update-ref", "--no-deref", "-d", ref, tip, check=False)
    if result.returncode != 0:
        return result.stderr.strip() or "no detail"
    _remove_branch_config(repo, name)
    return None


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
    refused = _compare_and_delete(repo, classification.name, approval.tip)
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
    repo: Path, refused: BranchClassification, proof: BranchClassification
) -> BranchClassification:
    """``refused`` with its detail naming the proof found and the step that unblocks it.

    The refusal itself never changes: git will not delete a checked-out branch, and
    the delete re-proves with the worktree gone. ``proof`` is the same classification
    made with ``ignore_worktree``; only a SAFE one earns a removal step, and never for
    the main checkout, which cannot be removed. The step is ``worktree-reap --reap
    --only <name>``, not a bare ``git worktree remove``: the reaper accepts the same
    proof, permanently deletes the worktree's ``untracked/scratch/`` (which the force-removal
    guard blocks a bare remove on), and deletes the branch with the same engine (#596).
    """
    if not proof.is_safe:
        return refused
    holding = _worktree_holding(repo, refused.name)
    rerun = daemon_cli_command_for_docs("delete-branch", shlex.quote(refused.name))
    proven = f"proven {proof.tier} ({proof.detail})"
    if holding is None:
        return replace(refused, detail=f"{refused.detail}; {proven}")
    path, is_main = holding
    if is_main:
        step = f"switch the main checkout {path} to another branch, then run `{rerun}`"
    else:
        reap = daemon_cli_command_for_docs(
            "worktree-reap", "--reap", "--only", shlex.quote(path.name)
        )
        step = (
            f"run `{reap}`, which permanently deletes its untracked/scratch/, removes the worktree "
            f"and deletes the branch (if it keeps the branch, run `{rerun}`)"
        )
    return replace(refused, detail=f"{refused.detail} ({path}); {proven}; to delete it, {step}")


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
    """
    listing = LazyRemoteRefs(repo, remote) if remote is not None else None
    meta_branch = resolve_meta_branch(repo)

    def classify(name: str, *, ignore_worktree: bool = False) -> BranchClassification:
        return classify_branch(
            repo,
            name,
            protected_ref=protected_ref,
            protected_names=protected_names,
            targets=targets,
            ignore_worktree=ignore_worktree,
            content_tier=content_tier,
            line_names=line_names,
            line_targets=line_targets,
            remote_listing=listing,
            meta_branch=meta_branch,
            other_candidates=names,
        )

    def explained(verdict: BranchClassification) -> BranchClassification:
        # A worktree refusal stays a refusal; the proof made with the worktree
        # ignored only decides what the message tells the human to do next.
        if verdict.refusal != REFUSAL_WORKTREE:
            return verdict
        try:
            proof = classify(verdict.name, ignore_worktree=True)
        except GIT_COMMAND_ERRORS as exc:
            return replace(
                verdict,
                detail=f"{verdict.detail}; the proof with the worktree ignored failed ({exc})",
            )
        return _explain_worktree_refusal(repo, verdict, proof)

    classifications = tuple(explained(classify(name)) for name in names)

    from claude_code_hooks_daemon.core import branch_records, branch_reject

    approvals: dict[str, RemovalApproval] = {}
    blocker_list: list[str] = []
    refused_names: set[str] = set()

    def refuse(name: str, reason: str) -> None:
        blocker_list.append(f"{name}: {reason}")
        refused_names.add(name)

    for c in classifications:
        if c.refusal is not None:
            refuse(c.name, c.detail)
        elif c.tier == TIER_UNPROVEN:
            if reject_route is None:
                refuse(c.name, c.detail)
                continue
            try:
                approvals[c.name] = branch_reject.approve_removal(
                    repo,
                    c.name,
                    c.tip,
                    reject_route,
                    default_ref=reject_route.default_ref or protected_ref,
                    pending=len(approvals),
                )
            except (branch_reject.RejectError, branch_reject.RejectRefusedError) as exc:
                refuse(c.name, f"{c.detail}; the no-value route refused: {exc}")
        elif not c.is_safe:
            # Fail closed: only a proof tier deletes on its own, and unproven work only
            # through the votes above (Plan 00637 Task 4.9 pin), whatever tier is reported.
            refuse(c.name, f"{c.tier} is not a proof that nothing is lost")
        elif c.tier not in MERGED_TIERS:
            # A proven-but-unmerged tier (content-equal, park, ...) of an agent branch
            # whose remote copy would be orphaned by a local-only delete (Plan 00665 A3).
            orphaning = branch_records.agent_remote_copy_refusal(repo, c.name)
            if orphaning is not None:
                refuse(c.name, orphaning)
    if blocker_list and not skip_refused:
        return DeletionReport(
            classifications=classifications, refused=True, blockers=tuple(blocker_list)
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
        held = checked_out_refusal(repo, classification.name)
        if held is not None:
            failures.append(f"{classification.name}: nothing deleted; {held}")
            continue
        approval = approvals.get(classification.name)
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
        result = _git(
            repo,
            *delete_argv_for_tier(classification.tier),
            classification.name,
            check=False,
        )
        if result.returncode == 0:
            deleted.append(classification.name)
            continue
        failures.append(
            f"{classification.name}: git refused the delete "
            f"(proven {classification.tier}) — {result.stderr.strip() or 'no detail'}"
            f"\n      {_REFUSAL_DIAGNOSIS}"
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
        )

    return DeletionReport(
        classifications=classifications,
        deleted=tuple(deleted),
    )
