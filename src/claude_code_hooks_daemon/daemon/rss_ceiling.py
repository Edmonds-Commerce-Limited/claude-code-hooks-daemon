"""The daemon's RSS ceiling: recycle a daemon whose memory has grown past it (Plan 00648 Task 3.1).

The daemon polls its own resident memory on a timer, which the single event loop
runs between requests. Past ``daemon.memory.rss_ceiling_mib`` it logs, records the
recycle and asks the server for its ordinary shutdown, which finishes in-flight
requests and releases the socket, lock and discovery file. The next hook call
lazy-starts a fresh daemon, exactly as after an idle-timeout or straggler exit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from claude_code_hooks_daemon.daemon.process_memory import read_process_memory
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

RSS_CHECK_INTERVAL_SECONDS = 10.0
RECYCLE_RECORD_FILENAME = "rss-recycle.json"

RssReader = Callable[[], int | None]


@dataclass(frozen=True)
class RecycleRecord:
    """One RSS-ceiling recycle: what the daemon held, the ceiling, and when."""

    rss_mib: int
    ceiling_mib: int
    recycled_at: str


def current_rss_mib() -> int | None:
    """This process's resident set size in MiB; None where ``/proc`` is unavailable."""
    memory = read_process_memory(os.getpid())
    return None if memory is None else memory.rss_mib


def write_recycle_record(untracked_dir: Path, record: RecycleRecord) -> None:
    """Persist ``record`` under ``untracked_dir`` for ``status`` to show."""
    try:
        untracked_dir.mkdir(parents=True, exist_ok=True)
        (untracked_dir / RECYCLE_RECORD_FILENAME).write_text(json.dumps(asdict(record)))
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "an unwritable recycle record only costs `status` its 'Last RSS recycle' "
                "line; the recycle itself must still happen"
            ),
            level=logging.ERROR,
        )


def read_recycle_record(untracked_dir: Path) -> RecycleRecord | None:
    """The last recycle record under ``untracked_dir``; None when there is none.

    Raises:
        OSError: If the record exists but cannot be read.
        ValueError: If the record is not valid JSON of the expected shape.
    """
    path = untracked_dir / RECYCLE_RECORD_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
        return RecycleRecord(
            rss_mib=int(data["rss_mib"]),
            ceiling_mib=int(data["ceiling_mib"]),
            recycled_at=str(data["recycled_at"]),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{path} is not a recycle record: {exc!r}") from exc


def rss_ceiling_status_lines(ceiling_mib: int, untracked_dir: Path) -> list[str]:
    """The ``status`` lines for the ceiling and, when one happened, the last recycle."""
    lines = [f"RSS ceiling: {ceiling_mib} MiB" if ceiling_mib > 0 else "RSS ceiling: disabled"]
    try:
        record = read_recycle_record(untracked_dir)
    except (OSError, ValueError) as exc:
        lines.append(f"Last RSS recycle: record unreadable ({exc})")
        return lines
    if record is not None:
        lines.append(
            f"Last RSS recycle: {record.recycled_at} at {record.rss_mib} MiB "
            f"(ceiling {record.ceiling_mib} MiB)"
        )
    return lines


async def watch_rss_ceiling(
    ceiling_mib: int,
    reader: RssReader,
    interval_seconds: float,
    recycle: Callable[[RecycleRecord], Awaitable[None]],
    untracked_dir: Path | None,
    timestamp: Callable[[], str],
) -> None:
    """Poll the RSS every ``interval_seconds``; on a breach record it and call ``recycle``.

    Returns once it has recycled, when the ceiling is disabled, (logged once at
    INFO) when the RSS cannot be read on this host, or (logged once at ERROR) when
    the very first reading is already over the ceiling: a fresh daemon over it
    would be recycled into another one on every hook call, so it keeps serving.
    """
    if ceiling_mib <= 0:
        return
    first_check = True
    while True:
        rss_mib = reader()
        if rss_mib is None:
            logger.info("RSS ceiling inert: this host exposes no readable process memory")
            return
        if rss_mib > ceiling_mib and first_check:
            logger.error(
                "RSS %d MiB is already over the ceiling of %d MiB at the first check after "
                "start: not recycling, as a fresh daemon would be over it too; the ceiling "
                "is no longer watched. Raise daemon.memory.rss_ceiling_mib or set it to 0",
                rss_mib,
                ceiling_mib,
            )
            return
        first_check = False
        if rss_mib > ceiling_mib:
            logger.warning(
                "RSS %d MiB is over the ceiling of %d MiB: recycling the daemon after "
                "in-flight requests finish; the next hook call starts a fresh one",
                rss_mib,
                ceiling_mib,
            )
            record = RecycleRecord(
                rss_mib=rss_mib, ceiling_mib=ceiling_mib, recycled_at=timestamp()
            )
            if untracked_dir is not None:
                write_recycle_record(untracked_dir, record)
            await recycle(record)
            return
        await asyncio.sleep(interval_seconds)
