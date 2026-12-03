"""What a branch's reflog says about work: the one reading the stop guard and the inventory share.

A branch made for a sub-agent (``git worktree add -b name path origin/main``) sits
at the default tip until its first commit, and ancestry reads that as merged. The
reflog tells the two apart. Two predicates read it, with opposite safe defaults:

- the stop guard's :func:`never_worked`: an unknown entry counts as work, so an
  unknown entry still REPORTS the branch;
- the inventory's :func:`made_commits`: only an entry that made a commit counts as
  work, so an unknown entry (a ``rebase (finish)`` of an empty branch, say) never
  makes a new branch look merged and deletable.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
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

#: Reflog subjects of an entry that made a commit of the branch's own: a commit
#: (initial, amend, merge), a cherry-pick, a revert, or a merge that is not a
#: fast-forward. Nothing else is work for the inventory.
COMMIT_REFLOG = re.compile(
    r"^(commit\b|cherry-pick\b|revert\b|(merge|pull)\b[^:]*: (?!Fast-forward))"
)

_SELECTOR_TIME = re.compile(r"@\{(\d+)\}$")
#: One line of ``logs/refs/heads/<name>``: ``<old> <new> <ident> <unix time> <zone>\t<subject>``.
_FILE_LINE = re.compile(r"^[0-9a-f]+ [0-9a-f]+ .* (\d+) [+-]\d{4}\t(.*)$")


class GitOutcome(Protocol):
    """The part of a finished git process this module reads."""

    returncode: int
    stdout: str


class Unstarted(StrEnum):
    """Whether a branch at a merged tip is work about to start."""

    YES = "yes"
    NO = "no"
    #: The reflog or the branch's age could not be read: keep it open for this pass.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ReflogEntry:
    """One reflog line: when it was written (unix seconds) and its subject."""

    at: int
    subject: str


def reflog_args(name: str) -> tuple[str, ...]:
    """The git arguments that list a local branch's reflog, newest entry first."""
    return ("reflog", "show", "--date=unix", "--format=%gd%x09%gs", f"refs/heads/{name}", "--")


def parse_reflog(result: GitOutcome | None) -> tuple[ReflogEntry, ...] | None:
    """The entries of a ``reflog_args`` run; None when the reflog could not be read.

    An empty reflog is an empty tuple: the branch has no history to vouch for it.
    A line without a time is unreadable, not skipped.
    """
    if result is None or result.returncode != 0:
        return None
    entries: list[ReflogEntry] = []
    # Keep empty subjects: an unlabelled ref update is work, not noise.
    for line in result.stdout.rstrip("\n").split("\n") if result.stdout else []:
        selector, _, subject = line.partition("\t")
        found = _SELECTOR_TIME.search(selector)
        if found is None:
            return None
        entries.append(ReflogEntry(int(found.group(1)), subject))
    return tuple(entries)


def uses_reftable(common_dir: Path) -> bool:
    """Whether the repository keeps refs (and reflogs) in the reftable backend."""
    return (common_dir / "reftable").exists()


class ReflogUnreadableError(Exception):
    """A branch's reflog file could not be read or is not made of reflog lines."""


def read_reflog_file(common_dir: Path, name: str) -> tuple[ReflogEntry, ...]:
    """The entries of ``<common_dir>/logs/refs/heads/<name>``, newest first, with no process.

    A missing file is an empty reflog (reflogs off, or expired).

    Raises:
        ReflogUnreadableError: The file cannot be read, or a line is not a reflog line.

    Only for the files backend: the caller asks git for a reftable repository.
    """
    path = common_dir / "logs" / "refs" / "heads" / name
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeDecodeError) as exc:
        raise ReflogUnreadableError(f"{path}: {exc}") from exc
    entries: list[ReflogEntry] = []
    for line in text.splitlines():
        found = _FILE_LINE.match(line)
        if found is None:
            raise ReflogUnreadableError(f"{path}: not a reflog line: {line!r}")
        entries.append(ReflogEntry(int(found.group(1)), found.group(2)))
    entries.reverse()
    return tuple(entries)


def worktree_created_at(worktree: Path) -> int | None:
    """When a linked worktree was made: its admin entry's ``gitdir`` file time, else None.

    The checkout's ``.git`` file names ``<common>/worktrees/<id>``; git writes that
    entry's ``gitdir`` file when ``worktree add`` runs. A main checkout (``.git`` is a
    directory) has no such entry, and an unreadable link is the same answer: the
    caller then ages the branch by its tip commit.
    """
    with suppress(OSError, UnicodeDecodeError):
        link = (worktree / ".git").read_text(encoding="utf-8").strip()
        if link.startswith("gitdir:"):
            admin = worktree / link.removeprefix("gitdir:").strip()
            stamp = admin / "gitdir"
            return int((stamp if stamp.exists() else admin).stat().st_mtime)
    return None


def never_worked(entries: tuple[ReflogEntry, ...]) -> bool:
    """True when no entry added work: nothing of the branch's own was ever committed or merged."""
    return bool(entries) and all(NO_WORK_REFLOG.match(e.subject) for e in entries)


def made_commits(entries: tuple[ReflogEntry, ...]) -> bool:
    """True when some entry made a commit of the branch's own (see :data:`COMMIT_REFLOG`)."""
    return any(COMMIT_REFLOG.match(e.subject) for e in entries)


def created_at(entries: tuple[ReflogEntry, ...]) -> int | None:
    """When the oldest entry was written, or None when there is none."""
    return entries[-1].at if entries else None


def judge_unstarted(
    entries: tuple[ReflogEntry, ...] | None,
    *,
    now: float,
    grace_seconds: float,
    fallback_created: Callable[[], int | None],
) -> Unstarted:
    """Whether the branch made no commit of its own AND was created inside the grace window.

    A branch with reflog entries is aged by its oldest entry. Git expires old
    entries and a repository can have reflogs off, so an empty reflog is aged by
    ``fallback_created`` (the worktree's creation, else the tip's committer date).
    An unreadable reflog and an unknown age keep the branch open for this pass; the
    next pass reads again.
    """
    if entries is None:
        return Unstarted.UNKNOWN
    created = created_at(entries)
    if created is not None:
        young = now - created < grace_seconds
        return Unstarted.YES if young and not made_commits(entries) else Unstarted.NO
    fallback = fallback_created()
    if fallback is None:
        return Unstarted.UNKNOWN
    return Unstarted.YES if now - fallback < grace_seconds else Unstarted.NO
