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
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import IO, Final

from claude_code_hooks_daemon.core.disposal_events import append_event
from claude_code_hooks_daemon.core.scratch_ttl import (
    LOCKED_WORKTREE,
    TTL_FOLDERS,
    ensure_session_dir,
    migrate_scratch,
    migration_notice,
    sweep_scratch,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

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
#: The longest a prompt waits for the sightings lock before skipping its sighting.
LOCK_WAIT_SECONDS: Final[float] = 0.05
_LOCK_RETRY_SECONDS: Final[float] = 0.005
#: The start of the one line announcing a newly made day directory.
TODAY_PREFIX: Final[str] = "Your scratch directory for today: "
#: Today's directory per (scratch root, session id): a repeat prompt of the day walks nothing.
_TODAY: dict[tuple[str, str], tuple[str, Path]] = {}
_TODAY_LOCK = threading.Lock()
_TODAY_MAX: Final[int] = 256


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
    #: Why the record could not be written (None when it was); the notice says so.
    unrecorded: str | None = None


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
        except FileNotFoundError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"process {pid.name} exited before its cwd was read",
                level=logging.DEBUG,
            )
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
        if not record.exists():
            return None
        data = json.loads(record.read_text(encoding="utf-8"))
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


def _write_schedule(record: Path, schedule: MigrationSchedule) -> str | None:
    """Replace the record whole; None when written, else the reason it was not.

    A failure is logged at WARNING and only delays the migration: the date is announced again on
    each run until it can be recorded.
    """
    payload = {
        "announced_at": schedule.announced_at,
        "due_at": schedule.due_at,
        "done_at": schedule.done_at,
    }
    partial = unique_temp_path(record)
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        partial.replace(record)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the migration record was not written; the date is announced again next run",
            level=logging.WARNING,
        )
        return type(exc).__name__
    return None


def read_or_announce(record: Path, now: float) -> MigrationSchedule:
    """The recorded schedule; on first sight (or an unreadable record) announce one ahead of now."""
    found = _read_schedule(record)
    if found is not None:
        return found
    schedule = MigrationSchedule(announced_at=now, due_at=now + MIGRATION_NOTICE_SECONDS)
    return replace(schedule, unrecorded=_write_schedule(record, schedule))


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


def live_sessions(path: Path, *, now: float) -> frozenset[str]:
    """Every session the record at ``path`` holds as seen within the live window (read only)."""
    return frozenset(
        s for s, at in _read_sightings(path).items() if now - at <= LIVE_SESSION_SECONDS
    )


def _lock_within_bound(lock: IO[str]) -> bool:
    """Take the exclusive lock, retrying for at most :data:`LOCK_WAIT_SECONDS`; False when held."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_LOCK_RETRY_SECONDS)
        else:
            return True


def record_sighting(path: Path, session_id: str, *, now: float) -> tuple[str, ...]:
    """Record ``session_id`` as seen at ``now``; return every session seen within the live window.

    A stamp is a rename, and a rename breaks every path a live session holds (review of call (i)),
    so the migration spares the old-shape directory of every session returned here, not only the
    prompting one's. Sessions quiet for longer than the window are forgotten. The read, update and
    replace hold an exclusive lock, so two sessions recording at once cannot drop each other. The
    lock is waited for at most :data:`LOCK_WAIT_SECONDS`: past that this call records nothing, says
    so in one INFO line and returns the sessions already on record plus this one, so a prompt is
    never held. A failure is logged and the session still counts, so it only spares more, never
    fewer.
    """
    fresh = {session_id: now}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_name(f".{path.name}.lock").open("a", encoding="utf-8") as lock:
            if not _lock_within_bound(lock):
                logger.info(
                    "scratch sightings: the lock is held by another process; this sighting is "
                    "skipped"
                )
                return tuple(sorted({*live_sessions(path, now=now), session_id}))
            seen = _read_sightings(path)
            seen[session_id] = now
            fresh = {s: at for s, at in seen.items() if now - at <= LIVE_SESSION_SECONDS}
            partial = unique_temp_path(path)
            partial.write_text(json.dumps(fresh, sort_keys=True) + "\n", encoding="utf-8")
            partial.replace(path)
    except OSError as exc:
        log_and_continue(logger, exc, reason="the sessions-seen record was not updated")
    return tuple(sorted(fresh))


def _utc(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule_line(schedule: MigrationSchedule, now: float) -> str | None:
    """The announcement before the date; the migration notice until its entries go; then None.

    A schedule that could not be written says so after the line (``unrecorded``).
    """
    line = _schedule_text(schedule, now)
    if schedule.unrecorded is None:
        return line
    unrecorded = (
        f"the migration date could not be recorded ({schedule.unrecorded}); it is announced "
        "again each run until it can be"
    )
    return unrecorded if line is None else f"{line} Note: {unrecorded}."


def _schedule_text(schedule: MigrationSchedule, now: float) -> str | None:
    if schedule.done_at is None:
        return (
            f"Scratch migration is set for {_utc(schedule.due_at)}: from then on every entry outside "
            "the four time-limit folders moves into ttl-24h once it has been quiet for 60 minutes, "
            "stamped with that time, and is removed 24 hours later. Make each new entry with "
            "`hooks-daemon scratch new <name> --ttl <1m|5m|60m|24h>`."
        )
    if now < schedule.done_at + TTL_FOLDERS["ttl-24h"]:
        return migration_notice(schedule.done_at)
    return None


def locked_line(skipped: tuple[tuple[Path, str], ...]) -> str | None:
    """The one line naming each locked worktree whose scratch the migration left; None without one."""
    trees = [str(path.parent.parent) for path, why in skipped if why == LOCKED_WORKTREE]
    if not trees:
        return None
    return (
        f"Scratch left where it is, because git has locked the worktree: {', '.join(trees)}. It "
        "moves into ttl-24h at the next cleanup after `git worktree unlock`."
    )


def _joined(*lines: str | None) -> str | None:
    return " ".join(line for line in lines if line) or None


def session_scratch_step(root: Path, session_id: str, *, now: float) -> str | None:
    """The cheap every-prompt step: record the sighting, make today's directory, say if it is new.

    ``root`` is the scratch root. Returns ``Your scratch directory for today: <path>`` when this
    call made the day's directory, else None. It never sweeps, migrates or walks the scratch tree
    on a repeat prompt (the directory made earlier is remembered), and never raises: a failure is
    logged and the prompt goes on.
    """
    try:
        record_sighting(root.parent / SIGHTINGS_NAME, session_id, now=now)
        day = datetime.fromtimestamp(now, UTC).strftime("%Y%m%d")
        key = (str(root), session_id)
        with _TODAY_LOCK:
            cached = _TODAY.get(key)
        if cached is not None and cached[0] == day and cached[1].is_dir():
            return None
        made, is_new = ensure_session_dir(root, session_id, now=now)
        with _TODAY_LOCK:
            if len(_TODAY) >= _TODAY_MAX:
                _TODAY.clear()
            _TODAY[key] = (day, made)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger, exc, reason="the per-prompt scratch step failed; the next prompt tries again"
        )
        return None
    return f"{TODAY_PREFIX}{made}" if is_new else None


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
    held: Mapping[Path, str] = MappingProxyType({}),
) -> TtlRunResult:
    """Migrate once the date is due, then sweep the four folders and log each entry acted on.

    ``session_id`` is the prompting session. With ``sightings`` it is recorded as seen, and the
    old-shape directory of every session seen within :data:`LIVE_SESSION_SECONDS` waits; without
    it, only the prompting session's does. A scratch in ``held`` is not migrated, for the reason
    given there, and the notice names each locked worktree.
    """
    live: tuple[str, ...] = (session_id,) if session_id else ()
    if sightings is not None:
        live = (
            record_sighting(sightings, session_id, now=now)
            if session_id
            else tuple(sorted(live_sessions(sightings, now=now)))
        )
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
            written_at=ctime_of,
            held=held,
        )
        migrated = len(report.moved)
        skipped = report.skipped
        if schedule.done_at is None:
            schedule = replace(schedule, done_at=now)
            schedule = replace(schedule, unrecorded=_write_schedule(record, schedule))
    sweep = sweep_scratch(
        main_scratch,
        now=now,
        ctime_of=ctime_of,
        budget_seconds=budget_seconds,
        strays=False,
        live_session_ids=frozenset(live),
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
        notice=_joined(schedule_line(schedule, now), locked_line(skipped)),
    )
