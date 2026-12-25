"""The rules for a done worktree on a detached HEAD that is not an agent's (GitHub #1155).

The hygiene line counted such a worktree and no cleanup step looked at it. A person may keep
one on purpose, so three rules come on top of the ones an agent's worktree has to pass:

* it lies inside the main checkout's own folder; one outside is a person's to remove;
* no ignored file would be lost: only its ``untracked/scratch/`` may hold any, and that moves
  into the main checkout for a day;
* a hygiene line that was shown named it :data:`NOTICE_SECONDS` ago, with the command that
  keeps it. The day starts when the line is handed out, not when the run wrote it.

The time of the notice is stored, so a restart neither starts the day again nor skips it. A
record that cannot be read, or that names another worktree at the same path, counts as none.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.blockage_marker import write_json_atomically
from claude_code_hooks_daemon.utils.cli_command import whole_reap_command
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.regenerable_paths import NEVER_REGENERABLE

logger = logging.getLogger(__name__)

NOTICE_SECONDS: Final[int] = 24 * 3600
NOTICE_FILENAME: Final[str] = "detached-worktree-notices.json"
_KEY_WORKTREES: Final[str] = "worktrees"
_KEY_IDENTITY: Final[str] = "identity"
_KEY_NOTICED_AT: Final[str] = "noticed_at"


def outside_reason(path: Path, main: Path) -> str | None:
    """Why the worktree is a person's to remove for its place alone, or None inside ``main``."""
    if path_is_relative_to(path.resolve(), main.resolve()):
        return None
    return (
        "it is outside the repository folder, so it is yours to remove: "
        f"`{whole_reap_command(path.name)}`"
    )


def loss_reason(blockers: Sequence[str]) -> str | None:
    """The first path a removal would lose for good, as a reason, or None when there is none."""
    lost = next((entry for entry in blockers if not entry.startswith(NEVER_REGENERABLE)), None)
    return None if lost is None else f"a removal would lose {lost}"


def _identity(path: Path) -> str:
    """What tells this worktree from another one made at the same path later.

    Raises:
        OSError: The worktree's ``.git`` file cannot be read.
    """
    found = (path / ".git").stat()
    return f"{found.st_ino}-{found.st_mtime_ns}"


class PendingNotice(NamedTuple):
    """A done worktree no shown line has named yet, and the directory its notice is stored in."""

    path: Path
    store: Path


class Notices:
    """When each worktree was first named, stored in the daemon's untracked directory."""

    def __init__(self, untracked: Path) -> None:
        self.store = untracked
        self._path = untracked / NOTICE_FILENAME
        self._entries = self._read()

    def _read(self) -> dict[str, dict[str, object]]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{self._path} cannot be read, so each worktree is named a day ahead again",
            )
            return {}
        entries = raw.get(_KEY_WORKTREES) if isinstance(raw, dict) else None
        if not isinstance(entries, dict):
            return {}
        return {str(key): value for key, value in entries.items() if isinstance(value, dict)}

    def due_at(self, path: Path, now: float) -> float | None:
        """When ``path`` may be removed, or None when it was never named.

        A time in the future is no notice: a clock set back must not shorten the day.
        """
        entry = self._entries.get(str(path))
        if entry is None or entry.get(_KEY_IDENTITY) != _identity(path):
            return None
        noticed = entry.get(_KEY_NOTICED_AT)
        if isinstance(noticed, bool) or not isinstance(noticed, (int, float)) or noticed > now:
            return None
        return float(noticed) + NOTICE_SECONDS

    def record(self, path: Path, now: float) -> float:
        """Store that ``path`` is named now; return when it may be removed.

        Raises:
            OSError: The notice was not stored, so the worktree must not go on its account.
        """
        entry: dict[str, object] = {_KEY_IDENTITY: _identity(path), _KEY_NOTICED_AT: now}
        entries = {**self._entries, str(path): entry}
        write_json_atomically(self._path, {_KEY_WORKTREES: entries})
        self._entries = entries
        return now + NOTICE_SECONDS

    def keep_only(self, paths: Collection[Path]) -> None:
        """Drop the notice of every worktree that is not in ``paths``."""
        wanted = {str(path) for path in paths}
        kept = {key: value for key, value in self._entries.items() if key in wanted}
        if kept == self._entries:
            return
        try:
            write_json_atomically(self._path, {_KEY_WORKTREES: kept})
        except OSError as exc:
            log_and_continue(
                logger, exc, reason="the notice of a worktree that is gone does no harm if it stays"
            )
            return
        self._entries = kept


def start_days(named: Sequence[PendingNotice], now: float) -> None:
    """Store that each worktree in ``named`` was shown now; one that fails is named again later."""
    for path, store in named:
        try:
            Notices(store).record(path, now)
        except OSError as exc:
            log_and_continue(
                logger, exc, reason=f"the notice of {path} is not stored, so it is named again"
            )


def notice_line(path: Path, due_at: float) -> str:
    """``<path> (after 2026-01-02 03:04 UTC)``, for the log."""
    return f"{path} (after {datetime.fromtimestamp(due_at, tz=UTC):%Y-%m-%d %H:%M} UTC)"


__all__ = [
    "NOTICE_FILENAME",
    "NOTICE_SECONDS",
    "Notices",
    "PendingNotice",
    "loss_reason",
    "notice_line",
    "outside_reason",
    "start_days",
]
