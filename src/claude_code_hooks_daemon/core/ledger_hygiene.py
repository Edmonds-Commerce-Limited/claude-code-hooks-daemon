"""Report what the active-wip ledger and its namespace hold that nothing needs.

Report only: nothing here clears an entry or deletes a ref. A stale entry (its branch is
gone, or merged into the default) charges ``branches.wip.cap`` until it is cleared, and a
ref under ``refs/hooks-daemon/`` other than the ledger is not a branch at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.active_wip import (
    ACTIVE_WIP_REF,
    ActiveWipError,
    read_active_wip,
    stale_ledger_reasons,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

_NAMESPACE = "refs/hooks-daemon/"


@dataclass(frozen=True)
class LedgerHygiene:
    """The stale ledger entries (``(branch, reason)``) and the non-branch refs found."""

    stale: tuple[tuple[str, str], ...] = ()
    non_branch_refs: tuple[str, ...] = ()


def _non_branch_refs(repo: Path) -> tuple[str, ...]:
    """Every ref under ``refs/hooks-daemon/`` except the ledger, sorted."""
    listing = run_git(
        repo, "for-each-ref", "--format=%(refname)", _NAMESPACE, timeout=Timeout.GIT_CONTEXT
    )
    if listing.returncode != 0:
        return ()
    return tuple(sorted(ref for ref in listing.stdout.split() if ref and ref != ACTIVE_WIP_REF))


def read_ledger_hygiene(
    repo: Path, remote: str, *, default_ref: str | None = None, fetch: bool = False
) -> LedgerHygiene:
    """The stale entries and non-branch refs of ``repo``; an unreadable ledger has no entries."""
    try:
        reading = read_active_wip(repo, remote=remote, fetch=fetch)
    except ActiveWipError:
        return LedgerHygiene(non_branch_refs=_non_branch_refs(repo))
    reasons = stale_ledger_reasons(
        repo, [entry.branch for entry in reading.entries], remote=remote, default_ref=default_ref
    )
    return LedgerHygiene(
        stale=tuple(sorted(reasons.items())), non_branch_refs=_non_branch_refs(repo)
    )


def hygiene_lines(found: LedgerHygiene) -> list[str]:
    """The text report; empty when there is nothing to report."""
    lines: list[str] = []
    if found.stale:
        lines.append(
            f"Stale active-wip entries ({len(found.stale)}; they still count against the cap):"
        )
        lines += [
            f"  {name}: {why}; release it with `hooks-daemon active-wip clear {name}`"
            for name, why in found.stale
        ]
    if found.non_branch_refs:
        count = len(found.non_branch_refs)
        noun = "ref" if count == 1 else "refs"
        lines.append(f"{count} non-branch {noun} under {_NAMESPACE} (report only):")
        lines += [f"  {ref}" for ref in found.non_branch_refs]
    return lines


def hygiene_json(found: LedgerHygiene) -> dict[str, object]:
    """The JSON form of :func:`hygiene_lines`."""
    return {
        "stale_entries": [{"branch": name, "reason": why} for name, why in found.stale],
        "non_branch_refs": {
            "count": len(found.non_branch_refs),
            "refs": list(found.non_branch_refs),
        },
    }
