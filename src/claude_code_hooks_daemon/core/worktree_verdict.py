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

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from claude_code_hooks_daemon.utils.git_repo import run_git, run_worktree_status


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
    #: Whether ``blockers`` is scratch alone (:func:`branch_cleanup.scratch_only`: nothing
    #: dirty, and the one kept ignored entry is ``untracked/scratch/``); asked only when
    #: ``blockers`` is not empty.
    scratch_only: Callable[[], bool]
    #: The words for ``blockers`` after ``<name>: `` (:func:`branch_cleanup.blockers_line`).
    describe_blockers: Callable[[Sequence[str]], str]
    #: Why the branch is not proven started-and-merged (:func:`worktree_judging.unstarted_refusal`).
    unstarted: Callable[[], str | None]
    #: Whether the branch's commits are on no remote; read only when commits are unmerged.
    unpushed: Callable[[], bool]
    #: A fact that could not be read (listing, liveness): not judgeable, so a human's.
    human: str | None = None
    #: Why a live agent owns it (:func:`agent_ownership.ownership_refusal`).
    held: str | None = None
    foreign_side: bool = False
    #: Whether every blocker is an untracked or ignored leftover a merged worktree's removal
    #: may delete (Plan 00657); asked only when ``blockers`` is not empty.
    disposable: Callable[[Sequence[str]], bool] = lambda _blockers: False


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
    #: The blockers are leftovers deleted outright (never archived) before the removal.
    dispose_first: bool = False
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


class _GitResult(Protocol):
    """The fields read off a finished git command (no process is spawned here)."""

    returncode: int
    stdout: str


ProofGit = Callable[..., _GitResult]

_UNTRACKED_CODE: Final[str] = "??"


@dataclass(frozen=True)
class WorktreeProof:
    """What a lossless verdict rested on: the tip, the changes and the untracked set.

    Read when the verdict is made and read again just before the removal
    (:func:`proof_change`): the blockers see ignored content and ``git`` refuses
    a dirty tree, but only this notices a commit landed in between.
    """

    tip: str
    #: ``git status --porcelain`` lines that are not untracked paths.
    changed: tuple[str, ...]
    #: ``git status --porcelain`` lines of untracked paths (``?? <path>``).
    untracked: tuple[str, ...]

    def describe(self) -> str:
        """The audit wording: ``tip <12 hex>, N changed, M untracked``."""
        return f"tip {self.tip[:12]}, {len(self.changed)} changed, {len(self.untracked)} untracked"


def read_proof(path: Path, *, run_fn: ProofGit = run_git) -> WorktreeProof | None:
    """The proof for the worktree at ``path``; None when git cannot read it.

    Unreadable is not clean: a caller that gets None refuses.
    """
    tip = run_fn(path, "rev-parse", "HEAD")
    status = run_worktree_status(run_fn, path)
    if tip.returncode != 0 or status.returncode != 0 or not tip.stdout.strip():
        return None
    lines = [line for line in status.stdout.splitlines() if line]
    return WorktreeProof(
        tip=tip.stdout.strip(),
        changed=tuple(line for line in lines if not line.startswith(_UNTRACKED_CODE)),
        untracked=tuple(line for line in lines if line.startswith(_UNTRACKED_CODE)),
    )


def proof_change(before: WorktreeProof | None, after: WorktreeProof | None) -> str | None:
    """What changed between two reads of the proof, or None when nothing did."""
    if before is None or after is None:
        return "the proof could not be read again, so nothing was removed"
    parts: list[str] = []
    if before.tip != after.tip:
        parts.append(f"tip {before.tip[:12]} -> {after.tip[:12]}")
    if before.changed != after.changed:
        parts.append(f"{len(after.changed)} changed path(s) now, {len(before.changed)} before")
    if before.untracked != after.untracked:
        added = sorted(set(after.untracked) - set(before.untracked))
        parts.append(
            f"untracked set changed ({len(before.untracked)} -> {len(after.untracked)}"
            + (f"; new: {', '.join(added[:3])}" if added else "")
            + ")"
        )
    return "; ".join(parts) if parts else None


def foreign_side_verdict() -> WorktreeVerdict:
    """The verdict on a record the other side of a shared checkout made: never removable here."""
    return WorktreeVerdict(VerdictKind.HUMAN, _FOREIGN_DETAIL, foreign_side=True)


def judge_worktree(facts: WorktreeFacts) -> WorktreeVerdict:
    """The verdict for ``facts`` (see the module docstring for the precedence)."""
    if facts.foreign_side:
        return foreign_side_verdict()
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
    disposal = bool(blockers) and facts.disposable(blockers)
    scratch = bool(blockers) and (disposal or facts.scratch_only())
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
        scratch_first=scratch and not disposal,
        dispose_first=disposal,
    )


@dataclass(frozen=True)
class VerdictCounts:
    """Worktrees counted by verdict; a foreign-side worktree is counted only as such."""

    kept: int
    removable: int
    #: Of ``removable``, those whose scratch is archived first.
    removable_scratch: int
    human: int
    foreign_side: int
    #: True when the read stopped at its time budget, so the counts are a floor.
    incomplete: bool = False


def count_verdicts(
    verdicts: Iterable[WorktreeVerdict], *, incomplete: bool = False
) -> VerdictCounts:
    """Count ``verdicts`` into :class:`VerdictCounts`."""
    found = list(verdicts)
    removable = [v for v in found if v.kind is VerdictKind.REMOVE]
    return VerdictCounts(
        kept=sum(1 for v in found if v.kind is VerdictKind.KEEP),
        removable=len(removable),
        removable_scratch=sum(1 for v in removable if v.scratch_first),
        human=sum(1 for v in found if v.kind is VerdictKind.HUMAN and not v.foreign_side),
        foreign_side=sum(1 for v in found if v.foreign_side),
        incomplete=incomplete,
    )


def verdict_summary(counts: VerdictCounts, *, reap_command: str) -> list[str]:
    """The session-start and stop lines: the counts, and the command that clears the removable.

    Silent when nothing needs anyone: kept worktrees alone are ordinary work in
    flight. A read that ran out of time is never silent: its counts are a floor, and
    saying nothing would read as "nothing found". ``reap_command`` is the runnable
    ``worktree-reap --reap``, spelled by the caller for this install.
    """
    nothing_needed = counts.removable == 0 and counts.human == 0 and counts.foreign_side == 0
    if nothing_needed and not counts.incomplete:
        return []
    parts = [f"{counts.kept} kept", f"{counts.removable} removable"]
    if counts.removable_scratch:
        parts[-1] += f" ({counts.removable_scratch} archives its scratch first, restorable)"
    parts += [f"{counts.human} human", f"{counts.foreign_side} foreign-side"]
    partial = " (partial: the read stopped at its time budget)" if counts.incomplete else ""
    lines = [f"Worktrees: {', '.join(parts)}{partial}."]
    if counts.removable:
        lines.append(f"  Clear the removable ones, nothing lost: `{reap_command}`")
    if counts.human:
        lines.append("  A human is needed for the rest: the same command names each reason.")
    if counts.foreign_side:
        lines.append(
            "  A foreign-side worktree was made from the other side of a shared checkout: "
            "never removed from this side."
        )
    return lines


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
