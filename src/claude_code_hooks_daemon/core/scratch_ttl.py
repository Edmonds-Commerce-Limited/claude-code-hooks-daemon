"""Scratch by declared time limit: four folders and a plain sweep (Plan 00665 DESIGN-scratch-ttl.md).

Skeleton only: the folder table and the report shape are fixed here so the tests fail on their own
assertions. The sweep itself is built against those tests.
"""

from __future__ import annotations

import os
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
    """What one sweep did: what it removed (with ages), what it left, what it could not finish."""

    removed: tuple[Path, ...] = ()
    events: tuple[tuple[Path, float], ...] = ()
    left_for_the_worktree_rule: tuple[Path, ...] = ()
    failed: tuple[Path, ...] = ()


def _device_of(path: Path) -> int:
    return os.lstat(path).st_dev


def sweep_scratch(
    root: Path, *, now: float, device_of: Callable[[Path], int] = _device_of
) -> SweepReport:
    """Remove every entry under ``root`` past its folder's limit, aged from first sight."""
    del root, now, device_of
    return SweepReport()
