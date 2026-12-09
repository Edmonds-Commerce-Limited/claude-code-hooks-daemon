"""Record the newest REPL tool call this daemon saw (Plan 00650 Task 5.3).

Every PreToolUse reaches the daemon, and in Code Mode the script itself
arrives as tool_name ``REPL``. The bug reporters read the record this module
keeps to say whether, and how recently, Code Mode was actually in use: the env
var only REQUESTS it.

Hot-path constraints (Plan 00652): the check on each call is an in-memory
comparison under a lock; the write happens on a background thread, overwrites
one small file in place, and is skipped while the same session is seen again
within :data:`REPL_SIGHTING_REFRESH_SECONDS`. A failed write is logged and never
reaches dispatch: the hook result is already decided.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants import ToolName
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.utils.code_mode import ReplSighting, write_repl_sighting
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: A repeat sighting of the same session inside this window is not rewritten.
REPL_SIGHTING_REFRESH_SECONDS: Final[float] = 60.0
_THREAD_NAME: Final[str] = "repl-sighting"


def _spawn_daemon_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name=_THREAD_NAME, daemon=True).start()


class ReplSightingRecorder:
    """Keeps the REPL sighting record current, cheaply.

    Args:
        dir_resolver: Returns the daemon's untracked directory. Called on the
            background thread, so a slow or failing resolution costs dispatch
            nothing.
        clock: Epoch-seconds clock.
        spawn: Runs the write off the calling thread. Tests pass an inline
            runner.
    """

    def __init__(
        self,
        *,
        dir_resolver: Callable[[], Path],
        clock: Callable[[], float] = time.time,
        spawn: Callable[[Callable[[], None]], None] = _spawn_daemon_thread,
    ) -> None:
        self._dir_resolver = dir_resolver
        self._clock = clock
        self._spawn = spawn
        self._lock = threading.Lock()
        self._last_written: ReplSighting | None = None
        self._idle = threading.Event()
        self._idle.set()

    def observe(self, *, event_type: EventType, tool_name: str, session_id: str | None) -> None:
        """Note one dispatched event; record it when it is a REPL PreToolUse.

        Args:
            event_type: The event dispatched.
            tool_name: Its tool name ("" when it has none).
            session_id: The payload's session id, when it carries one.
        """
        if event_type != EventType.PRE_TOOL_USE or tool_name != ToolName.REPL:
            return
        sighting = ReplSighting(seen_at=self._clock(), session_id=session_id or "")
        with self._lock:
            last = self._last_written
            if (
                last is not None
                and last.session_id == sighting.session_id
                and sighting.seen_at - last.seen_at < REPL_SIGHTING_REFRESH_SECONDS
            ):
                return
            self._last_written = sighting
            self._idle.clear()
        self._spawn(lambda: self._write(sighting))

    def wait_idle(self, timeout: float) -> bool:
        """Wait for the latest write to finish (for tests and shutdown).

        Args:
            timeout: Seconds to wait at most.

        Returns:
            True when no write is pending.
        """
        return self._idle.wait(timeout)

    def _write(self, sighting: ReplSighting) -> None:
        try:
            write_repl_sighting(self._dir_resolver(), sighting)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "without a project context there is nowhere to keep the REPL sighting; "
                    "reports will say no REPL tool call was seen"
                ),
            )
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "an unwritable REPL sighting record loses only the Code Mode line of a "
                    "later report; the hook result is already decided"
                ),
            )
        finally:
            self._idle.set()
