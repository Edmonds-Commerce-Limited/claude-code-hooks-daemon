"""Empty the scratch archive store in one step (Plan 00657).

Scratch is deleted outright now, so the tars an earlier sweep archived are
valueless. ``purge_archives`` counts them (a dry run) or removes every archive
and the index and events files under the store lock, then appends one event line
with the count and bytes. The lock file is left in place.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_archive import (
    EVENTS_NAME,
    INDEX_NAME,
    LOCK_NAME,
    ArchiveStore,
)
from claude_code_hooks_daemon.core.scratch_archive_remove import delete_unarchived
from claude_code_hooks_daemon.core.scratch_deletion import append_event


@dataclass(frozen=True)
class PurgeReport:
    """What the purge found (dry run) or removed (``applied``)."""

    archives: int
    bytes: int
    applied: bool


def purge_archives(store_path: Path, *, apply: bool, events_path: Path, now: float) -> PurgeReport:
    """Count the store's archives, and with ``apply`` delete them, the index and the events.

    Raises:
        StoreBusy: another sweep holds the store lock.
    """
    if not store_path.is_dir() or store_path.is_symlink():
        return PurgeReport(0, 0, apply)
    with ArchiveStore.open(store_path, create=False) as store, store.lock():
        files = [
            (entry.name, entry.stat(follow_symlinks=False))
            for entry in os.scandir(store.dir_fd)
            if entry.name != LOCK_NAME
        ]
        regular = [(name, info) for name, info in files if stat.S_ISREG(info.st_mode)]
        archives = [name for name, _ in regular if name not in (INDEX_NAME, EVENTS_NAME)]
        total = sum(info.st_size for _, info in regular)
        if apply:
            for name in (*archives, INDEX_NAME, EVENTS_NAME):
                if any(each == name for each, _ in regular):
                    delete_unarchived(store.dir_fd, name)
    if apply:
        append_event(
            events_path,
            {
                "event": "scratch-archive-purge",
                "archives": len(archives),
                "bytes": total,
                "at": now,
            },
        )
    return PurgeReport(len(archives), total, apply)
