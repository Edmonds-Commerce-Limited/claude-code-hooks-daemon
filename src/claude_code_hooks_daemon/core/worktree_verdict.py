"""The one verdict on a linked worktree (Plan 00646 Task 2.1).

``keep: <reason>``, ``remove: lossless`` or ``human: <reason>``. The reaper
(``worktree-reap``), the sweep (``branch-sweep --clean``) and the session and
stop lines all ask :func:`judge_worktree`, so they cannot disagree about a
worktree. This module is a leaf: it holds no predicate of its own. Callers
hand in what the existing predicates found (the reap problems, the removal
blockers, the sweep's started-and-merged judgement, the liveness and ownership
reads), and this decides which of the three it adds up to.

Precedence, first match wins: a foreign-side worktree (another side of a shared
checkout made it, so only that side can judge it) and an unreadable fact are
``human``; a live owner and the reap problems are ``keep``; ignored content a
removal would lose is ``keep: dirty``; content that is only ``untracked/scratch/``
is removable once archived, unless the branch is unstarted (``keep: young``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

#: The one ignored root a removal may archive first (``regenerable_paths.NEVER_REGENERABLE``).
_SCRATCH_ROOT: Final[str] = "untracked/scratch/"


class VerdictKind(StrEnum):
    """What is done with a worktree."""

    KEEP = "keep"
    REMOVE = "remove"
    HUMAN = "human"


class KeepReason(StrEnum):
    """Why a kept worktree is kept."""

    UNMERGED = "unmerged"
    UNPUSHED = "unpushed"
    DIRTY = "dirty"
    LIVE_PROCESS = "live-process"
    YOUNG = "young"


#: Most urgent first: the reason a verdict leads with when several hold.
_PRECEDENCE: Final[tuple[KeepReason, ...]] = (
    KeepReason.LIVE_PROCESS,
    KeepReason.DIRTY,
    KeepReason.UNPUSHED,
    KeepReason.UNMERGED,
    KeepReason.YOUNG,
)

_FOREIGN_DETAIL: Final[str] = (
    "recorded from the other side of a shared checkout, so only that side can judge or "
    "remove it; nothing here touches it"
)


@dataclass(frozen=True)
class Problem:
    """One reason to keep a worktree, with the words that say it."""

    reason: KeepReason
    text: str


@dataclass(frozen=True)
class WorktreeFacts:
    """What the existing predicates found about one worktree.

    ``blockers`` and ``unstarted`` are lazy: they cost git calls, and are read
    only when nothing earlier already decided the verdict.
    """

    name: str
    #: The reap problems (:func:`worktree_reaping.reap_problems`) and the text built from them.
    problems: tuple[Problem, ...]
    problems_text: str
    #: Paths a removal would lose (:func:`branch_cleanup.worktree_blockers`).
    blockers: Callable[[], Sequence[str]]
    #: The words for ``blockers`` after ``<name>: `` (:func:`branch_cleanup.blockers_line`).
    describe_blockers: Callable[[Sequence[str]], str]
    #: Why the branch is not proven started-and-merged (:func:`worktree_evacuate.unstarted_refusal`).
    unstarted: Callable[[], str | None]
    #: Whether the branch's commits are on no remote; read only when commits are unmerged.
    unpushed: Callable[[], bool]
    #: A fact that could not be read (listing, liveness): not judgeable, so a human's.
    human: str | None = None
    #: Why a live agent owns it (:func:`agent_ownership.ownership_refusal`).
    held: str | None = None
    foreign_side: bool = False


@dataclass(frozen=True)
class WorktreeVerdict:
    """The verdict; ``detail`` is the words after ``<name>: `` unless ``names_worktree``."""

    kind: VerdictKind
    detail: str
    keep: KeepReason | None = None
    reasons: tuple[KeepReason, ...] = ()
    #: The paths a removal would lose; for ``remove`` only the scratch root to archive first.
    blockers: tuple[str, ...] = ()
    scratch_first: bool = False
    foreign_side: bool = False
    #: ``detail`` already starts with the worktree's name (the reap refusal text does).
    names_worktree: bool = False

    @property
    def label(self) -> str:
        """``keep: unmerged``, ``remove: lossless`` or ``human: <reason>``."""
        if self.kind is VerdictKind.KEEP and self.keep is not None:
            return f"keep: {self.keep.value}"
        if self.kind is VerdictKind.REMOVE:
            return "remove: lossless"
        return f"human: {self.detail}"

    def line(self, name: str) -> str:
        """The text printed for ``name`` after ``KEEP    ``."""
        return self.detail if self.names_worktree else f"{name}: {self.detail}"


def judge_worktree(facts: WorktreeFacts) -> WorktreeVerdict:
    """The verdict for ``facts`` (see the module docstring for the precedence)."""
    if facts.foreign_side:
        return WorktreeVerdict(VerdictKind.HUMAN, _FOREIGN_DETAIL, foreign_side=True)
    if facts.human is not None:
        return WorktreeVerdict(VerdictKind.HUMAN, facts.human)
    if facts.held is not None:
        return WorktreeVerdict(
            VerdictKind.KEEP,
            facts.held,
            keep=KeepReason.LIVE_PROCESS,
            reasons=(KeepReason.LIVE_PROCESS,),
        )
    if facts.problems:
        return _problem_keep(facts)
    blockers = tuple(facts.blockers())
    scratch = bool(blockers) and all(item.startswith(_SCRATCH_ROOT) for item in blockers)
    if blockers and not scratch:
        return WorktreeVerdict(
            VerdictKind.KEEP,
            facts.describe_blockers(blockers),
            keep=KeepReason.DIRTY,
            reasons=(KeepReason.DIRTY,),
            blockers=blockers,
        )
    if scratch:
        unstarted = facts.unstarted()
        if unstarted is not None:
            return WorktreeVerdict(
                VerdictKind.KEEP,
                f"evacuation refused: {unstarted}; nothing was changed",
                keep=KeepReason.YOUNG,
                reasons=(KeepReason.YOUNG,),
                blockers=blockers,
            )
    return WorktreeVerdict(
        VerdictKind.REMOVE,
        facts.describe_blockers(blockers) if scratch else "nothing a removal would lose",
        blockers=blockers,
        scratch_first=scratch,
    )


def _problem_keep(facts: WorktreeFacts) -> WorktreeVerdict:
    """``keep`` built from the reap problems, led by the most urgent reason."""
    found = {problem.reason for problem in facts.problems}
    if KeepReason.UNMERGED in found and facts.unpushed():
        found.add(KeepReason.UNPUSHED)
    lead = next(reason for reason in _PRECEDENCE if reason in found)
    return WorktreeVerdict(
        VerdictKind.KEEP,
        facts.problems_text,
        keep=lead,
        reasons=tuple(reason for reason in _PRECEDENCE if reason in found),
        names_worktree=True,
    )
