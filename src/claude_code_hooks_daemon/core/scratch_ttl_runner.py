"""The prompt-time TTL scratch step: the announced migration, then the sweep (Plan 00665 DESIGN-scratch-ttl.md).

The migration runs on an announced date (8.07): the first sight of a checkout records a date one
notice period ahead, and the SessionStart and prompt lines name it. Until then the sweep walks the
four folders only, so an unstamped root entry is never aged by ctime before the migration has given
it its stamp and its 24 hours. From that date, every run stamps whatever it finds outside the four
folders into ``ttl-24h`` on sight; the sweep still never judges the root, so ctime decides no removal
there and an entry can only live longer than its 24 hours, never shorter.

Each entry the sweep acted on is one line in the disposal events file (section 3).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.scratch_deletion import append_event
from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    migrate_scratch,
    migration_notice,
    sweep_scratch,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: How far ahead of the migration its date is announced: at least one session (8.07).
MIGRATION_NOTICE_SECONDS: Final[float] = TTL_FOLDERS["ttl-24h"]
#: The ``event`` field of each disposal events line this step writes.
EVENT_NAME: Final[str] = "ttl-sweep"
#: The schedule record's file name, beside the scratch root (never inside it: it is not an entry).
RECORD_NAME: Final[str] = "scratch-migration.json"
#: The sessions-seen record's file name, beside the scratch root.
SIGHTINGS_NAME: Final[str] = "scratch-sessions.json"
#: A session seen by a run within this window is live: its old-shape directory is never renamed.
LIVE_SESSION_SECONDS: Final[float] = TTL_FOLDERS["ttl-24h"]


@dataclass(frozen=True)
class CwdCollection:
    """Every process working directory that could be read, and how many could not."""

    cwds: tuple[Path, ...] = ()
    unreadable: int = 0


@dataclass(frozen=True)
class MigrationSchedule:
    """When the migration was announced, when it is due, and when it ran (None until then)."""

    announced_at: float
    due_at: float
    done_at: float | None = None


@dataclass(frozen=True)
class TtlRunResult:
    """What one run did, and the line the prompt shows (None once there is nothing to say)."""

    removed: int = 0
    migrated: int = 0
    skipped: tuple[tuple[Path, str], ...] = ()
    failed: tuple[Path, ...] = ()
    incomplete: bool = False
    notice: str | None = None


def _os_readlink(link: Path) -> str:
    return str(link.readlink())


def collect_process_cwds(
    *, proc_root: Path = Path("/proc"), readlink: Callable[[Path], str] | None = None
) -> CwdCollection:
    """The cwd of every process ``proc_root`` lists; one that cannot be read holds nothing.

    A cwd the kernel refuses to show (another user's process, a setuid helper: #617, #1102) is
    counted and logged in one line, never treated as inside an entry, so one such process cannot
    hold every entry from migrating. A process that exited between the listing and the read is
    simply not there.
    """
    read = readlink if readlink is not None else _os_readlink
    try:
        pids = sorted(p for p in proc_root.iterdir() if p.name.isascii() and p.name.isdigit())
    except OSError as exc:
        log_and_continue(logger, exc, reason="no process cwds: the process table cannot be listed")
        return CwdCollection()
    cwds: list[Path] = []
    unreadable = 0
    for pid in pids:
        try:
            cwds.append(Path(read(pid / "cwd")))
        except FileNotFoundError:
            logger.debug("process %s exited before its cwd was read", pid.name)
        except OSError:
            unreadable += 1
    if unreadable:
        logger.info(
            "scratch migration: %d process working directories could not be read; "
            "they hold nothing",
            unreadable,
        )
    return CwdCollection(cwds=tuple(cwds), unreadable=unreadable)


def _read_schedule(record: Path) -> MigrationSchedule | None:
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log_and_continue(logger, exc, reason="the migration record is announced again")
        return None
    try:
        done = data.get("done_at")
        return MigrationSchedule(
            announced_at=float(data["announced_at"]),
            due_at=float(data["due_at"]),
            done_at=None if done is None else float(done),
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        log_and_continue(logger, exc, reason="the migration record is announced again")
        return None


def _write_schedule(record: Path, schedule: MigrationSchedule) -> None:
    """Replace the record whole; a failure is logged, and only delays the migration."""
    payload = {
        "announced_at": schedule.announced_at,
        "due_at": schedule.due_at,
        "done_at": schedule.done_at,
    }
    partial = record.with_name(f".{record.name}.{os.getpid()}.tmp")
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        partial.replace(record)
    except OSError as exc:
        log_and_continue(logger, exc, reason="the migration record was not written")


def read_or_announce(record: Path, now: float) -> MigrationSchedule:
    """The recorded schedule; on first sight (or an unreadable record) announce one ahead of now."""
    found = _read_schedule(record)
    if found is not None:
        return found
    schedule = MigrationSchedule(announced_at=now, due_at=now + MIGRATION_NOTICE_SECONDS)
    _write_schedule(record, schedule)
    return schedule


def _read_sightings(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log_and_continue(logger, exc, reason="the sessions-seen record is started again")
        return {}
    if not isinstance(data, dict):
        logger.info("the sessions-seen record is not an object; it is started again")
        return {}
    seen: dict[str, float] = {}
    for session, at in data.items():
        if isinstance(session, str) and isinstance(at, int | float):
            seen[session] = float(at)
    return seen


def record_sighting(path: Path, session_id: str, *, now: float) -> tuple[str, ...]:
    """Record ``session_id`` as seen at ``now``; return every session seen within the live window.

    A stamp is a rename, and a rename breaks every path a live session holds (review of call (i)),
    so the migration spares the old-shape directory of every session returned here, not only the
    prompting one's. Sessions quiet for longer than the window are forgotten. The read, update and
    replace hold an exclusive lock, so two sessions recording at once cannot drop each other. A
    failure is logged and the session still counts, so it only spares more, never fewer.
    """
    fresh = {session_id: now}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_name(f".{path.name}.lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            seen = _read_sightings(path)
            seen[session_id] = now
            fresh = {s: at for s, at in seen.items() if now - at <= LIVE_SESSION_SECONDS}
            partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            partial.write_text(json.dumps(fresh, sort_keys=True) + "\n", encoding="utf-8")
            partial.replace(path)
    except OSError as exc:
        log_and_continue(logger, exc, reason="the sessions-seen record was not updated")
    return tuple(sorted(fresh))


def _utc(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule_line(schedule: MigrationSchedule, now: float) -> str | None:
    """The announcement before the date; the migration notice until its entries go; then None."""
    if schedule.done_at is None:
        return (
            f"Scratch migration is set for {_utc(schedule.due_at)}: every entry outside the four "
            "time-limit folders then moves into ttl-24h, stamped with that time, and is removed "
            "24 hours later. Make each new entry with "
            "`hooks-daemon scratch new <name> --ttl <1m|5m|60m|24h>`."
        )
    if now < schedule.done_at + TTL_FOLDERS["ttl-24h"]:
        return migration_notice(schedule.done_at)
    return None


def run_ttl_scratch(
    main_scratch: Path,
    worktree_scratches: tuple[Path, ...],
    *,
    now: float,
    session_id: str | None,
    record: Path,
    events: Path,
    sightings: Path | None = None,
    process_cwds: Callable[[], CwdCollection] = collect_process_cwds,
    ctime_of: Callable[[Path], float] | None = None,
    budget_seconds: float | None = None,
) -> TtlRunResult:
    """Migrate once the date is due, then sweep the four folders and log each entry acted on.

    ``session_id`` is the prompting session. With ``sightings`` it is recorded as seen, and the
    old-shape directory of every session seen within :data:`LIVE_SESSION_SECONDS` waits; without
    it, only the prompting session's does.
    """
    live: tuple[str, ...] = (session_id,) if session_id else ()
    if sightings is not None and session_id:
        live = record_sighting(sightings, session_id, now=now)
    schedule = read_or_announce(record, now)
    migrated = 0
    skipped: tuple[tuple[Path, str], ...] = ()
    if now >= schedule.due_at:
        report = migrate_scratch(
            main_scratch,
            worktree_scratches,
            now=now,
            process_cwds=process_cwds().cwds,
            live_session_ids=live,
        )
        migrated = len(report.moved)
        skipped = report.skipped
        if schedule.done_at is None:
            schedule = replace(schedule, done_at=now)
            _write_schedule(record, schedule)
    sweep = sweep_scratch(
        main_scratch, now=now, ctime_of=ctime_of, budget_seconds=budget_seconds, strays=False
    )
    for path, outcome, age in sweep.events:
        append_event(
            events,
            {
                "event": EVENT_NAME,
                "outcome": outcome,
                "path": str(path),
                "age_seconds": int(age),
                "at": int(now),
            },
        )
    return TtlRunResult(
        removed=len(sweep.removed),
        migrated=migrated,
        skipped=skipped,
        failed=sweep.failed,
        incomplete=sweep.incomplete,
        notice=schedule_line(schedule, now),
    )
