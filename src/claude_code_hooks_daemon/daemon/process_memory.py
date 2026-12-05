"""Resident memory of a process, read from ``/proc/<pid>/status`` (Plan 00648 Task 1.3).

``status`` runs in a CLI process but reports the daemon's memory, so it reads the
daemon's ``/proc`` entry through the PID it already holds. Linux only: where
``/proc`` or a field is missing the caller gets None and prints "unavailable".
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

PROC_ROOT = Path("/proc")
PROC_STATUS_FILENAME = "status"
RSS_FIELD = "VmRSS"
PEAK_RSS_FIELD = "VmHWM"
KIB_PER_MIB = 1024
MEMORY_UNAVAILABLE_LINE = "Memory: unavailable"

_FIELD_PATTERN = re.compile(r"^(?P<name>\w+):\s*(?P<value>\d+)\s*kB\s*$", re.MULTILINE)


@dataclass(frozen=True)
class ProcessMemory:
    """A process's current and peak resident set size, in KiB."""

    rss_kib: int
    peak_rss_kib: int

    @property
    def rss_mib(self) -> int:
        """Current resident set size in whole MiB, rounded down."""
        return self.rss_kib // KIB_PER_MIB

    @property
    def peak_rss_mib(self) -> int:
        """Peak resident set size in whole MiB, rounded down."""
        return self.peak_rss_kib // KIB_PER_MIB


def parse_proc_status_memory(text: str) -> ProcessMemory | None:
    """Parse ``/proc/<pid>/status`` text; None when either field is absent or malformed."""
    fields = {m.group("name"): int(m.group("value")) for m in _FIELD_PATTERN.finditer(text)}
    rss = fields.get(RSS_FIELD)
    peak = fields.get(PEAK_RSS_FIELD)
    if rss is None or peak is None:
        return None
    return ProcessMemory(rss_kib=rss, peak_rss_kib=peak)


def read_process_memory(pid: int, proc_root: Path = PROC_ROOT) -> ProcessMemory | None:
    """Read a process's memory from ``proc_root``; None when it cannot be read."""
    text = ""  # an unreadable file parses as "no memory figures", i.e. None
    try:
        text = (proc_root / str(pid) / PROC_STATUS_FILENAME).read_text()
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "read_process_memory: /proc is absent (non-Linux host) or the process has "
                "gone; `status` prints 'Memory: unavailable' rather than failing"
            ),
            level=logging.DEBUG,
        )
    memory = parse_proc_status_memory(text)
    if memory is None and text:
        logger.debug(
            "read_process_memory: %s for pid %d was read but holds no %s/%s kB fields",
            PROC_STATUS_FILENAME,
            pid,
            RSS_FIELD,
            PEAK_RSS_FIELD,
        )
    return memory


def memory_status_line(pid: int, proc_root: Path = PROC_ROOT) -> str:
    """The ``Memory:`` line ``status`` prints for the daemon at ``pid``."""
    memory = read_process_memory(pid, proc_root)
    if memory is None:
        return MEMORY_UNAVAILABLE_LINE
    return f"Memory: {memory.rss_mib} MiB RSS (peak {memory.peak_rss_mib} MiB)"
