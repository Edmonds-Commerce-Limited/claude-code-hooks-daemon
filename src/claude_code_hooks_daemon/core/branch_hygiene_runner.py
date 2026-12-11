"""Run branch hygiene automatically and say once what it removed (Plan 00656 R2).

The every-prompt surface calls :meth:`HygieneRunner.kick`; at most once per
interval per repository it starts a background run of
:func:`branch_handover.handed_over` and :func:`branch_handover.remove_handed_over`,
so a prompt never waits on git or the remote. The run's one-line summary is held
until the next prompt takes it with :meth:`HygieneRunner.take_report`. Nothing here
asks a question and nothing here raises: a failed run is logged and is silence.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import (
    HandoverRemoval,
    handed_over,
    remove_handed_over,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch

logger = logging.getLogger(__name__)

#: Seconds between two automatic runs on one repository.
HYGIENE_INTERVAL_SECONDS: Final[float] = 600.0

Sweep = Callable[[Path, BranchesConfig], HandoverRemoval]
Starter = Callable[[Callable[[], None]], None]


def sweep_handed_over(repo: Path, config: BranchesConfig) -> HandoverRemoval:
    """Remove every branch R1 proves handed over; nothing when the remote default is unknown."""
    default = resolve_remote_default_branch(config, repo, remote=config.remote)
    if not default:
        return HandoverRemoval()
    return remove_handed_over(repo, config, default, handed_over(repo, config, default))


def _background(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="branch-hygiene", daemon=True).start()


class HygieneRunner:
    """Throttled background runs and the report each leaves for the next prompt."""

    def __init__(
        self,
        *,
        sweep: Sweep = sweep_handed_over,
        start: Starter = _background,
        clock: Callable[[], float] = time.monotonic,
        interval: float = HYGIENE_INTERVAL_SECONDS,
    ) -> None:
        self._sweep = sweep
        self._start = start
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._running: set[str] = set()
        self._reports: dict[str, str] = {}

    def kick(self, repo: Path, config: BranchesConfig) -> None:
        """Start a run on ``repo`` when none is running and the interval has passed."""
        key = str(repo)
        with self._lock:
            now = self._clock()
            last = self._last.get(key)
            if key in self._running or (last is not None and now - last < self._interval):
                return
            self._last[key] = now
            self._running.add(key)

        def job() -> None:
            try:
                line = self._sweep(repo, config).summary()
            except Exception as exc:  # a background run must never escape its thread
                log_and_continue(
                    logger,
                    exc,
                    reason="branch hygiene: the automatic run failed; nothing is reported and "
                    "the next interval tries again",
                    level=logging.WARNING,
                )
                line = None
            with self._lock:
                self._running.discard(key)
                if line is not None:
                    self._reports[key] = line

        self._start(job)

    def take_report(self, repo: Path) -> str | None:
        """The one line the last run left for ``repo``, once; None when there is none."""
        with self._lock:
            return self._reports.pop(str(repo), None)


#: The runner the prompt surface shares across sessions of this daemon.
HYGIENE_RUNNER: Final[HygieneRunner] = HygieneRunner()
