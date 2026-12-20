"""Shared ``/proc`` readers and statistics for the daemon benches in ``scripts/perf/`` (Plan 00658).

The start-up probe, the per-call bench, the relay RSS probe and the RSS sampler all read a
process's ``/proc`` files and summarise lists of numbers; this module is the one copy of
that code. It is imported by its siblings, never run on its own.

Every reader takes ``proc_root`` so a test can point it at a fake tree, and none of them
writes anything.
"""

from __future__ import annotations

import json
import os
import socket
import statistics
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

PROC_ROOT: Final[Path] = Path("/proc")
TICK_HZ: Final[int] = os.sysconf("SC_CLK_TCK")
STATUS_KEYS: Final[tuple[str, ...]] = ("VmRSS", "VmHWM", "RssAnon", "RssFile", "VmSwap", "Threads")
SMAPS_KEYS: Final[tuple[str, ...]] = ("Rss", "Pss", "Pss_Anon", "Anonymous", "Private_Dirty")
IO_KEYS: Final[tuple[str, ...]] = (
    "rchar",
    "wchar",
    "syscr",
    "syscw",
    "read_bytes",
    "write_bytes",
    "cancelled_write_bytes",
)
# /proc/<pid>/stat fields after the ")" that closes comm: index 0 is field 3 (state), so
# utime (field 14) is index 11, stime 12, cutime 13, cstime 14.
_STAT_UTIME: Final[int] = 11
_STAT_STIME: Final[int] = 12
_STAT_CUTIME: Final[int] = 13
_STAT_CSTIME: Final[int] = 14
_SMAPS_HEADER_LINES: Final[int] = 1
_GIT_DIR_NAME: Final[str] = ".git"
_GIT_TIMEOUT_S: Final[float] = 10.0
RELAY_NAME: Final[str] = "hooks-relay"
RELAY_ENV: Final[str] = "HOOKS_DAEMON_RELAY_BINARY"


@dataclass(frozen=True)
class CpuTimes:
    """A process's own CPU seconds and those of the children it has reaped."""

    self_s: float
    children_s: float


def parse_keyed(text: str, keys: Iterable[str], *, skip_lines: int = 0) -> dict[str, int]:
    """The integer value of each ``key: value [unit]`` line whose key is in ``keys``.

    Raises:
        ValueError: If a wanted key's value is not an integer.
    """
    wanted = frozenset(keys)
    out: dict[str, int] = {}
    for line in text.splitlines()[skip_lines:]:
        key, _, value = line.partition(":")
        if key not in wanted:
            continue
        try:
            out[key] = int(value.split()[0])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"{key}: not an integer value: {value!r}") from exc
    return out


def parse_stat_cpu(text: str, *, tick_hz: int = TICK_HZ) -> CpuTimes:
    """User plus system CPU of the process and of its reaped children, from ``stat`` text.

    Raises:
        ValueError: If the line is too short to hold the CPU fields.
    """
    fields = text.rsplit(")", 1)[-1].split()
    if len(fields) <= _STAT_CSTIME:
        raise ValueError(f"stat line too short for the CPU fields: {text!r}")
    return CpuTimes(
        self_s=(int(fields[_STAT_UTIME]) + int(fields[_STAT_STIME])) / tick_hz,
        children_s=(int(fields[_STAT_CUTIME]) + int(fields[_STAT_CSTIME])) / tick_hz,
    )


def _read(pid: int, name: str, proc_root: Path) -> str:
    return (proc_root / str(pid) / name).read_text(encoding="ascii")


def read_status(pid: int, *, proc_root: Path = PROC_ROOT) -> dict[str, int]:
    """VmRSS, VmHWM, RssAnon, RssFile, VmSwap (KiB) and Threads from ``status``."""
    return parse_keyed(_read(pid, "status", proc_root), STATUS_KEYS)


def read_smaps_rollup(pid: int, *, proc_root: Path = PROC_ROOT) -> dict[str, int]:
    """Rss, Pss, Pss_Anon, Anonymous and Private_Dirty (KiB) from ``smaps_rollup``."""
    return parse_keyed(
        _read(pid, "smaps_rollup", proc_root), SMAPS_KEYS, skip_lines=_SMAPS_HEADER_LINES
    )


def read_io(pid: int, *, proc_root: Path = PROC_ROOT) -> dict[str, int]:
    """The ``io`` counters in bytes (``read_bytes`` and ``write_bytes`` are device I/O)."""
    return parse_keyed(_read(pid, "io", proc_root), IO_KEYS)


def read_cpu(pid: int, *, proc_root: Path = PROC_ROOT, tick_hz: int = TICK_HZ) -> CpuTimes:
    """The process's CPU seconds from ``stat``, its own and its reaped children's."""
    return parse_stat_cpu(_read(pid, "stat", proc_root), tick_hz=tick_hz)


def fd_count(pid: int, *, proc_root: Path = PROC_ROOT) -> int:
    """The number of open file descriptors."""
    return sum(1 for _ in (proc_root / str(pid) / "fd").iterdir())


def percentile(values: list[float], p: float) -> float:
    """The nearest-rank ``p``-th percentile of ``values``.

    Raises:
        ValueError: If ``values`` is empty or ``p`` is not in (0, 100].
    """
    if not values:
        raise ValueError("percentile of no values")
    if not 0 < p <= 100:
        raise ValueError(f"percentile must be in (0, 100], got {p}")
    ordered = sorted(values)
    rank = -(-p * len(ordered) // 100)
    return ordered[int(min(len(ordered), max(1, rank))) - 1]


def summarise(values: list[float]) -> dict[str, float]:
    """p50 (the median), p90 (nearest rank), max and mean of ``values``.

    Raises:
        ValueError: If ``values`` is empty.
    """
    if not values:
        raise ValueError("summary of no values")
    return {
        "p50": statistics.median(values),
        "p90": percentile(values, 90),
        "max": max(values),
        "mean": statistics.fmean(values),
    }


def default_hostname() -> str:
    """The host name the daemon keys its runtime files by."""
    return os.environ.get("HOSTNAME") or socket.gethostname()


def host_suffix(hostname: str) -> str:
    """The ``-<host>`` suffix of the daemon's per-host files (pid file, events dir)."""
    return "-" + hostname.replace(" ", "-").lower()


def classify_response(raw: bytes) -> str:
    """A hook response reduced to one verdict word.

    ``permissionDecision`` (or a top-level ``decision``) when present; otherwise
    ``allow-empty`` for an empty reply and ``allow-context`` for one carrying only context.
    ``unparseable`` for anything that is not a JSON object.
    """
    try:
        doc = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return "unparseable"
    if not isinstance(doc, dict):
        return "unparseable"
    specific = doc.get("hookSpecificOutput") or {}
    decision = specific.get("permissionDecision") if isinstance(specific, dict) else None
    decision = decision or doc.get("decision")
    if decision:
        return str(decision)
    return "allow-empty" if not doc else "allow-context"


def checkout_from_common_dir(common_dir: Path) -> Path:
    """The main checkout that owns a git common dir (``<checkout>/.git``).

    A plan worktree has no daemon, venv or relay of its own; the installed ones live in
    the main checkout, which is the parent of the worktree's common dir.

    Raises:
        ValueError: If the common dir is not a ``.git`` directory (a bare repository).
    """
    if common_dir.name != _GIT_DIR_NAME:
        raise ValueError(f"{common_dir} is not a checkout's .git (a bare repository?)")
    return common_dir.parent


def resolve_relay(explicit: Path | None, env: Mapping[str, str], checkout: Path) -> Path:
    """The ``hooks-relay`` binary to drive.

    ``explicit`` if given, else ``HOOKS_DAEMON_RELAY_BINARY`` from ``env`` (the override the
    forwarder honours), else ``<checkout>/untracked/bin/hooks-relay``, the installed one.

    Raises:
        FileNotFoundError: If the chosen path does not exist.
        PermissionError: If it is not executable.
    """
    if explicit is not None:
        path = explicit
    elif env.get(RELAY_ENV):
        path = Path(env[RELAY_ENV])
    else:
        path = checkout / "untracked" / "bin" / RELAY_NAME
    if not path.is_file():
        raise FileNotFoundError(f"{RELAY_NAME} not found at {path}")
    if not os.access(path, os.X_OK):
        raise PermissionError(f"{path} is not executable")
    return path


def main_checkout(start: Path) -> Path:
    """The main checkout of the repository holding ``start`` (itself, outside a worktree).

    Raises:
        RuntimeError: If ``start`` is not inside a git repository.
        ValueError: If the repository is bare.
    """
    done = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["git", "-C", str(start), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode != 0:
        raise RuntimeError(f"not inside a git repository: {start}: {done.stderr.strip()}")
    return checkout_from_common_dir(Path(done.stdout.strip()).resolve())
