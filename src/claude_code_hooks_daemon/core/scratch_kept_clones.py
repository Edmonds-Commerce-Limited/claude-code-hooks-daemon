"""Expired scratch entries that stay because they hold a git repository (GitHub #1113).

The time-limit sweep never removes an entry with a repository in it, since commits may exist
only there. Such an entry stays until somebody removes it, so a starting session is told how
many there are. Read from names and two directory levels alone: no git runs, nothing is walked,
so a repository further down is missed and the line says "at least". An entry directly in scratch,
from before the time-limit folders, is never moved into one while it holds a repository, so it
counts too, by the newest write git left in the repository. Linked worktrees get a line
of their own: their commits are in the main repository, and one goes by git's worktree removal.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Final, TypeVar

from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    holds_repository_here,
    last_git_write,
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

T = TypeVar("T")


def _asked(question: Callable[[Path], T], place: Path) -> T | None:
    """``question``'s answer for ``place``; None where it may not be read, so one entry of
    another user never costs the line on the others."""
    answer: T | None = None
    try:
        answer = question(place)
    except OSError as exc:
        log_and_continue(logger, exc, reason="an unreadable scratch entry is not reported")
    return answer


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


def _unsorted_clones(root: Path, now: float) -> Iterator[tuple[Path, float]]:
    """``(entry, age)`` of each repository's entry directly in ``root``, a day after its last use."""
    limit = TTL_FOLDERS["ttl-24h"] + SWEEP_MARGIN_SECONDS
    for entry in _directories(root):
        if entry.name in TTL_FOLDERS or not _asked(_holds_repository, entry):
            continue
        used = _asked(_last_use, entry)
        if used is not None and now - used > limit:
            yield entry, now - used


def _last_use(entry: Path) -> float:
    """The newest time of ``entry`` and of the files git writes in a repository in it."""
    places = (entry, *_directories(entry))
    writes = (last_git_write(git_dir) for place in places for git_dir in (place, place / ".git"))
    return max(entry.stat().st_mtime, *writes)


def _oldest_first(found: Iterable[tuple[Path, float]]) -> tuple[tuple[Path, float], ...]:
    return tuple(sorted(found, key=lambda item: (-item[1], item[0])))


def kept_clones(root: Path, *, now: float) -> tuple[tuple[Path, float], ...]:
    """``(entry, age in seconds)`` of each expired entry with a repository, oldest first."""
    expired = (item for item in _expired_entries(root, now) if _asked(_holds_repository, item[0]))
    return _oldest_first((*expired, *_unsorted_clones(root, now)))


def kept_worktrees(root: Path, *, now: float) -> tuple[tuple[Path, float], ...]:
    """``(worktree, age of its entry)`` of each linked worktree in an expired entry, oldest first."""
    return _oldest_first(
        (place, age)
        for entry, age in _expired_entries(root, now)
        for place in (entry, *_directories(entry))
        if _asked(is_linked_worktree, place)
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
        f"({_named(found)}). For one of your own that is no longer needed, run "
        "`git worktree remove <path>`: its branch stays, and the guard refuses when something "
        "would be lost."
    )
