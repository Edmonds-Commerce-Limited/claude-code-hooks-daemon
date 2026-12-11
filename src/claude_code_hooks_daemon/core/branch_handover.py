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

import logging
from collections.abc import Sequence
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
    policy_refusal,
    worktree_blockers,
)
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git

logger = logging.getLogger(__name__)

_REMOTES_PREFIX: Final[str] = "refs/remotes/"
#: Names shown in the one-line summary before it says how many more.
SUMMARY_NAMES: Final[int] = 8


@dataclass(frozen=True)
class Handover:
    """A branch proven handed over: its tips and the remote ref that holds them."""

    name: str
    holder: str
    local_tip: str | None
    remote_tip: str | None


@dataclass(frozen=True)
class HandoverRemoval:
    """What :func:`remove_handed_over` removed, and what it left for a person (with why)."""

    local: tuple[str, ...] = ()
    remote: tuple[str, ...] = ()
    worktrees: tuple[Path, ...] = ()
    kept: tuple[str, ...] = ()

    def summary(self) -> str | None:
        """ONE line naming what was removed, or None when nothing was."""
        names = sorted({*self.local, *(ref.partition("/")[2] for ref in self.remote)})
        if not names:
            return None
        shown = ", ".join(names[:SUMMARY_NAMES])
        more = len(names) - SUMMARY_NAMES
        tail = f" and {more} more" if more > 0 else ""
        parts = [f"{len(self.local)} local", f"{len(self.remote)} remote"]
        if self.worktrees:
            parts.append(f"{len(self.worktrees)} worktree(s)")
        return (
            f"Branch hygiene: removed {len(names)} merged (handed-over) branch(es): "
            f"{shown}{tail} ({', '.join(parts)}; each tip is held by a surviving remote branch)."
        )


class HandoverReadError(RuntimeError):
    """git could not list the refs, so nothing is judged handed over."""


def _listed(repo: Path, remote: str) -> tuple[dict[str, str], dict[str, str]]:
    """``(local name -> tip, remote name -> tip)`` from one ``for-each-ref``."""
    prefix = f"{_REMOTES_PREFIX}{remote}/"
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(objecttype) %(refname)",
        HEADS_PREFIX.rstrip("/"),
        prefix.rstrip("/"),
        timeout=Timeout.GIT_CONTEXT,
    )
    if listing.returncode != 0:
        raise HandoverReadError(f"git for-each-ref failed: {listing.stderr.strip()}")
    local: dict[str, str] = {}
    remote_tips: dict[str, str] = {}
    for line in listing.stdout.splitlines():
        sha, _, rest = line.partition(" ")
        kind, _, ref = rest.partition(" ")
        if kind != "commit":
            continue
        if ref.startswith(HEADS_PREFIX):
            local[ref.removeprefix(HEADS_PREFIX)] = sha
        elif ref.startswith(prefix) and ref != f"{prefix}HEAD":
            remote_tips[ref.removeprefix(prefix)] = sha
    return local, remote_tips


class _Containment:
    """The remote branches holding each tip, one ``for-each-ref --contains`` per tip."""

    def __init__(self, repo: Path, remote: str) -> None:
        self._repo = repo
        self._prefix = f"{_REMOTES_PREFIX}{remote}/"
        self._held: dict[str, frozenset[str]] = {}

    def holders(self, tip: str) -> frozenset[str]:
        """Remote branch names whose tip contains ``tip``; empty when git fails."""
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


def handed_over(repo: Path, config: BranchesConfig, default: str) -> tuple[Handover, ...]:
    """Every branch R1 proves handed over, each with the surviving remote holder.

    Raises:
        HandoverReadError: git could not list the refs.
    """
    local, remote_tips = _listed(repo, config.remote)
    containment = _Containment(repo, config.remote)
    removing: set[str] = set()
    candidates: list[tuple[str, set[str]]] = []
    for name in sorted(set(local) | set(remote_tips)):
        if policy_refusal(name, config, default, refuse_lines=True) is not None:
            continue
        tips = [tip for tip in (local.get(name), remote_tips.get(name)) if tip is not None]
        common: set[str] | None = None
        for tip in tips:
            usable = set(containment.holders(tip)) - {name} - removing
            common = usable if common is None else common & usable
        if not common:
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
        holder = default if default in survivors else sorted(survivors)[0]
        found.append(
            Handover(
                name,
                f"{_REMOTES_PREFIX}{config.remote}/{holder}",
                local.get(name),
                remote_tips.get(name),
            )
        )
    return tuple(found)


def _current_branch(repo: Path) -> str | None:
    head = run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=Timeout.GIT_CONTEXT)
    return head.stdout.strip() or None if head.returncode == 0 else None


def remove_handed_over(
    repo: Path, config: BranchesConfig, default: str, handovers: Sequence[Handover]
) -> HandoverRemoval:
    """Remove each handed-over branch: remote copy, clean linked worktree, local branch.

    Nothing here asks a question. A remote copy goes only when the remote-delete
    proof accepts it and its live tip still equals the proven one (the lease); a local
    branch goes only when the safe-delete engine re-proves its tip against the holder.
    A branch checked out in the main checkout or in a worktree that would lose a path
    is kept, with the reason, for a person.
    """
    kept: list[str] = []
    remote_names = [h.name for h in handovers if h.remote_tip is not None]
    remote_gone: tuple[str, ...] = ()
    if remote_names:
        report = delete_remote_branches(repo, config, default, remote_names)
        remote_gone = report.deleted_remote
        kept.extend(report.skipped)
    worktrees = linked_worktrees(repo)
    current = _current_branch(repo)
    never_work = _never_work(config, default, refuse_lines=True)
    regenerable = config.cleanup_after_merge.regenerable
    local_gone: list[str] = []
    removed_trees: list[Path] = []
    for handover in handovers:
        if handover.local_tip is None:
            continue
        name = handover.name
        if name == current:
            kept.append(f"{name}: checked out in the main checkout")
            continue
        tree = worktrees.get(name)
        if tree is not None:
            blockers = worktree_blockers(tree, regenerable)
            if blockers:
                kept.append(f"{name}: its worktree {tree} holds {len(blockers)} path(s)")
                continue
            refusal = _remove_worktree(repo, tree)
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
    return HandoverRemoval(
        local=tuple(local_gone),
        remote=tuple(remote_gone),
        worktrees=tuple(removed_trees),
        kept=tuple(kept),
    )
