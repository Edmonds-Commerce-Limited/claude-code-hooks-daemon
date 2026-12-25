"""Merged is handed over: find and remove branches the remote default already holds (Plan 00656).

Every verdict is the one delete decision (:mod:`branch_delete_decision`): a local
branch is removable when its tip is an ancestor of the remote default, or of a live,
up-to-date remote branch that is itself not deleted in the run. The default, protected
and exempt names, integration lines, ``release/*`` and active-wip branches are never
removed. A remote copy is judged by the same decision, holders limited to the default,
an integration line or ``release/*``.

:func:`remove_handed_over` deletes what was proven, with no question asked. A branch
checked out in an idle, clean linked worktree and proven by the default is detached
there first (no file is touched); one checked out anywhere and proven only by a holder
is kept. Anything not proven is left for a person.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import (
    _never_work,
    _remove_worktree,
    delete_remote_branches,
    linked_worktrees,
    own_history_reason,
    policy_refusal,
    reap_leftovers,
    removal_regenerable,
    worktree_blockers,
)
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    detach_for_delete,
    live_heads,
    standard_refusals,
    undo_detach_note,
)
from claude_code_hooks_daemon.core.branch_open_pr_record import open_pr_rows
from claude_code_hooks_daemon.core.detached_worktrees import PendingNotice
from claude_code_hooks_daemon.core.holder_refs import HOLDERS_PREFIX, local_patterns, to_remote
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck, default_live_check
from claude_code_hooks_daemon.core.stack_bottom import OpenPrState, stack_bottom_removable
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner
from claude_code_hooks_daemon.utils.name_preview import capped_names

logger = logging.getLogger(__name__)

_REMOTES_PREFIX: Final[str] = "refs/remotes/"
#: Names shown in the one-line summary before it says how many more.
SUMMARY_NAMES: Final[int] = 8
#: How many whole removals, done or waiting, the summary spells out.
WHOLE_LINES: Final[int] = 3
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


@dataclass(frozen=True)
class HandoverRemoval:
    """What :func:`remove_handed_over` removed, and what it left for a person (with why)."""

    local: tuple[str, ...] = ()
    remote: tuple[str, ...] = ()
    worktrees: tuple[Path, ...] = ()
    kept: tuple[str, ...] = ()
    #: Every branch name the proof reached (removed or kept), so a caller never parses text.
    judged: tuple[str, ...] = ()
    #: The names kept ONLY for the worktree grace or until a whole removal may run; any
    #: other keep reason is not listed here.
    grace_kept: tuple[str, ...] = ()
    #: The whole reap's line for each worktree removed with its ignored files.
    whole: tuple[str, ...] = ()
    #: The done worktrees a later run removes whole, once nothing uses them.
    waiting: tuple[Path, ...] = ()
    #: The done detached worktrees no shown line has named yet (GitHub #1155).
    noticed: tuple[PendingNotice, ...] = ()
    #: Every worktree the run judged by its path, so that nothing judges it again.
    looked: tuple[Path, ...] = ()

    @property
    def named(self) -> tuple[PendingNotice, ...]:
        """The detached worktrees :meth:`summary` names: showing that line starts their day."""
        return self.noticed[:WHOLE_LINES]

    def summary(self) -> str | None:
        """ONE line: what was removed, how many were kept, and what whole removals delete.

        None when there is nothing to say.
        """
        parts = [part for part in (self._counts(), *self._whole_removals()) if part is not None]
        return " ".join(parts) if parts else None

    def _whole_removals(self) -> tuple[str, ...]:
        """What was deleted with a worktree, and the warning about the ones still to go."""
        parts: list[str] = []
        if self.whole:
            more = len(self.whole) - WHOLE_LINES
            tail = f"; and {more} more (the daemon log names each)" if more > 0 else ""
            parts.append(f"{'; '.join(self.whole[:WHOLE_LINES])}{tail}.")
        if self.waiting:
            from claude_code_hooks_daemon.core.whole_worktree_reap import WHOLE_WARNING

            names = capped_names([str(path) for path in self.waiting], WHOLE_LINES)
            parts.append(
                f"{len(self.waiting)} done worktree(s) will be removed whole once nothing uses "
                f"them and their wait has passed ({names}). For each: {WHOLE_WARNING}."
            )
        if self.noticed:
            more = len(self.noticed) - len(self.named)
            parts.append(
                f"{len(self.named)} done worktree(s) on a detached HEAD will be removed 24 hours "
                f"from now: {'; '.join(str(notice.path) for notice in self.named)}. "
                "To keep one: `git worktree lock <path>`."
                + (f" {more} more will be named in a later line." if more else "")
            )
        return tuple(parts)

    def _counts(self) -> str | None:
        """The removed branches and worktrees and the number kept, or None for neither."""
        names = sorted({*self.local, *(ref.partition("/")[2] for ref in self.remote)})
        kept = f"kept {len(self.kept)} for a person (the daemon log says why)"
        if not names and self.worktrees:
            return f"Branch hygiene: removed {len(self.worktrees)} done worktree(s)" + (
                f"; {kept}." if self.kept else "."
            )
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

    A holder is a remote branch name; copies of non-branch holder refs are not read.
    """

    def __init__(self, repo: Path, config: BranchesConfig) -> None:
        self._repo = repo
        self._prefix = f"{_REMOTES_PREFIX}{config.remote}/"
        self._held: dict[str, frozenset[str]] = {}

    def holders(self, tip: str) -> frozenset[str]:
        """The holders whose tip contains ``tip``; empty when git fails."""
        if tip not in self._held:
            found = run_git(
                self._repo,
                "for-each-ref",
                f"--contains={tip}",
                "--format=%(refname)",
                self._prefix.rstrip("/"),
                timeout=Timeout.GIT_CONTEXT,
            )
            if found.returncode != 0:
                logger.warning("branch_handover: --contains %s failed; the tip has no holder", tip)
                self._held[tip] = frozenset()
            else:
                self._held[tip] = frozenset(
                    ref.removeprefix(self._prefix)
                    for ref in found.stdout.splitlines()
                    if ref.startswith(self._prefix) and ref != f"{self._prefix}HEAD"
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


def handed_over(
    repo: Path, config: BranchesConfig, default: str, keep: Collection[str] = ()
) -> tuple[Handover, ...]:
    """Every branch R1 proves handed over, each with the surviving remote holder.

    A branch with no commits of its own is never handed over (:class:`_Work`), nor
    one named in ``keep`` (the head or base of an open pull request). A tip held only
    by another work branch (a stack's child) is not merged and is never handed over.

    Raises:
        HandoverReadError: git could not list the refs.
    """
    local, remote_tips, holder_tips = _listed(repo, config)
    work = _Work(repo, config.remote, default)
    prs = OpenPrState.known(frozenset(keep))
    live = live_heads(repo, config.remote)
    refusals = standard_refusals(repo, remote=config.remote)

    candidates = [
        name
        for name in sorted(set(local) | set(remote_tips))
        if policy_refusal(name, config, default) is None
        and work.carried(
            name,
            local.get(name),
            [tip for tip in (local.get(name), remote_tips.get(name)) if tip is not None],
            frozenset(
                {sha for other, sha in remote_tips.items() if other != name}
                | set(holder_tips.values())
            ),
        )
    ]
    local_decisions = _decide_local_batch(
        repo, config, default, [n for n in candidates if n in local], live, refusals
    )
    remote_decisions = (
        decide_deletions(
            repo,
            config,
            default,
            [n for n in candidates if n in remote_tips],
            scope=Scope.REMOTE,
            live_tips=live,
            refusals=refusals,
        )
        if live is not None
        else {}
    )
    found: list[Handover] = []
    for name in candidates:
        local_d = local_decisions.get(name)
        remote_d = remote_decisions.get(name)
        if name in local and (local_d is None or not local_d.allowed):
            # Merged but held back by its worktree: still judged, so the removal says why.
            if name in local and _merged_but_held_back(
                repo, name, local[name], f"{_REMOTES_PREFIX}{config.remote}/{default}", refusals
            ):
                found.append(
                    Handover(
                        name,
                        f"{_REMOTES_PREFIX}{config.remote}/{default}",
                        local[name],
                        None,
                        remote_tips.get(default, ""),
                    )
                )
            continue
        chosen = local_d if name in local else remote_d
        if (
            chosen is None
            or not chosen.allowed
            or chosen.holder is None
            or chosen.proof == "superseded"
        ):
            # A superseded holder does not contain the branch, so nothing is handed to it.
            continue
        if not stack_bottom_removable(name, held_by=chosen.holder, prs=prs):
            continue
        found.append(
            Handover(
                name,
                f"{_REMOTES_PREFIX}{config.remote}/{chosen.holder}",
                local.get(name),
                remote_d.tip if remote_d is not None and remote_d.allowed else None,
                chosen.holder_tip or "",
            )
        )
    return tuple(found)


def _merged_but_held_back(
    repo: Path,
    name: str,
    tip: str,
    default_ref: str,
    refusals: Sequence[Callable[[str], str | None]],
) -> bool:
    """True when ``tip`` is already in the default and no keep rule names the branch.

    Such a branch is only held back by its worktree (locked, live, dirty): it stays in the
    list so the removal reports why it was kept. Nothing is deleted on this basis.
    """
    if any(refusal(name) is not None for refusal in refusals):
        return False
    held = run_git(
        repo, "merge-base", "--is-ancestor", tip, default_ref, timeout=Timeout.GIT_CONTEXT
    )
    return held.returncode == 0


def _decide_local_batch(
    repo: Path,
    config: BranchesConfig,
    default: str,
    names: Sequence[str],
    live: Mapping[str, str] | None,
    refusals: Sequence[Callable[[str], str | None]],
) -> dict[str, DeleteDecision]:
    """Local verdicts for the branches that WILL be deleted, as one batch.

    The batch is the set to delete, not every branch asked about: a branch that cannot be
    proven is not deleted, so it may hold another. A branch the whole listing could not
    prove is first judged alone, and the final decision is made over exactly the branches
    that passed, so none of them vouches for another.
    """

    def decide(batch: Sequence[str]) -> dict[str, DeleteDecision]:
        return decide_deletions(
            repo,
            config,
            default,
            batch,
            scope=Scope.LOCAL,
            live_tips=live,
            refusals=refusals,
        )

    first = decide(names)
    batch = {name for name, verdict in first.items() if verdict.allowed}
    batch.update(
        name for name, verdict in first.items() if verdict.unproven and decide([name])[name].allowed
    )
    return decide(sorted(batch))


def open_pr_branches(repo: Path, run_gh: GhRunner | None = None) -> frozenset[str]:
    """Head and base branch names of every open pull request.

    One ``gh pr list`` per run. A listing as long as the limit may have stopped
    short, so it is refused like any other unreadable answer: an open pull request
    must never lose its branch.

    Raises:
        GhError: When gh is missing or failing, or its answer is unreadable or may
            be incomplete. The caller then keeps every branch.
    """
    return frozenset(
        value
        for row in open_pr_rows(repo, run_gh).rows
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
    A branch checked out in the main checkout is kept, with the reason, for a person. A
    worktree holding ignored files is removed whole, or kept with the whole reap's reason.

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
    remote_names = [h.name for h in handovers if h.remote_tip is not None]
    remote_gone: tuple[str, ...] = ()
    if remote_names:
        report = delete_remote_branches(repo, config, default, remote_names)
        remote_gone = report.deleted_remote
        kept.extend(report.skipped)
    never_work = _never_work(config, default)
    regenerable = removal_regenerable()
    local_gone: list[str] = []
    removed_trees: list[Path] = []
    whole: list[str] = []
    waiting: list[Path] = []
    from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap

    reaper = AutomaticWholeReap(repo, config, default, now_fn=lambda: clock)
    locals_ = [h for h in handovers if h.local_tip is not None]
    live = live_heads(repo, config.remote) if locals_ else {}
    refusals = standard_refusals(repo, remote=config.remote)
    decisions: dict[str, DeleteDecision] = {}
    if live is not None and locals_:
        decisions = decide_deletions(
            repo,
            config,
            default,
            [h.name for h in locals_],
            scope=Scope.LOCAL,
            live_tips=live,
            live_check=check,
            refusals=refusals,
        )
    for handover in locals_:
        name = handover.name
        if live is None:
            kept.append(f"{name}: the remote could not be reached to check its holder live")
            continue
        decision = decisions[name]
        if not decision.allowed:
            kept.append(f"{name}: {decision.refusal}")
            continue
        tree = decision.checkout
        if tree is not None:
            if not owner_cleanup and clock - _last_touched(tree) < WORKTREE_GRACE_SECONDS:
                kept.append(f"{name}: its worktree {tree} was used within the grace period")
                grace_kept.append(name)
                continue
            blockers = worktree_blockers(tree, regenerable)
            history = None if blockers else own_history_reason(repo, tree)
            if blockers or history is not None:
                leftovers = reap_leftovers(
                    repo,
                    tree,
                    blockers,
                    history=history,
                    reaper=reaper,
                    config=config,
                    default=default,
                )
                if leftovers.reaped is None:
                    kept.append(f"{name}: its worktree {tree} is kept: {leftovers.kept}")
                    if leftovers.waits:
                        waiting.append(tree)
                        grace_kept.append(name)
                    continue
                whole.append(leftovers.reaped)
            else:
                failure = detach_for_delete(repo, decision)
                if failure is not None:
                    kept.append(f"{name}: its worktree {tree} is kept: {failure}")
                    continue
                again = decide_deletions(
                    repo,
                    config,
                    default,
                    [name],
                    scope=Scope.LOCAL,
                    live_tips=live,
                    live_check=check,
                    refusals=refusals,
                )[name]
                if not again.allowed or again.checkout is not None:
                    kept.append(
                        f"{name}: {again.refusal or 'still checked out after the detach'}"
                        f"{undo_detach_note(tree, name, decision.tip)}"
                    )
                    continue
                refusal = _remove_worktree(repo, tree, regenerable=regenerable)
                if refusal is not None:
                    kept.append(
                        f"{name}: git refused to remove its worktree: {refusal}"
                        f"{undo_detach_note(tree, name, decision.tip)}"
                    )
                    continue
            removed_trees.append(tree)
        deleted = delete_branches(
            repo,
            [name],
            protected_names=never_work,
            targets=[handover.holder],
            content_tier=False,
            remote=config.remote,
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
        whole=tuple(whole),
        waiting=tuple(waiting),
    )
