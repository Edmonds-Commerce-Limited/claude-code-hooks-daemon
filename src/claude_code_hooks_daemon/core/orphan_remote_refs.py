"""Remote-tracking refs no configured remote owns, and which of them lose nothing (GitHub #1025).

A ref under ``refs/remotes/`` belongs to a configured remote when it sits under that
remote's name or under the destination of one of its fetch refspecs. Any other one is an
orphan: no fetch updates it, and ``delete-branch`` cannot reach it. An orphan whose tip is
an ancestor of the default branch's tracking ref holds no commit that ref does not, so
removing it loses nothing; a symbolic ref holds no commit at all. Every other orphan is
kept and reported. The removal is compare-and-swap on the tip the proof read.

The tracking ref may be stale. An ancestor of a stale ``<remote>/<default>`` is still in
the remote's default unless that default was force-pushed since the last fetch, which
this project forbids; as a second holder, the local default branch must hold the tip too
when it exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git

_REMOTES_PREFIX: Final[str] = "refs/remotes/"
_HEADS_PREFIX: Final[str] = "refs/heads/"
_FIELD_SEPARATOR: Final[str] = "\x00"
_REF_FORMAT: Final[str] = "%(refname)%00%(objectname)%00%(symref)"
#: ``merge-base --is-ancestor`` answers 1 for "not an ancestor"; anything else is a failure.
_NOT_ANCESTOR: Final[int] = 1


@dataclass(frozen=True)
class OrphanRef:
    """An orphan proven to lose nothing: its full ref name and the tip the proof read."""

    ref: str
    tip: str
    symbolic: bool = False


@dataclass(frozen=True)
class OrphanFindings:
    """The orphans that may go, and a ``"<ref>: <why>"`` line for each that stays."""

    proven: tuple[OrphanRef, ...] = ()
    kept: tuple[str, ...] = ()


def find_orphans(repo: Path, *, remote: str, default: str) -> OrphanFindings:
    """Every orphan remote-tracking ref in ``repo``, split by whether it loses nothing.

    The holder is ``refs/remotes/<remote>/<default>``; with no such ref nothing is proven.
    A ref listing or remote configuration git cannot read proves nothing either.
    """
    owned = _owned_prefixes(repo)
    if owned is None:
        return OrphanFindings(kept=("refs/remotes: the configured remotes could not be read",))
    listed = run_git(
        repo,
        "for-each-ref",
        f"--format={_REF_FORMAT}",
        _REMOTES_PREFIX,
        timeout=Timeout.GIT_CONTEXT,
    )
    if listed.returncode != 0:
        return OrphanFindings(kept=("refs/remotes: the remote-tracking refs could not be listed",))
    holder = f"{_REMOTES_PREFIX}{remote}/{default}"
    holder_name = f"{remote}/{default}"
    holder_present = _exists(repo, holder)
    local_default = f"{_HEADS_PREFIX}{default}"
    holders = (holder, local_default) if _exists(repo, local_default) else (holder,)
    proven: list[OrphanRef] = []
    kept: list[str] = []
    for line in listed.stdout.splitlines():
        ref, tip, symref = [*line.split(_FIELD_SEPARATOR), "", ""][:3]
        if not ref or any(ref.startswith(prefix) for prefix in owned):
            continue
        if symref:
            proven.append(OrphanRef(ref=ref, tip=tip, symbolic=True))
            continue
        if not holder_present:
            kept.append(f"{ref}: {holder_name} is not there to hold it, so nothing is proven")
            continue
        why_kept = _unheld_reason(repo, tip, holders)
        if why_kept is None:
            proven.append(OrphanRef(ref=ref, tip=tip))
        else:
            kept.append(f"{ref}: {why_kept}, so it is kept")
    return OrphanFindings(proven=tuple(proven), kept=tuple(kept))


def _unheld_reason(repo: Path, tip: str, holders: tuple[str, ...]) -> str | None:
    """None when every holder holds ``tip``; otherwise why it is not proven."""
    for holder in holders:
        held = run_git(
            repo, "merge-base", "--is-ancestor", tip, holder, timeout=Timeout.GIT_CONTEXT
        )
        label = holder.removeprefix(_REMOTES_PREFIX).removeprefix(_HEADS_PREFIX)
        if held.returncode == _NOT_ANCESTOR:
            return f"its tip {tip[:12]} is not held by {label}"
        if held.returncode != 0:
            return f"whether {label} holds it could not be checked"
    return None


def delete_orphans(
    repo: Path, proven: tuple[OrphanRef, ...]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Remove each proven orphan; returns the refs removed and a line for each that was not.

    A plain ref goes only while it still points at the tip its proof read, and by
    ``--no-deref``, so a ref made symbolic since the proof is never followed to the ref it
    names. A symbolic ref is removed with ``symbolic-ref --delete``, which refuses a ref
    that is no longer symbolic, so one replaced by a plain ref since the proof stays.
    """
    deleted: list[str] = []
    failed: list[str] = []
    for orphan in proven:
        args: tuple[str, ...] = (
            ("symbolic-ref", "--delete", orphan.ref)
            if orphan.symbolic
            else ("update-ref", "--no-deref", "-d", orphan.ref, orphan.tip)
        )
        done = run_git(repo, *args, timeout=Timeout.GIT_CONTEXT)
        if done.returncode == 0:
            deleted.append(orphan.ref)
        else:
            why = done.stderr.strip() or f"git {args[0]} exited {done.returncode}"
            failed.append(f"{orphan.ref}: not removed ({why})")
    return tuple(deleted), tuple(failed)


def _owned_prefixes(repo: Path) -> tuple[str, ...] | None:
    """The ref prefixes (or exact refs) configured remotes own, or None when unreadable."""
    names = run_git(repo, "remote", timeout=Timeout.GIT_CONTEXT)
    if names.returncode != 0:
        return None
    owned = [f"{_REMOTES_PREFIX}{name}/" for name in names.stdout.split()]
    fetches = run_git(
        repo, "config", "--get-regexp", r"^remote\..*\.fetch$", timeout=Timeout.GIT_CONTEXT
    )
    # `git config --get-regexp` answers 1 when no key matches: no refspec, nothing more owned.
    if fetches.returncode not in (0, 1):
        return None
    for line in fetches.stdout.splitlines():
        spec = line.split(maxsplit=1)[1] if " " in line else ""
        destination = spec.lstrip("+").partition(":")[2]
        if destination:
            owned.append(destination.partition("*")[0])
    return tuple(owned)


def _exists(repo: Path, ref: str) -> bool:
    shown = run_git(repo, "show-ref", "--verify", "--quiet", ref, timeout=Timeout.GIT_CONTEXT)
    return shown.returncode == 0
