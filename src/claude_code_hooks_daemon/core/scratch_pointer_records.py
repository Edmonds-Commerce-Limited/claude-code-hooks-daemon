"""Per-entry records of a pointer-only walk, for ``scratch retire`` (Plan 00671 Task 2.6, #1051).

A scoped retire judges only the entries it names, but every other entry is still walked for
the git pointers that could lead into them. That walk is what grew with the scratch root. A
record of an entry's pointer walk spares the next retire re-walking it.

The invariant, from the plan's DESIGN.md section 9: a record may spare work ONLY for an entry
the retire KEEPS, and only when it proves the WHOLE entry tree unchanged. A directory's mtime
does not change when a file in a subdirectory does, so a record keyed on the root alone would
miss a pointer made deeper down. A record therefore holds the identity (inode, mtime, ctime) of
EVERY directory of the entry and of every file the pointer walk reads (git markers, their
``commondir``, ``alternates``); a lookup ``lstat``s each one, never lists a directory, and any
mismatch or missing path means "walk live". Adding, removing or renaming anything moves its
parent directory's mtime; rewriting a marker moves the marker's own. A record is also valid for
a short time only (:data:`RECORD_MAX_AGE_SECONDS`). The caller reads a record only for an entry
it does not judge, and never for the entry that holds the named ones.

Concurrent retires race on the records file and the last writer wins: that costs only time (a
lost record is walked live), never safety.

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
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_walk import ALTERNATES_PATH, Node, NodeKind
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

LstatFn = Callable[[Path], os.stat_result]

#: The file's name under the daemon's untracked directory.
RECORDS_FILE_NAME = "scratch-retire-pointer-records.json"

#: How long a record may spare a walk.
RECORD_MAX_AGE_SECONDS = 300.0

#: An entry with any checked mtime or ctime this close to the walk's wall-clock time is not
#: recorded: a second change inside the timestamp resolution could leave the times unchanged.
RACY_WINDOW_SECONDS = 2.0


@dataclass(frozen=True)
class PointerRecord:
    """What one clean, complete pointer walk of one entry found, and the entry it was read from."""

    #: ``(path relative to the scratch root, ino, mtime_ns, ctime_ns)`` of every directory of the
    #: entry and every file the pointer walk reads; all must still match for the record to hold.
    checks: tuple[tuple[str, int, int, int], ...]
    root_ctime_ns: int
    recorded_at: float
    kind: str
    git_markers: tuple[str, ...]
    directories: int
    files: int
    bytes: int
    #: ``(target entry, pointing path)`` pairs, as the walk reported them.
    into: tuple[tuple[str, str], ...]
    holds_git_data: bool

    def matches(self, root: Path, now: float, lstat: LstatFn = os.lstat) -> bool:
        """True when the record is young and every checked path under ``root`` is unchanged."""
        age = now - self.recorded_at
        if not 0.0 <= age < RECORD_MAX_AGE_SECONDS:
            return False
        for relative, ino, mtime_ns, ctime_ns in self.checks:
            try:
                info = lstat(root / relative)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=f"{relative}: a recorded path cannot be read, walked live",
                    level=logging.DEBUG,
                )
                return False
            if (info.st_ino, info.st_mtime_ns, info.st_ctime_ns) != (ino, mtime_ns, ctime_ns):
                return False
        return True


def record_checks(
    nodes: Iterable[Node], git_markers: Iterable[str]
) -> tuple[tuple[str, int, int, int], ...]:
    """The identities a record must re-prove: every directory, and every file a pointer is read from.

    ``nodes`` and ``git_markers`` are one finished walk's; the identities are the ones the walk's
    own ``lstat`` read, so any later change shows as a mismatch.
    """
    markers = set(git_markers)
    pointer_files = markers | {f"{marker}/commondir" for marker in markers}
    return tuple(
        (node.path, node.ino, node.mtime_ns, node.ctime_ns)
        for node in nodes
        if node.kind is NodeKind.DIRECTORY
        or node.path in pointer_files
        or node.path == ALTERNATES_PATH
        or node.path.endswith(f"/{ALTERNATES_PATH}")
    )


def is_racy(checks: Iterable[tuple[str, int, int, int]], walk_time: float) -> bool:
    """True when any checked path changed within :data:`RACY_WINDOW_SECONDS` of ``walk_time``.

    A change made that close to the walk can be followed by another that leaves the same
    mtime and ctime, so such an entry proves nothing and is left unrecorded.
    """
    window_ns = int(RACY_WINDOW_SECONDS * 1_000_000_000)
    walk_ns = int(walk_time * 1_000_000_000)
    return any(
        walk_ns - max(mtime_ns, ctime_ns) < window_ns for _path, _ino, mtime_ns, ctime_ns in checks
    )


@dataclass(frozen=True)
class Damaged:
    """The outcome of reading data that cannot be trusted: nothing is proven, walk live."""

    reason: str


def _decode(raw: object) -> PointerRecord | Damaged:
    if not isinstance(raw, dict):
        return Damaged("a pointer record is not an object")
    try:
        return PointerRecord(
            checks=tuple(
                (str(each[0]), int(each[1]), int(each[2]), int(each[3])) for each in raw["checks"]
            ),
            root_ctime_ns=int(raw["root_ctime_ns"]),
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
            logger,
            exc,
            reason="a pointer record is damaged: it proves nothing, the entry is walked live",
            level=logging.WARNING,
        )
        return Damaged(f"a pointer record is damaged: {type(exc).__name__}")


def _read_file(path: Path) -> object | Damaged:
    """The decoded JSON of ``path``; ``{}`` when there is no file, :class:`Damaged` when unreadable."""
    try:
        decoded: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{path} unreadable: every entry is walked live",
            level=logging.WARNING,
        )
        return Damaged(f"{path} unreadable: {type(exc).__name__}")
    return decoded


class PointerRecords:
    """One run's view of the records file: read once, changed in memory, written by :meth:`save`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: dict[str, dict[str, PointerRecord]] = {}
        self._damaged: list[str] = []
        self._loaded = False

    @property
    def damaged(self) -> tuple[str, ...]:
        """What was read as damaged (the file, or ``root: name`` of a record): never a proof."""
        self._load()
        return tuple(self._damaged)

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        loaded = _read_file(self.path)
        if isinstance(loaded, Damaged):
            self._damaged.append(str(self.path))
            return
        if not isinstance(loaded, dict):
            return
        for root, entries in loaded.items():
            if not isinstance(entries, dict):
                continue
            kept: dict[str, PointerRecord] = {}
            for name, raw in entries.items():
                decoded = _decode(raw)
                if isinstance(decoded, Damaged):
                    self._damaged.append(f"{root}: {name}")
                else:
                    kept[str(name)] = decoded
            self._records[str(root)] = kept

    def lookup(
        self, root: str, name: str, now: float, lstat: LstatFn = os.lstat
    ) -> PointerRecord | None:
        """The young record of ``name`` whose every checked path is unchanged, else None."""
        self._load()
        record = self._records.get(root, {}).get(name)
        if record is None or not record.matches(Path(root), now, lstat):
            return None
        return record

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
    "RACY_WINDOW_SECONDS",
    "RECORDS_FILE_NAME",
    "RECORD_MAX_AGE_SECONDS",
    "PointerRecord",
    "PointerRecords",
    "is_racy",
    "record_checks",
]
