"""Progress lines for a scratch sweep, so a long walk is never silent (issue #617).

A sweep of thousands of entries can take minutes; with no output a caller with
a short timeout sees nothing at all. :class:`SweepProgress` is handed to
:func:`~claude_code_hooks_daemon.core.scratch_sweep.run_sweep` and writes one
line when a root's walk starts and ends, and in between at least every
``every_seconds`` or every ``every_entries`` entries, whichever comes first.
"""

from __future__ import annotations

import time
from collections.abc import Callable

#: Every progress line starts with this, so it reads as the verb's own output.
PROGRESS_PREFIX = "scratch-sweep: "

#: The longest a walk goes without a line, in seconds.
DEFAULT_EVERY_SECONDS = 5.0

#: The most entries judged between two lines.
DEFAULT_EVERY_ENTRIES = 250


class SweepProgress:
    """``progress(root, done, total)`` after each entry; writes a line when one is due."""

    def __init__(
        self,
        write: Callable[[str], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        every_seconds: float = DEFAULT_EVERY_SECONDS,
        every_entries: int = DEFAULT_EVERY_ENTRIES,
    ) -> None:
        if every_seconds <= 0 or every_entries < 1:
            raise ValueError("progress needs positive seconds and at least one entry")
        self._write = write
        self._clock = clock
        self._every_seconds = every_seconds
        self._every_entries = every_entries
        self._started = 0.0
        self._last_time = 0.0
        self._last_done = 0

    def note(self, text: str) -> None:
        """Write one line now, such as what the process-table read found."""
        self._write(PROGRESS_PREFIX + text)

    def __call__(self, root: str, done: int, total: int) -> None:
        now = self._clock()
        if done == 0:
            self._started = self._last_time = now
            self._last_done = 0
            self.note(f"judging {total} entries of {root}")
            return
        due = (
            done == total
            or done - self._last_done >= self._every_entries
            or now - self._last_time >= self._every_seconds
        )
        if not due:
            return
        self._last_time = now
        self._last_done = done
        self.note(f"judged {done}/{total} entries of {root} ({now - self._started:.0f}s)")


__all__ = ["DEFAULT_EVERY_ENTRIES", "DEFAULT_EVERY_SECONDS", "PROGRESS_PREFIX", "SweepProgress"]
