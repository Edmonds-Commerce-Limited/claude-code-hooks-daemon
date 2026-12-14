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
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

_NAMESPACE = "refs/hooks-daemon/"


@dataclass(frozen=True)
class LedgerHygiene:
    """The stale ledger entries (``(branch, reason)``) and the non-branch refs found."""

    stale: tuple[tuple[str, str], ...] = ()
    #: Every such ref, local or remote, sorted.
    non_branch_refs: tuple[str, ...] = ()
    #: Those of ``non_branch_refs`` that exist only on the remote.
    remote_only_refs: tuple[str, ...] = ()
    #: Why the refs could not all be listed; the report then says "unknown", never clean.
    refs_unknown: str | None = None


def _local_refs(repo: Path) -> tuple[frozenset[str], str | None]:
    """The refs under ``refs/hooks-daemon/`` except the ledger; or why they cannot be listed."""
    listing = run_git(
        repo, "for-each-ref", "--format=%(refname)", _NAMESPACE, timeout=Timeout.GIT_CONTEXT
    )
    if listing.returncode != 0:
        return frozenset(), f"git for-each-ref failed: {listing.stderr.strip()}"
    return frozenset(ref for ref in listing.stdout.split() if ref and ref != ACTIVE_WIP_REF), None


def _remote_refs(repo: Path, remote: str) -> tuple[frozenset[str], str | None]:
    """The same refs on ``remote`` (``ls-remote``); a repository with no remote has none."""
    remotes = run_git(repo, "remote", timeout=Timeout.GIT_CONTEXT)
    if remotes.returncode != 0:
        return frozenset(), f"git remote failed: {remotes.stderr.strip()}"
    if not remotes.stdout.split():
        return frozenset(), None
    listing = run_git(
        repo,
        "ls-remote",
        remote,
        f"{_NAMESPACE}*",
        timeout=Timeout.GIT_LS_REMOTE,
        env=remote_git_env(),
    )
    if listing.returncode != 0:
        return frozenset(), f"git ls-remote {remote} failed: {listing.stderr.strip()}"
    refs = (line.split("\t", 1)[-1].strip() for line in listing.stdout.splitlines())
    return (
        frozenset(ref for ref in refs if ref.startswith(_NAMESPACE) and ref != ACTIVE_WIP_REF),
        None,
    )


def _non_branch_refs(
    repo: Path, remote: str
) -> tuple[tuple[str, ...], tuple[str, ...], str | None]:
    """``(all refs, remote-only refs, why unknown)`` under ``refs/hooks-daemon/``."""
    local, local_error = _local_refs(repo)
    remote_refs, remote_error = _remote_refs(repo, remote)
    unknown = "; ".join(error for error in (local_error, remote_error) if error) or None
    return (
        tuple(sorted(local | remote_refs)),
        tuple(sorted(remote_refs - local)),
        unknown,
    )


def read_ledger_hygiene(
    repo: Path, remote: str, *, default_ref: str | None = None, fetch: bool = False
) -> LedgerHygiene:
    """The stale entries and non-branch refs of ``repo``; an unreadable ledger has no entries."""
    refs, remote_only, unknown = _non_branch_refs(repo, remote)
    try:
        reading = read_active_wip(repo, remote=remote, fetch=fetch)
    except ActiveWipError:
        return LedgerHygiene(
            non_branch_refs=refs, remote_only_refs=remote_only, refs_unknown=unknown
        )
    reasons = stale_ledger_reasons(
        repo, [entry.branch for entry in reading.entries], remote=remote, default_ref=default_ref
    )
    return LedgerHygiene(
        stale=tuple(sorted(reasons.items())),
        non_branch_refs=refs,
        remote_only_refs=remote_only,
        refs_unknown=unknown,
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
        lines += [
            f"  {ref}{' (remote only)' if ref in found.remote_only_refs else ''}"
            for ref in found.non_branch_refs
        ]
    if found.refs_unknown:
        lines.append(
            f"Non-branch refs under {_NAMESPACE}: unknown, not clean ({found.refs_unknown})"
        )
    return lines


def hygiene_json(found: LedgerHygiene) -> dict[str, object]:
    """The JSON form of :func:`hygiene_lines`."""
    refs: dict[str, object] = {
        "count": len(found.non_branch_refs),
        "refs": list(found.non_branch_refs),
    }
    if found.remote_only_refs:
        refs["remote_only"] = list(found.remote_only_refs)
    if found.refs_unknown:
        refs["unknown"] = found.refs_unknown
    return {
        "stale_entries": [{"branch": name, "reason": why} for name, why in found.stale],
        "non_branch_refs": refs,
    }
