"""A recorded no-value removal as a proof that a worktree's commits hold no value (#696).

The branch-removal ledger (``branches.reject.ledger_path``) records every removal the
no-value vote made, with the tip the vote judged. Such a removal covers a commit only
when every commit in it was judged: the commit equals the judged tip or is an ancestor
of it. A commit with anything beyond the judged tip is never covered.

A worktree on a branch counts only a removal of that same branch: a verdict on another
branch says nothing about this one. A detached worktree has no branch, so any removal
counts, by its tip alone. A removal git refused is no removal. A ledger that cannot be
read, a judged tip this clone lacks, or a git failure proves nothing.

The worktree reap and the merged-worktree disposal share this one record with the
verdict route, so a worktree whose commits a defender already conceded can be reaped.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import BranchesConfig
    from claude_code_hooks_daemon.core.branch_reject import LedgerEntry

_LOG = logging.getLogger(__name__)

#: The proof tier a covered commit is reported with.
CONCEDED_TIER: Final[str] = "conceded"
#: ``git merge-base --is-ancestor`` exits 0 when the first commit is an ancestor (or equal).
_IS_ANCESTOR: Final[int] = 0


@dataclass(frozen=True)
class ConcededRemoval:
    """The recorded removal that judged a commit: the branch removed and its judged tip."""

    branch: str
    tip: str

    def describe(self) -> str:
        """How a report names this proof."""
        return (
            f"every commit in it was judged no value by the recorded removal of "
            f"{self.branch} at {self.tip[:12]}"
        )


#: Asks whether a commit (on a branch, or None when detached) is covered by a removal.
ConcededFn = Callable[[str, "str | None"], "ConcededRemoval | None"]


@dataclass(frozen=True)
class CommittedLedger:
    """A ledger as committed at ``HEAD`` of ``checkout``: its working copy is never read."""

    checkout: Path
    relative: str


def conceded_removal(
    repo: Path,
    commit: str,
    branch: str | None,
    *,
    ledger_paths: Sequence[Path] = (),
    committed: Sequence[CommittedLedger] = (),
    run_fn: Callable[..., Any] = run_git,
) -> ConcededRemoval | None:
    """The recorded removal whose judged tip covers ``commit``, or None.

    ``branch`` is the worktree's branch, or None when it is detached. Every ledger file in
    ``ledger_paths`` and every ledger in ``committed`` is read; one that is missing holds
    nothing, one that is damaged or unreadable proves nothing from any of them.
    """
    return _covering(repo, commit, branch, _removals(ledger_paths, committed, run_fn), run_fn)


def _covering(
    repo: Path,
    commit: str,
    branch: str | None,
    removals: Iterable[LedgerEntry],
    run_fn: Callable[..., Any],
) -> ConcededRemoval | None:
    """The first of ``removals`` whose judged tip covers ``commit``, or None."""
    for line in removals:
        if branch is not None and line.branch != branch:
            continue
        covered = run_fn(repo, "merge-base", "--is-ancestor", commit, line.tip)
        if covered.returncode == _IS_ANCESTOR:
            return ConcededRemoval(branch=line.branch, tip=line.tip)
    return None


def _removals(
    ledger_paths: Sequence[Path],
    committed: Sequence[CommittedLedger],
    run_fn: Callable[..., Any],
) -> list[LedgerEntry]:
    """Every removal the ledgers record as done; none when one of them is unreadable."""
    from claude_code_hooks_daemon.core.branch_reject import (
        RejectError,
        effective_removals,
        read_ledger_entries,
    )

    entries: list[LedgerEntry] = []
    readable = False
    try:
        for path in dict.fromkeys(ledger_paths):
            entries.extend(read_ledger_entries(path))
        for source in dict.fromkeys(committed):
            entries.extend(_committed_entries(source, run_fn))
        readable = True
    except RejectError as exc:
        log_and_continue(_LOG, exc, reason="a removal ledger is unreadable, so it proves nothing")
    return list(effective_removals(entries)) if readable else []


def _held_here(
    repo: Path, removals: Sequence[LedgerEntry], run_fn: Callable[..., Any]
) -> list[LedgerEntry]:
    """The ``removals`` whose judged tip ``repo`` holds; all of them when git cannot say."""
    if not removals:
        return []
    tips = "".join(f"{line.tip}\n" for line in removals)
    listed = run_fn(repo, "rev-list", "--no-walk", "--ignore-missing", "--stdin", stdin_text=tips)
    if listed.returncode != 0:
        return list(removals)
    held = set(listed.stdout.split())
    return [line for line in removals if line.tip in held]


def _committed_entries(source: CommittedLedger, run_fn: Callable[..., Any]) -> list[LedgerEntry]:
    """The entries of ``source`` as committed at its ``HEAD``; none when ``HEAD`` lacks it.

    Raises:
        RejectError: git cannot list or show it, or a committed line is damaged.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectError, ledger_entries_from_text

    listed = run_fn(source.checkout, "ls-tree", "--name-only", "HEAD", "--", source.relative)
    if listed.returncode != 0:
        raise RejectError(f"{source.checkout}: git could not list {source.relative} at HEAD")
    if not listed.stdout.strip():
        return []
    shown = run_fn(source.checkout, "show", f"HEAD:./{source.relative}")
    if shown.returncode != 0:
        raise RejectError(f"{source.checkout}: git could not show {source.relative} at HEAD")
    return ledger_entries_from_text(shown.stdout, f"{source.checkout}:HEAD:{source.relative}")


@dataclass(frozen=True)
class ProjectLedgers:
    """Where a removal of a checkout's branches is recorded, and how each copy is read."""

    files: tuple[Path, ...]
    committed: tuple[CommittedLedger, ...]


def project_ledgers(repo: Path, config: BranchesConfig) -> ProjectLedgers:
    """The ledgers a removal of ``repo``'s branches may be recorded in.

    The ledger is tracked, so each checkout holds its own copy. The main checkout's file is
    read as it stands: the removal route writes it there. A linked worktree's copy is read
    only as committed at its ``HEAD`` (review of #930): an uncommitted edit in the worktree
    being reaped must never count as proof that its commits hold no value.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectError, main_checkout

    relative = config.reject.ledger_path
    try:
        main = main_checkout(repo)
    except RejectError as exc:
        log_and_continue(
            _LOG, exc, reason=f"{repo}: no main checkout, so only its committed ledger is read"
        )
        return ProjectLedgers((), (CommittedLedger(repo, relative),))
    if repo.resolve() == main:
        return ProjectLedgers((main / relative,), ())
    return ProjectLedgers((main / relative,), (CommittedLedger(repo, relative),))


def conceded_removal_fn(
    repo: Path,
    config: BranchesConfig,
    *,
    run_fn: Callable[..., Any] = run_git,
    one_run: bool = False,
) -> ConcededFn:
    """A :data:`ConcededFn` reading ``repo``'s ledgers at the moment it is asked.

    With ``one_run`` they are read at the first question only, and a removal whose judged
    tip this clone lacks is dropped there: a run that asks about many commits then pays no
    git call for it (GitHub #946).
    """
    if one_run:
        return _one_run_fn(repo, config, run_fn)

    def prove(commit: str, branch: str | None) -> ConcededRemoval | None:
        ledgers = project_ledgers(repo, config)
        return conceded_removal(
            repo,
            commit,
            branch,
            ledger_paths=ledgers.files,
            committed=ledgers.committed,
            run_fn=run_fn,
        )

    return prove


def _one_run_fn(repo: Path, config: BranchesConfig, run_fn: Callable[..., Any]) -> ConcededFn:
    """:func:`conceded_removal_fn` for one run over many commits."""

    @cache
    def removals() -> tuple[LedgerEntry, ...]:
        ledgers = project_ledgers(repo, config)
        return tuple(_held_here(repo, _removals(ledgers.files, ledgers.committed, run_fn), run_fn))

    @cache
    def prove(commit: str, branch: str | None) -> ConcededRemoval | None:
        return _covering(repo, commit, branch, removals(), run_fn)

    return prove
