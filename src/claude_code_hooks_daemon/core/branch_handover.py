"""Merged is handed over: find and remove branches another remote branch holds (Plan 00656).

R1: a branch is removable, local and remote, as soon as git proves its tip is an
ancestor of some OTHER branch that exists on the remote. Any merge counts; there is
no list of integration lines. A local-only branch never holds anything, and the
default branch, protected and exempt names and declared integration lines are never
removed (:func:`branch_cleanup.policy_refusal` with ``refuse_lines``).

Removal is decided greedily over the candidates in name order: a branch is handed
over only when a holder that is not already being removed contains every tip it
has (local and remote). Because ancestry is transitive, any subset of the result
can be deleted and every removed tip is still contained in a branch that stays,
which ends at the default branch.

R2: :func:`remove_handed_over` deletes what R1 proved, with no question asked: the
remote copy through the remote-delete proof and its lease on the proven tip
(:func:`branch_cleanup.delete_remote_branches`), the local branch through the
safe-delete engine re-proving ancestry against the holder
(:func:`branch_safety.delete_branches`), and a linked worktree first only when it
loses nothing. Anything not proven, or a dirty worktree, is left for a person.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import (
    _never_work,
    _remove_worktree,
    delete_remote_branches,
    dispose_proven_leftovers,
    linked_worktrees,
    policy_refusal,
    worktree_blockers,
)
from claude_code_hooks_daemon.core.holder_refs import (
    HOLDERS_PREFIX,
    fetch_holder_refs,
    local_patterns,
    to_remote,
)
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck, default_live_check
from claude_code_hooks_daemon.core.stack_bottom import OpenPrState, stack_bottom_removable
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches, matches_any_glob
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git
from claude_code_hooks_daemon.utils.github_issue_validity import (
    LIST_LIMIT,
    GhError,
    GhRunner,
    make_gh_runner,
)

logger = logging.getLogger(__name__)

#: The pull request fields that name the branches an open pull request needs.
_PR_FIELDS: Final[str] = "headRefName,baseRefName"

_REMOTES_PREFIX: Final[str] = "refs/remotes/"
#: Names shown in the one-line summary before it says how many more.
SUMMARY_NAMES: Final[int] = 8
#: A linked worktree touched more recently than this is a live work place, never removed.
WORKTREE_GRACE_SECONDS: Final[float] = 3600.0
#: The reflog message git writes when a branch is created; it is not work on the branch.
_CREATED_FROM: Final[str] = "branch: Created from"
#: Files in a worktree's admin dir that git touches whenever the worktree is used.
_TOUCHED: Final[tuple[str, ...]] = ("logs/HEAD", "index", "HEAD")


@dataclass(frozen=True)
class Handover:
    """A branch proven handed over: its tips and the remote ref that holds them."""

    name: str
    holder: str
    local_tip: str | None
    remote_tip: str | None
    holder_tip: str = ""
    remote_twin: bool = False


@dataclass(frozen=True)
class HandoverRemoval:
    """What :func:`remove_handed_over` removed, and what it left for a person (with why)."""

    local: tuple[str, ...] = ()
    remote: tuple[str, ...] = ()
    worktrees: tuple[Path, ...] = ()
    kept: tuple[str, ...] = ()
    #: Every branch name the proof reached (removed or kept), so a caller never parses text.
    judged: tuple[str, ...] = ()
    #: The names kept ONLY for the worktree grace; any other keep reason is not listed here.
    grace_kept: tuple[str, ...] = ()

    def summary(self) -> str | None:
        """ONE line naming what was removed and how many were kept, or None for neither."""
        names = sorted({*self.local, *(ref.partition("/")[2] for ref in self.remote)})
        kept = f"kept {len(self.kept)} for a person (the daemon log says why)"
        if not names:
            return f"Branch hygiene: removed nothing; {kept}." if self.kept else None
        shown = ", ".join(names[:SUMMARY_NAMES])
        more = len(names) - SUMMARY_NAMES
        tail = f" and {more} more" if more > 0 else ""
        parts = [f"{len(self.local)} local", f"{len(self.remote)} remote"]
        if self.worktrees:
            parts.append(f"{len(self.worktrees)} worktree(s)")
        return (
            f"Branch hygiene: removed {len(names)} merged (handed-over) branch(es): "
            f"{shown}{tail} ({', '.join(parts)}; each tip is held by a surviving remote branch)"
            + (f"; {kept}." if self.kept else ".")
        )


class HandoverReadError(RuntimeError):
    """git could not list the refs, so nothing is judged handed over."""


def _listed(
    repo: Path, config: BranchesConfig
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """``(local name -> tip, remote name -> tip, holder copy ref -> tip)``, one listing.

    The third map holds the local copies of the remote's non-branch holder refs
    (none by default; any configured non-branch namespace, :mod:`holder_refs`),
    keyed by their full name.
    """
    prefix = f"{_REMOTES_PREFIX}{config.remote}/"
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(objecttype) %(refname)",
        HEADS_PREFIX.rstrip("/"),
        prefix.rstrip("/"),
        *local_patterns(config),
        timeout=Timeout.GIT_CONTEXT,
    )
    if listing.returncode != 0:
        raise HandoverReadError(f"git for-each-ref failed: {listing.stderr.strip()}")
    local: dict[str, str] = {}
    remote_tips: dict[str, str] = {}
    holder_tips: dict[str, str] = {}
    for line in listing.stdout.splitlines():
        sha, _, rest = line.partition(" ")
        kind, _, ref = rest.partition(" ")
        if kind != "commit":
            continue
        if ref.startswith(HEADS_PREFIX):
            local[ref.removeprefix(HEADS_PREFIX)] = sha
        elif ref.startswith(prefix) and ref != f"{prefix}HEAD":
            remote_tips[ref.removeprefix(prefix)] = sha
        elif ref.startswith(HOLDERS_PREFIX):
            holder_tips[ref] = sha
    return local, remote_tips, holder_tips


class _Containment:
    """The remote refs holding each tip, one ``for-each-ref --contains`` per tip.

    A holder is a remote branch NAME, or the full name of a local copy of a remote
    non-branch holder ref (it starts with ``refs/``, so the two never collide).
    """

    def __init__(self, repo: Path, config: BranchesConfig) -> None:
        self._repo = repo
        self._prefix = f"{_REMOTES_PREFIX}{config.remote}/"
        self._patterns = [self._prefix.rstrip("/"), *local_patterns(config)]
        self._held: dict[str, frozenset[str]] = {}

    def holders(self, tip: str) -> frozenset[str]:
        """The holders whose tip contains ``tip``; empty when git fails."""
        if tip not in self._held:
            found = run_git(
                self._repo,
                "for-each-ref",
                f"--contains={tip}",
                "--format=%(refname)",
                *self._patterns,
                timeout=Timeout.GIT_CONTEXT,
            )
            if found.returncode != 0:
                logger.warning("branch_handover: --contains %s failed; the tip has no holder", tip)
                self._held[tip] = frozenset()
            else:
                listed = found.stdout.splitlines()
                self._held[tip] = frozenset(
                    {
                        ref.removeprefix(self._prefix)
                        for ref in listed
                        if ref.startswith(self._prefix) and ref != f"{self._prefix}HEAD"
                    }
                    | {ref for ref in listed if ref.startswith(HOLDERS_PREFIX)}
                )
        return self._held[tip]


class _Work:
    """Whether a branch ever carried commits of its own (review B2).

    A tip equal to its base is a NEW branch as often as a merged one, so ancestry alone
    never proves a hand-over. A local branch with a reflog needs an entry other than
    its creation; with no reflog to read (a remote-only copy, or one expired), a tip
    off the remote default's first-parent chain (where a no-fast-forward merge puts a
    branch's own commits) is the evidence.
    """

    def __init__(self, repo: Path, remote: str, default: str) -> None:
        self._repo = repo
        self._default_ref = f"{_REMOTES_PREFIX}{remote}/{default}"
        self._chain: frozenset[str] | None = None

    def _reflog(self, name: str) -> list[str] | None:
        """The branch's reflog messages; None when it has no reflog, [] when unreadable."""
        exists = run_git(
            self._repo, "reflog", "exists", f"{HEADS_PREFIX}{name}", timeout=Timeout.GIT_CONTEXT
        )
        if exists.returncode != 0:
            return None
        log = run_git(
            self._repo,
            "reflog",
            "show",
            "--format=%gs",
            f"{HEADS_PREFIX}{name}",
            "--",
            timeout=Timeout.GIT_CONTEXT,
        )
        # A failed read is no evidence of work: the branch is not carried (kept).
        return log.stdout.splitlines() if log.returncode == 0 else []

    def _on_default_chain(self, tip: str) -> bool:
        if self._chain is None:
            listed = run_git(
                self._repo,
                "rev-list",
                "--first-parent",
                self._default_ref,
                "--",
                timeout=Timeout.GIT_CONTEXT,
            )
            # Unreadable: every tip counts as on the chain, so nothing is judged by it.
            self._chain = frozenset(listed.stdout.split()) if listed.returncode == 0 else None
            if self._chain is None:
                return True
        return tip in self._chain

    def carried(
        self, name: str, local_tip: str | None, tips: Sequence[str], others: frozenset[str]
    ) -> bool:
        """True when the branch shows commits of its own.

        With no reflog (a remote-only name, or an expired one), remote facts decide:
        a tip EQUAL to another holder's tip is a copy or a fresh branch, never carried
        (review I-B), and one tip must sit off the default's first-parent chain.
        """
        entries = self._reflog(name) if local_tip is not None else None
        if entries is not None:
            return any(not entry.startswith(_CREATED_FROM) for entry in entries)
        if any(tip in others for tip in tips):
            return False
        return any(not self._on_default_chain(tip) for tip in tips)


def is_final_holder(holder: str, config: BranchesConfig, default: str) -> bool:
    """True when a holder ends the chain: the default, an integration line or a holder copy.

    The one rule for "this ref keeps the work": a tip held only by another unmerged
    work branch is the bottom of a stack, not handed over.
    """
    return (
        holder == default
        or holder.startswith("refs/")
        or matches_any_glob(holder, config.integration_lines)
    )


def handed_over(
    repo: Path, config: BranchesConfig, default: str, keep: Collection[str] = ()
) -> tuple[Handover, ...]:
    """Every branch R1 proves handed over, each with the surviving remote holder.

    A branch with no commits of its own is never handed over (:class:`_Work`), nor
    one named in ``keep`` (the head or base of an open pull request). A tip held only
    by a child's remote branch is a stack bottom: it is handed over like any other
    unless an open pull request names it (:func:`stack_bottom_verdict`, Plan 00665 C8).

    Raises:
        HandoverReadError: git could not list the refs.
    """
    local, remote_tips, holder_tips = _listed(repo, config)
    containment = _Containment(repo, config)
    work = _Work(repo, config.remote, default)
    prs = OpenPrState.known(frozenset(keep))

    removing: set[str] = set()
    candidates: list[tuple[str, set[str]]] = []
    for name in sorted(set(local) | set(remote_tips)):
        if policy_refusal(name, config, default, refuse_lines=True) is not None:
            continue
        tips = [tip for tip in (local.get(name), remote_tips.get(name)) if tip is not None]
        others = frozenset(
            {sha for other, sha in remote_tips.items() if other != name} | set(holder_tips.values())
        )
        if not work.carried(name, local.get(name), tips, others):
            continue
        common: set[str] | None = None
        for tip in tips:
            # A branch at the very same tip is a twin, not a child: it holds nothing more.
            usable = (
                {
                    h
                    for h in containment.holders(tip)
                    if is_final_holder(h, config, default) or remote_tips.get(h) != tip
                }
                - {name}
                - removing
            )
            common = usable if common is None else common & usable
        # A holder may be the child's remote branch: the bottom of a stack is then handed
        # over too, unless an open pull request names it (the one shared rule).
        held_by = min(common) if common else None
        if not common or not stack_bottom_removable(name, held_by=held_by, prs=prs):
            continue
        removing.add(name)
        candidates.append((name, common))
    # Name a holder that SURVIVES the whole run: never another branch this run removes
    # (the last-holder trap). Transitivity guarantees one: the chain of holders ends at a
    # ref outside the deletion set, and that ref contains every tip below it.
    found: list[Handover] = []
    for name, common in candidates:
        survivors = common - removing
        if not survivors:
            continue
        # The default first, then a branch, then a non-branch holder copy.
        holder = min(survivors, key=lambda h: (h != default, h.startswith("refs/"), h))
        copy = holder.startswith("refs/")
        found.append(
            Handover(
                name,
                holder if copy else f"{_REMOTES_PREFIX}{config.remote}/{holder}",
                local.get(name),
                remote_tips.get(name),
                holder_tips[holder] if copy else remote_tips[holder],
                remote_twin=_twin(name, remote_tips, default),
            )
        )
    return tuple(found)


#: A branch name to (local tip, holder ref) when a live remote ref holds that tip.
HolderProofFn = Callable[[str], "tuple[str, str] | None"]


def live_holder_proof(
    repo: Path,
    config: BranchesConfig,
    default: str,
    *,
    pr_lookup: Callable[[Path], frozenset[str]] | None = None,
) -> HolderProofFn:
    """A branch-name proof that another remote ref holds its tip, read live (Plan 00656).

    The same R1 proof as handed_over, plus the remote's CURRENT tip of the holder: a
    tracking ref can be stale, so a holder that moved, is gone or cannot be reached
    proves nothing. Read once, on the first question. Any unreadable input (git, the
    remote, the open pull requests) means no proof for every branch.
    """
    state: dict[str, dict[str, tuple[str, str]]] = {}

    def read() -> dict[str, tuple[str, str]]:
        lookup = open_pr_branches if pr_lookup is None else pr_lookup
        if not fetch_holder_refs(repo, config):
            return {}
        try:
            found = handed_over(repo, config, default, keep=lookup(repo))
        except (HandoverReadError, GhError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="holder proof unavailable, so no branch is proven held",
                level=logging.WARNING,
            )
            return {}
        live = _live_holders(repo, config) if found else {}
        if live is None:
            return {}
        proven: dict[str, tuple[str, str]] = {}
        for handover in found:
            ref = _holder_on_remote(config, handover.holder)
            if handover.local_tip is not None and live.get(ref) == handover.holder_tip:
                proven[handover.name] = (handover.local_tip, handover.holder)
        return proven

    def proof(branch: str) -> tuple[str, str] | None:
        if "proven" not in state:
            state["proven"] = read()
        return state["proven"].get(branch)

    return proof


def _twin(name: str, remote_tips: dict[str, str], default: str) -> bool:
    """The name's remote tip equals another non-default remote branch's tip (review I-C)."""
    tip = remote_tips.get(name)
    return tip is not None and any(
        sha == tip for other, sha in remote_tips.items() if other not in (name, default)
    )


def open_pr_branches(repo: Path, run_gh: GhRunner | None = None) -> frozenset[str]:
    """Head and base branch names of every open pull request.

    One ``gh pr list`` per run. A listing as long as the limit may have stopped
    short, so it is refused like any other unreadable answer: an open pull request
    must never lose its branch.

    Raises:
        GhError: When gh is missing or failing, or its answer is unreadable or may
            be incomplete. The caller then keeps every branch.
    """
    run = run_gh if run_gh is not None else make_gh_runner(cwd=repo)
    out = run(["pr", "list", "--state", "open", "--limit", str(LIST_LIMIT), "--json", _PR_FIELDS])
    try:
        rows = json.loads(out)
    except json.JSONDecodeError as exc:
        raise GhError("gh pr list printed no JSON") from exc
    if not isinstance(rows, list):
        raise GhError("gh pr list printed no list")
    if len(rows) >= LIST_LIMIT:
        raise GhError(f"gh pr list returned {LIST_LIMIT} open pull requests; may be incomplete")
    return frozenset(
        value
        for row in rows
        if isinstance(row, dict)
        for value in (row.get("headRefName"), row.get("baseRefName"))
        if isinstance(value, str)
    )


def held_by_remote_branches(repo: Path, config: BranchesConfig, default: str) -> dict[str, str]:
    """Every branch whose tip a remote holder holds, name to holder ref, ignoring pull requests.

    The report judges each against the shared stack-bottom rule with the real pull
    request state, so none is excluded here.

    Raises:
        HandoverReadError: git could not list the refs.
    """
    return {h.name: h.holder for h in handed_over(repo, config, default, keep=())}


def read_open_pr_state(
    repo: Path, pr_lookup: Callable[[Path], frozenset[str]] | None = None
) -> OpenPrState:
    """The open pull request names, or the reason they could not be read (fail safe)."""
    lookup = open_pr_branches if pr_lookup is None else pr_lookup
    try:
        return OpenPrState.known(lookup(repo))
    except GhError as exc:
        return OpenPrState.unreadable(str(exc))


def _live_holders(repo: Path, config: BranchesConfig) -> dict[str, str] | None:
    """Every holder namespace's refs as the remote holds them NOW (full ref -> sha).

    None when the remote cannot be reached.
    """
    listing = run_git(
        repo,
        "ls-remote",
        "--refs",
        config.remote,
        *config.holder_namespaces,
        timeout=Timeout.GIT_LS_REMOTE,
    )
    if listing.returncode != 0:
        return None
    live: dict[str, str] = {}
    for line in listing.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        live[ref] = sha
    return live


def _holder_on_remote(config: BranchesConfig, holder: str) -> str:
    """The remote ref a handover's holder stands for."""
    tracking = f"{_REMOTES_PREFIX}{config.remote}/"
    if holder.startswith(tracking):
        return f"{HEADS_PREFIX}{holder.removeprefix(tracking)}"
    return to_remote(config.remote, holder)


def _last_touched(tree: Path) -> float:
    """Newest mtime of the worktree directory and the files git touches when it is used."""
    found = run_git(tree, "rev-parse", "--absolute-git-dir", timeout=Timeout.GIT_CONTEXT)
    paths = [tree]
    if found.returncode == 0:
        admin = Path(found.stdout.strip())
        paths.extend(admin / rel for rel in _TOUCHED)
    stamps = [path.stat().st_mtime for path in paths if path.exists()]
    # Unreadable: treat it as touched now, so the grace keeps it.
    return max(stamps) if stamps else time.time()


def _still_proven(repo: Path, name: str, handover: Handover) -> bool:
    """The local proof re-run (review I2): same tip, still an ancestor of the holder."""
    tip = run_git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        f"{HEADS_PREFIX}{name}",
        timeout=Timeout.GIT_CONTEXT,
    )
    if tip.returncode != 0 or tip.stdout.strip() != handover.local_tip:
        return False
    held = run_git(
        repo,
        "merge-base",
        "--is-ancestor",
        str(handover.local_tip),
        handover.holder_tip,
        timeout=Timeout.GIT_CONTEXT,
    )
    return held.returncode == 0


def _current_branch(repo: Path) -> str | None:
    head = run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=Timeout.GIT_CONTEXT)
    return head.stdout.strip() or None if head.returncode == 0 else None


def remove_handed_over(
    repo: Path,
    config: BranchesConfig,
    default: str,
    handovers: Sequence[Handover],
    *,
    now: float | None = None,
    live_check: LiveCheck | None = None,
    owner_cleanup: bool = False,
) -> HandoverRemoval:
    """Remove each handed-over branch: remote copy, clean linked worktree, local branch.

    ``owner_cleanup`` is the owning seat's own post-merge cleanup: the worktree grace
    is skipped for a branch the proof, the liveness check and the clean-worktree
    check all pass. Every other check still runs and still keeps on doubt; the
    periodic sweep of other sessions' work leaves it False and keeps the grace.

    A branch an agent is still working in (``live_check``, see :mod:`live_agent_work`)
    is kept whole, remote copy included, with the reason.

    Nothing here asks a question. A remote copy goes only when the remote-delete
    proof accepts it and its live tip still equals the proven one (the lease); a local
    branch goes only when the safe-delete engine re-proves its tip against the holder.
    A branch checked out in the main checkout or in a worktree that would lose a path
    is kept, with the reason, for a person.

    Before any local delete the holder's LIVE tip is read from the remote (review B1):
    a tracking ref can be hours stale, so a holder deleted or rewritten upstream, or a
    remote that cannot be reached, keeps the local branch. The local proof is re-run
    before a worktree is removed (review I2), and a worktree used within
    :data:`WORKTREE_GRACE_SECONDS` is kept (review B2).
    """
    clock = time.time() if now is None else now
    kept: list[str] = []
    worktrees = linked_worktrees(repo)
    check = live_check or default_live_check(
        repo, config, untracked=get_untracked_dir(repo), judge_unstarted=False
    )
    judged = tuple(each.name for each in handovers)
    grace_kept: list[str] = []
    idle: list[Handover] = []
    for each in handovers:
        why = check(each.name, worktrees.get(each.name))
        if why is None:
            idle.append(each)
        else:
            kept.append(f"{each.name}: {why}")
    handovers = idle
    for twin in (h for h in handovers if h.remote_tip is not None and h.remote_twin):
        kept.append(f"{twin.name}: its remote tip equals another remote branch's tip")
    remote_names = [h.name for h in handovers if h.remote_tip is not None and not h.remote_twin]
    remote_gone: tuple[str, ...] = ()
    if remote_names:
        report = delete_remote_branches(repo, config, default, remote_names)
        remote_gone = report.deleted_remote
        kept.extend(report.skipped)
    current = _current_branch(repo)
    never_work = _never_work(config, default, refuse_lines=True)
    regenerable = config.cleanup_after_merge.regenerable
    local_gone: list[str] = []
    removed_trees: list[Path] = []
    locals_ = [h for h in handovers if h.local_tip is not None]
    live = _live_holders(repo, config) if locals_ else {}
    for handover in locals_:
        name = handover.name
        holder_ref = _holder_on_remote(config, handover.holder)
        if live is None:
            kept.append(f"{name}: the remote could not be reached to check its holder live")
            continue
        if live.get(holder_ref) != handover.holder_tip:
            kept.append(f"{name}: its holder {holder_ref} has moved or gone on the live remote")
            continue
        if name == current:
            kept.append(f"{name}: checked out in the main checkout")
            continue

        tree = worktrees.get(name)
        if tree is not None:
            if not owner_cleanup and clock - _last_touched(tree) < WORKTREE_GRACE_SECONDS:
                kept.append(f"{name}: its worktree {tree} was used within the grace period")
                grace_kept.append(name)
                continue
            blockers = worktree_blockers(tree, regenerable)
            if blockers and not _still_proven(repo, name, handover):
                kept.append(f"{name}: its tip moved or left its holder since it was proven")
                continue
            held = dispose_proven_leftovers(repo, tree, blockers)
            if held is not None:
                kept.append(f"{name}: its worktree {tree} is kept: {held}")
                continue
            if not _still_proven(repo, name, handover):
                kept.append(f"{name}: its tip moved or left its holder since it was proven")
                continue
            refusal = _remove_worktree(repo, tree, regenerable=regenerable)
            if refusal is not None:
                kept.append(f"{name}: git refused to remove its worktree: {refusal}")
                continue
            removed_trees.append(tree)
        deleted = delete_branches(
            repo,
            [name],
            protected_names=never_work,
            targets=[handover.holder],
            content_tier=False,
        )
        if name in deleted.deleted:
            local_gone.append(name)
        else:
            kept.append(f"{name}: " + "; ".join(deleted.blockers or ("the proof refused it",)))
    for line in kept:
        logger.info("branch hygiene kept %s", line)
    return HandoverRemoval(
        local=tuple(local_gone),
        remote=tuple(remote_gone),
        worktrees=tuple(removed_trees),
        kept=tuple(kept),
        judged=judged,
        grace_kept=tuple(grace_kept),
    )
