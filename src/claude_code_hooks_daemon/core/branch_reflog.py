"""What a branch's reflog says about work: the one reading the stop guard and the inventory share.

A branch made for a sub-agent (``git worktree add -b name path origin/main``) sits
at the default tip until its first commit, and ancestry reads that as merged. The
reflog tells the two apart: a branch whose every entry is a creation, a
fast-forward onto commits that already exist, a reset or a rename has done no work
of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

#: Reflog subjects that move a branch without adding work of its own: its
#: creation, a fast-forward onto commits that already exist, a reset, a rename.
#: Anything else (a commit, a real merge, a cherry-pick, an unlabelled
#: update-ref) counts as work, so an unknown entry still reports the branch.
NO_WORK_REFLOG = re.compile(
    r"^(branch: Created from |branch: Reset to |Branch: renamed |reset: moving to "
    r"|(merge|pull)\b[^:]*: Fast-forward)"
)

_SELECTOR_TIME = re.compile(r"@\{(\d+)\}$")


class GitOutcome(Protocol):
    """The part of a finished git process this module reads."""

    returncode: int
    stdout: str


class GitReader(Protocol):
    """Runs git in a directory; None when the caller's budget is spent."""

    def __call__(self, cwd: Path, *args: str) -> GitOutcome | None:
        """Run ``git <args>`` in ``cwd``."""
        ...


@dataclass(frozen=True)
class ReflogEntry:
    """One reflog line: when it was written (unix seconds) and its subject."""

    at: int | None
    subject: str


def reflog_args(name: str) -> tuple[str, ...]:
    """The git arguments that list a local branch's reflog, newest entry first."""
    return ("reflog", "show", "--date=unix", "--format=%gd%x09%gs", f"refs/heads/{name}", "--")


def parse_reflog(result: GitOutcome | None) -> tuple[ReflogEntry, ...] | None:
    """The entries of a ``reflog_args`` run; None when the reflog could not be read.

    An empty reflog is an empty tuple: the branch has no history to vouch for it.
    """
    if result is None or result.returncode != 0:
        return None
    entries: list[ReflogEntry] = []
    # Keep empty subjects: an unlabelled ref update is work, not noise.
    for line in result.stdout.rstrip("\n").split("\n") if result.stdout else []:
        selector, _, subject = line.partition("\t")
        found = _SELECTOR_TIME.search(selector)
        entries.append(ReflogEntry(int(found.group(1)) if found else None, subject))
    return tuple(entries)


def never_worked(entries: tuple[ReflogEntry, ...]) -> bool:
    """True when no entry added work: nothing of the branch's own was ever committed or merged."""
    return bool(entries) and all(NO_WORK_REFLOG.match(e.subject) for e in entries)


def created_at(entries: tuple[ReflogEntry, ...]) -> int | None:
    """When the oldest entry was written, or None when there is none or it has no time."""
    return entries[-1].at if entries else None


def is_unstarted(
    repo: Path, name: str, *, now: float, grace_seconds: float, read: GitReader
) -> bool:
    """True when the branch did no work AND was created inside the grace window.

    Fails closed toward keeping the branch: an unreadable, empty or untimed reflog
    answers True, because deleting a branch whose history cannot be read is the
    one mistake that loses work.
    """
    entries = parse_reflog(read(repo, *reflog_args(name)))
    if entries is None:
        return True
    created = created_at(entries)
    if created is None:
        return True
    return never_worked(entries) and now - created < grace_seconds
