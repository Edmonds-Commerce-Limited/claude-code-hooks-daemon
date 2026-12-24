"""The bounded-walk budget the project census spends (Plan 00665).

One :class:`WalkBudget` (a deadline and an inode cap) is shared by every root of one census walk.
The walk itself lives in :mod:`claude_code_hooks_daemon.utils.bounded_walk`; a spent budget stops
it with a reason, and an incomplete walk is never read as "nothing there".
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

ScandirFn = Callable[[str], AbstractContextManager[Iterator[os.DirEntry[str]]]]


class WalkBudget:
    """One deadline and one inode cap, shared by every entry of one sweep.

    With ``entry_share`` (the daemon's automatic pass) one entry may also spend at most
    that fraction of the deadline: :meth:`begin_entry` starts its allowance, and an entry
    that overruns it stops with a reason of its own while the shared budget stays unspent,
    so the walk goes on with the entries after it. The deadline always wins: an allowance
    longer than the time left ends on the deadline.
    """

    def __init__(
        self,
        *,
        seconds: float,
        max_inodes: int,
        clock: Callable[[], float] = time.monotonic,
        entry_share: float | None = None,
    ) -> None:
        if seconds <= 0 or max_inodes < 1:
            raise ValueError("a walk budget needs positive seconds and at least one inode")
        if entry_share is not None and not 0 < entry_share <= 1:
            raise ValueError("an entry share is a fraction of the deadline, above 0 up to 1")
        self._clock = clock
        self._deadline = clock() + seconds
        self._max_inodes = max_inodes
        self._inodes = 0
        self._entry_allowance = None if entry_share is None else seconds * entry_share
        self._entry_share = entry_share
        self._entry_deadline: float | None = None
        self._entry_reason = ""
        self.spent_reason = ""

    def begin_entry(self) -> None:
        """Start the next entry's allowance; a no-op without an ``entry_share``."""
        self._entry_reason = ""
        if self._entry_allowance is not None:
            self._entry_deadline = self._clock() + self._entry_allowance

    def spend(self) -> str:
        """Charge one inode. Returns why the walk must stop, or "" while it may go on.

        The reason is the shared budget's once that is spent, else the current entry's cap.
        """
        if self.spent_reason:
            return self.spent_reason
        if self._entry_reason:
            return self._entry_reason
        self._inodes += 1
        if self._inodes > self._max_inodes:
            self.spent_reason = f"inode cap of {self._max_inodes} reached"
            return self.spent_reason
        now = self._clock()
        if now >= self._deadline:
            self.spent_reason = "walk deadline reached"
            return self.spent_reason
        if self._entry_deadline is not None and now >= self._entry_deadline:
            share = f"{(self._entry_share or 0):.0%}"
            self._entry_reason = f"entry cap of {share} of the walk deadline reached"
        return self._entry_reason


__all__ = [
    "ScandirFn",
    "WalkBudget",
]
