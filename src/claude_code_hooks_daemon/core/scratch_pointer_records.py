"""Per-entry records of a pointer-only walk, for ``scratch retire`` (Plan 00671 Task 2.6, #1051).

A scoped retire judges only the entries it names, but every other entry is still walked for
the git pointers that could lead into them. That walk is what grew with the scratch root. A
record of an entry's pointer walk spares the next retire re-walking it.

The invariant, from the plan's DESIGN.md section 9: a record may spare work ONLY for an entry
the retire KEEPS. An entry about to be removed is always walked live, because a directory's
mtime does not change when a file in a subdirectory does, so a record keyed on the entry's own
inode can be stale while an agent writes inside it. This module never decides that: the caller
reads a record only for an entry it does not judge, and never for the entry that holds the
named ones. A record is valid for a short time only (:data:`RECORD_MAX_AGE_SECONDS`), so a
pointer created after it goes unseen for that long at most, and only by a retire of another
entry.

The sweep's walk cursor (:mod:`~claude_code_hooks_daemon.core.scratch_walk_cursor`) orders a
walk that was cut short; a scoped retire never reads or moves it. These records are the
separate fact a scoped run needs, kept in the same ``untracked`` directory and written the same
way (temporary file, then replace). A missing or damaged file means "no records", with a log
line, never a refusal.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

#: The file's name under the daemon's untracked directory.
RECORDS_FILE_NAME = "scratch-retire-pointer-records.json"

#: How long a record may spare a walk.
RECORD_MAX_AGE_SECONDS = 300.0


@dataclass(frozen=True)
class PointerRecord:
    """What one clean, complete pointer walk of one entry found, and the entry it was read from."""

    ino: int
    mtime_ns: int
    ctime_ns: int
    recorded_at: float
    kind: str
    git_markers: tuple[str, ...]
    directories: int
    files: int
    bytes: int
    #: ``(target entry, pointing path)`` pairs, as the walk reported them.
    into: tuple[tuple[str, str], ...]
    holds_git_data: bool

    def matches(self, info: os.stat_result, now: float) -> bool:
        """True when ``info`` is the entry the record was read from and the record is young."""
        age = now - self.recorded_at
        return (
            0.0 <= age < RECORD_MAX_AGE_SECONDS
            and info.st_ino == self.ino
            and info.st_mtime_ns == self.mtime_ns
            and info.st_ctime_ns == self.ctime_ns
        )


def _decode(raw: object) -> PointerRecord | None:
    if not isinstance(raw, dict):
        return None
    try:
        return PointerRecord(
            ino=int(raw["ino"]),
            mtime_ns=int(raw["mtime_ns"]),
            ctime_ns=int(raw["ctime_ns"]),
            recorded_at=float(raw["recorded_at"]),
            kind=str(raw["kind"]),
            git_markers=tuple(str(each) for each in raw["git_markers"]),
            directories=int(raw["directories"]),
            files=int(raw["files"]),
            bytes=int(raw["bytes"]),
            into=tuple((str(pair[0]), str(pair[1])) for pair in raw["into"]),
            holds_git_data=bool(raw["holds_git_data"]),
        )
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        log_and_continue(
            logger, exc, reason="a pointer record is damaged: ignored", level=logging.DEBUG
        )
        return None


class PointerRecords:
    """One run's view of the records file: read once, changed in memory, written by :meth:`save`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: dict[str, dict[str, PointerRecord]] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{self.path} unreadable: every entry is walked live",
                level=logging.INFO,
            )
            return
        if not isinstance(loaded, dict):
            return
        for root, entries in loaded.items():
            if not isinstance(entries, dict):
                continue
            decoded = {str(name): _decode(raw) for name, raw in entries.items()}
            self._records[str(root)] = {
                name: record for name, record in decoded.items() if record is not None
            }

    def lookup(
        self, root: str, name: str, info: os.stat_result, now: float
    ) -> PointerRecord | None:
        """The young record of ``name`` that ``info`` (its ``lstat``) still matches, else None."""
        self._load()
        record = self._records.get(root, {}).get(name)
        return record if record is not None and record.matches(info, now) else None

    def store(self, root: str, name: str, record: PointerRecord) -> None:
        """Remember ``record`` as ``name``'s pointer walk."""
        self._load()
        self._records.setdefault(root, {})[name] = record

    def save(self, now: float) -> None:
        """Write the records still young at ``now``; a failed write costs only the next run."""
        self._load()
        state = {
            root: {
                name: dataclasses.asdict(record)
                for name, record in entries.items()
                if 0.0 <= now - record.recorded_at < RECORD_MAX_AGE_SECONDS
            }
            for root, entries in self._records.items()
        }
        state = {root: entries for root, entries in state.items() if entries}
        temporary = unique_temp_path(self.path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{self.path} not written: the next retire walks every entry live",
                level=logging.WARNING,
            )


__all__ = [
    "RECORDS_FILE_NAME",
    "RECORD_MAX_AGE_SECONDS",
    "PointerRecord",
    "PointerRecords",
]
