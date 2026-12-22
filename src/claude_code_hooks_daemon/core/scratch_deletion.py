"""Permanent deletion of due scratch entries (Plan 00657, issue 632).

Scratch can be lost: an entry the normal rules find due (its TTL passed, or a verdict
of DISPOSABLE) is deleted outright. Only DISPOSABLE entries are passed in (GitHub
#857); an UNCERTAIN entry is never deleted. There is no tar, no claim and no
archive-store lock, whatever its size, so a huge entry costs one walk to count it
and one pass to remove it. A ``.scratch-keep`` marker, an entry in use and a
REFERENCED entry are never passed here (the caller's judgement and
:func:`run_scratch_deletion`'s own fresh re-checks). One progress line is
emitted per entry and one event line is appended as each completes.

The removal is ``delete_unarchived`` in
:mod:`~claude_code_hooks_daemon.core.scratch_archive_remove`, the one module that
removes scratch content.
"""

from __future__ import annotations

import json
import logging
import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused, delete_unarchived
from claude_code_hooks_daemon.core.scratch_fs_ops import ClaimRefused
from claude_code_hooks_daemon.core.scratch_session import (
    is_session_dir_name,
    is_session_dir_of,
    remove_empty_session_dir,
)
from claude_code_hooks_daemon.core.scratch_verdict import keep_marker_present
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

EVENT_REASON_DUE: Final[str] = "due"
#: Where every permanent deletion appends its event line, beside the archive store.
EVENTS_FILE_NAME: Final[str] = "scratch-disposal-events.jsonl"
BYTES_PER_MB: Final[int] = 1024 * 1024


class WorktreeReleaser(Protocol):
    """The git-side steps around deleting an entry that holds a releasable worktree (N880).

    :class:`~claude_code_hooks_daemon.core.scratch_worktree_release.WorktreeRelease`.
    """

    def mark(self, worktree: Path) -> None:
        """Record that ``worktree`` is this side's own, while its tree still exists."""
        ...

    def prune(self) -> str:
        """Prune the stale records; returns a note for the output."""
        ...


@dataclass(frozen=True)
class Tally:
    """Bytes and files found under a path."""

    bytes: int
    files: int


@dataclass(frozen=True)
class DeletionSummary:
    """What a deletion pass removed."""

    deleted: int
    freed_bytes: int
    names: tuple[str, ...]
    #: ``(name, reason)`` for each due entry left alone at the last moment.
    skipped: tuple[tuple[str, str], ...] = ()
    #: ``"<name>: <why>"`` for each entry whose removal was refused.
    errors: tuple[str, ...] = ()


def tally(path: Path) -> Tally:
    """Size and file count under ``path``; links count as files and are never followed.

    An unreadable directory counts as empty: this is a report, not a proof.
    """
    total = files = 0
    pending = [str(path)]
    while pending:
        current = pending.pop()
        try:
            info = os.lstat(current)
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(current) as listing:
                    pending.extend(each.path for each in listing)
            else:
                total += info.st_size
                files += 1
        except OSError as exc:
            log_and_continue(_LOG, exc, reason=f"{current}: not counted")
    return Tally(total, files)


def append_event(path: Path, event: dict[str, object]) -> None:
    """Append one JSON line to ``path``, creating its directory; synced before returning."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def run_scratch_deletion(
    root: Path,
    names: Sequence[str],
    *,
    in_use: Callable[[str], bool],
    now: float,
    events_path: Path,
    emit: Callable[[str], None],
    reason: str = EVENT_REASON_DUE,
    worktrees: Mapping[str, Sequence[str]] | None = None,
    release: WorktreeReleaser | None = None,
) -> DeletionSummary:
    """Delete each entry of ``names`` under ``root``, permanently.

    ``names`` are the top-level entries the caller's classification found due and
    deletable. Each is skipped when it is a link, holds a keep marker now, or
    ``in_use`` (read just before the deletion) says so. No store lock is taken.

    ``worktrees`` names, per entry, the releasable detached worktrees it holds (paths
    from ``root``). With ``release``, each is marked before its entry is deleted (an
    entry whose mark fails is kept: its record could never be pruned once the tree is
    gone), and the stale records are pruned once after the pass deleted any of them.
    """
    holders = worktrees or {}
    deleted: list[str] = []
    released = False
    skipped: list[tuple[str, str]] = []
    errors: list[str] = []
    freed = 0
    for name in names:
        path = root / name
        try:
            info = os.lstat(path)
        except OSError as exc:
            log_and_continue(_LOG, exc, reason=f"{name}: gone before deletion", level=logging.DEBUG)
            continue
        held = held_reason(path, info.st_mode, name, in_use, root)
        if held:
            skipped.append((name, held))
            continue
        held_worktrees = holders.get(name, ()) if release is not None else ()
        try:
            if release is not None:
                for worktree in held_worktrees:
                    release.mark(root / worktree)
        except (OSError, RuntimeError) as exc:
            errors.append(f"{name}: worktree not marked as this side's: {exc}")
            emit(
                f"scratch-sweep-apply: {name} NOT deleted: worktree not marked as this side's: {exc}"
            )
            log_and_continue(
                _LOG, exc, reason=f"{name}: worktree not marked, kept", level=logging.WARNING
            )
            continue
        found = tally(path)
        fd = open_dir(root)
        try:
            delete_unarchived(fd, name)
        except (RemoveRefused, ClaimRefused, OSError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
            emit(f"scratch-sweep-apply: {name} NOT deleted: {exc}")
            log_and_continue(
                _LOG, exc, reason=f"{name}: not deleted, kept as it was", level=logging.WARNING
            )
            continue
        finally:
            os.close(fd)
        deleted.append(name)
        released = released or bool(held_worktrees)
        freed += found.bytes
        append_event(
            events_path,
            {
                "event": "scratch-delete",
                "path": str(path),
                "size_bytes": found.bytes,
                "files": found.files,
                "reason": reason,
                "at": now,
            },
        )
        emit(
            f"scratch-sweep-apply: deleted {name} ({found.files} files, "
            f"{found.bytes / BYTES_PER_MB:.1f} MB, permanent, {reason})"
        )
    if released and release is not None:
        emit(f"scratch-sweep-apply: {release.prune()}")
    return DeletionSummary(len(deleted), freed, tuple(deleted), tuple(skipped), tuple(errors))


def held_reason(path: Path, mode: int, name: str, in_use: Callable[[str], bool], root: Path) -> str:
    """Why ``path`` must not be deleted now; "" when nothing holds it.

    A keep marker counts only from ``path`` itself up to ``root``, the root being swept.
    """
    if stat.S_ISLNK(mode):
        return "link"
    if keep_marker_present(path, root):
        return "keep marker"
    if in_use(name):
        return "in use"
    return ""


def remove_empty_sessions(
    root: Path, ttl_hours: float, now: float, own_session: str = ""
) -> list[str]:
    """Remove each session directory under ``root`` that is empty and older than the TTL.

    Empty means the manifest is its only file; old means the session and every child
    it recorded were born before ``now`` less the TTL (the refusal rules live in
    :func:`remove_empty_session_dir`). Nothing names a path inside an empty session,
    since scratch is never archived, so nothing holds one back, except the directory of
    ``own_session``, the calling session, which is never removed. Returns the names removed.
    """
    try:
        root_fd = open_dir(root)
    except (OSError, ClaimRefused) as exc:
        log_and_continue(_LOG, exc, reason=f"scratch root {root} unreadable; no session removed")
        return []
    removed: list[str] = []
    try:
        born_before = now - ttl_hours * 3600
        for name in sorted(child.name for child in root.iterdir()):
            if not is_session_dir_name(name):
                continue
            if own_session and is_session_dir_of(name, own_session):
                continue
            try:
                reason = remove_empty_session_dir(
                    root_fd, name, born_before=born_before, held=lambda: False
                )
            except OSError as exc:
                log_and_continue(_LOG, exc, reason=f"session directory {name} kept: removal failed")
                continue
            if not reason:
                removed.append(name)
    finally:
        os.close(root_fd)
    return removed
