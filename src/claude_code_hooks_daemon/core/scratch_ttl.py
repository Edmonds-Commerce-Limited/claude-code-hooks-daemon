"""Scratch by declared time limit: four folders and a plain sweep (Plan 00665 DESIGN-scratch-ttl.md).

An entry's age is the unix stamp in its name (``<unix seconds>-<name>``, set by ``scratch new``); an
unstamped stray ages from its ctime. Skeleton only: the folder table, the report shape and the seams
are fixed here so the tests fail on their own assertions. The sweep is built against those tests.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

#: Each folder and its limit in seconds; there are no other limits (design section 1).
TTL_FOLDERS: Final[Mapping[str, float]] = MappingProxyType(
    {"ttl-1m": 60.0, "ttl-5m": 300.0, "ttl-60m": 3600.0, "ttl-24h": 86400.0}
)


@dataclass(frozen=True)
class SweepReport:
    """What one sweep did.

    ``events`` holds one ``(path, outcome, age seconds)`` per entry it acted on or left;
    ``incomplete`` is True when the run stopped at its budget and the next run resumes.
    """

    removed: tuple[Path, ...] = ()
    events: tuple[tuple[Path, str, float], ...] = ()
    left_for_the_worktree_rule: tuple[Path, ...] = ()
    failed: tuple[Path, ...] = ()
    incomplete: bool = False


def sweep_scratch(
    root: Path,
    *,
    now: float,
    ctime_of: Callable[[Path], float] | None = None,
    device_of: Callable[[Path], int] | None = None,
    remove_tree: Callable[[Path], None] | None = None,
    clock: Callable[[], float] | None = None,
    budget_seconds: float | None = None,
) -> SweepReport:
    """Remove every entry under ``root`` past its folder's limit. ``None`` seams mean the real ones."""
    del root, now, ctime_of, device_of, remove_tree, clock, budget_seconds
    return SweepReport()


def new_entry(root: Path, name: str, limit: str, *, now: float) -> Path:
    """Make ``root/ttl-<limit>/<unix>-<name>`` and return it; refuse any other limit or an unsafe name."""
    del name, limit, now
    return root


@dataclass(frozen=True)
class MigrationReport:
    """The one-off migration: each ``(from, to)`` it renamed, and each ``(entry, reason)`` it left."""

    moved: tuple[tuple[Path, Path], ...] = ()
    skipped: tuple[tuple[Path, str], ...] = ()


def migrate_scratch(
    main_scratch: Path,
    worktree_scratches: tuple[Path, ...],
    *,
    now: float,
    process_cwds: tuple[Path, ...],
    device_of: Callable[[Path], int] | None = None,
    rename: Callable[[Path, Path], None] | None = None,
    live_session_ids: tuple[str, ...] = (),
) -> MigrationReport:
    """Rename every existing entry into ``main_scratch/ttl-24h/<now>-<name>``; skip and name the rest.

    A session directory whose session is in ``live_session_ids`` is left until that session ends.
    """
    del main_scratch, worktree_scratches, now, process_cwds, device_of, rename, live_session_ids
    return MigrationReport()


def scratch_root_for(
    cwd: Path, *, writable: Callable[[Path], bool] | None = None
) -> tuple[Path, str | None]:
    """The scratch root ``cwd`` writes to, and why it is not the main tree's (None when it is).

    The main tree's ``untracked/scratch`` only when it is proven (Plan 00665 S1); otherwise the
    current checkout's own.
    """
    del writable
    return cwd, "not built"


def migration_notice(stamped_at: float) -> str:
    """The one line naming when existing scratch was stamped and when it is removed (UTC)."""
    del stamped_at
    return ""


def session_dir(root: Path, session_id: str, *, now: float) -> Path:
    """Today's (UTC) session directory, ``root/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``, made once a day."""
    del session_id, now
    return root
