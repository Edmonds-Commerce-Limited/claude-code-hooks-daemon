"""Expired scratch entries that stay because they hold a git repository (GitHub #1113).

The time-limit sweep never removes an entry with a repository in it, since commits may exist
only there. Such an entry stays until somebody removes it, so a starting session is told how
many there are. Read from names and two directory levels alone: no git runs, nothing is walked,
so a repository further down is missed and the line says "at least". Linked worktrees get a line
of their own: their commits are in the main repository, and one goes by git's worktree removal.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    holds_repository_here,
    stamp_of,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import is_linked_worktree

logger = logging.getLogger(__name__)

#: How long past its limit an entry must be before it counts: the sweep runs at prompts, so a
#: younger one may only be waiting for the next run.
SWEEP_MARGIN_SECONDS: Final[float] = 3600.0
#: Paths the line names; the rest is a count.
MAX_NAMED: Final[int] = 5
_DAY_SECONDS: Final[int] = 86400


def _directories(directory: Path) -> Iterator[Path]:
    """The real subdirectories of ``directory``; none when it is absent or unreadable."""
    if not directory.is_dir():
        return
    try:
        with os.scandir(directory) as entries:
            found = [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError as exc:
        log_and_continue(logger, exc, reason="an unreadable scratch directory is not reported")
        return
    yield from found


def _holds_repository(entry: Path) -> bool:
    """Whether ``entry`` or a directory in it is a clone or a bare repository."""
    return any(
        holds_repository_here(place) or any(d.name == ".git" for d in _directories(place))
        for place in (entry, *_directories(entry))
    )


def _expired_entries(root: Path, now: float) -> Iterator[tuple[Path, float]]:
    """``(entry, age in seconds)`` of each entry the sweep has already passed over."""
    for folder, limit in TTL_FOLDERS.items():
        for entry in _directories(root / folder):
            stamp = stamp_of(entry.name, now=now)
            if stamp is not None and now - stamp > limit + SWEEP_MARGIN_SECONDS:
                yield entry, now - stamp


def _oldest_first(found: Iterable[tuple[Path, float]]) -> tuple[tuple[Path, float], ...]:
    return tuple(sorted(found, key=lambda item: (-item[1], item[0])))


def kept_clones(root: Path, *, now: float) -> tuple[tuple[Path, float], ...]:
    """``(entry, age in seconds)`` of each expired entry with a repository, oldest first."""
    return _oldest_first(item for item in _expired_entries(root, now) if _holds_repository(item[0]))


def kept_worktrees(root: Path, *, now: float) -> tuple[tuple[Path, float], ...]:
    """``(worktree, age of its entry)`` of each linked worktree in an expired entry, oldest first."""
    return _oldest_first(
        (place, age)
        for entry, age in _expired_entries(root, now)
        for place in (entry, *_directories(entry))
        if is_linked_worktree(place)
    )


def _age_of_the_oldest(found: tuple[tuple[Path, float], ...]) -> str:
    days = int(found[0][1] // _DAY_SECONDS)
    return "less than a day old" if days == 0 else f"{days} day{'' if days == 1 else 's'} old"


def _named(found: tuple[tuple[Path, float], ...]) -> str:
    """The first few paths, and how many more there are."""
    more = f" and {len(found) - MAX_NAMED} more" if len(found) > MAX_NAMED else ""
    return ", ".join(str(path) for path, _age in found[:MAX_NAMED]) + more


def kept_clones_line(root: Path, *, now: float) -> str | None:
    """The line on kept repositories a starting session is shown, or None when there is none."""
    found = kept_clones(root, now=now)
    if not found:
        return None
    entries = "entry is" if len(found) == 1 else "entries are"
    return (
        f"At least {len(found)} scratch {entries} past the time limit but kept, the oldest "
        f"{_age_of_the_oldest(found)}: "
        f"each holds a git repository, which the cleanup never deletes ({_named(found)}). "
        f"`{daemon_cli_command_for_docs('scratch', 'remove-clone')} <clone>` deletes one of your "
        "own when nothing exists only there, and otherwise says what does."
    )


def kept_worktrees_line(root: Path, *, now: float) -> str | None:
    """The line on kept linked worktrees a starting session is shown, or None when there is none."""
    found = kept_worktrees(root, now=now)
    if not found:
        return None
    worktrees = "worktree is" if len(found) == 1 else "worktrees are"
    return (
        f"At least {len(found)} linked {worktrees} in scratch past the time limit but kept, the "
        f"oldest {_age_of_the_oldest(found)}: the cleanup never deletes a worktree "
        f"({_named(found)}). For one of your own, merge its branch or send the branch to a vote "
        f"(`{daemon_cli_command_for_docs('branch-reject', 'request')} <branch>`), then run "
        "`git worktree remove <path>`."
    )
