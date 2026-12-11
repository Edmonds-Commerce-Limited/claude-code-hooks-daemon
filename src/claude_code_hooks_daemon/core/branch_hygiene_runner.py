"""Run branch hygiene automatically and say once what it removed (Plan 00656 R2).

The every-prompt surface calls :meth:`HygieneRunner.kick`; at most once per
interval per repository it starts a background run of
:func:`branch_handover.handed_over` and :func:`branch_handover.remove_handed_over`,
so a prompt never waits on git or the remote. The same run then applies the
expired-scratch housekeeping step (``scratch-sweep-apply``). The run's one-line summary is held
until the next prompt takes it with :meth:`HygieneRunner.take_report`. Nothing here
asks a question and nothing here raises: a failed run is logged and is silence.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_handover import (
    HandoverRemoval,
    handed_over,
    open_pr_branches,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.holder_refs import fetch_holder_refs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch

logger = logging.getLogger(__name__)

#: Seconds between two automatic runs on one repository.
HYGIENE_INTERVAL_SECONDS: Final[float] = 600.0
#: Upper bound on the expired-scratch step, which walks and archives entries.
SCRATCH_STEP_TIMEOUT_SECONDS: Final[float] = 300.0
#: The housekeeping step's own first line, ``scratch-sweep-apply: removed N entr...``.
_SCRATCH_REMOVED = re.compile(
    r"^scratch-sweep-apply: removed (?P<n>[0-9]+) (?P<noun>entry|entries)"
)

Sweep = Callable[[Path, BranchesConfig], HandoverRemoval]
Scratch = Callable[[Path], str | None]
Starter = Callable[[Callable[[], None]], None]


def scratch_clause(exit_code: int, output: str) -> str | None:
    """The report clause for one expired-scratch run, or None when nothing was removed."""
    first = output.splitlines()[0] if output else ""
    found = _SCRATCH_REMOVED.match(first)
    if exit_code != 0 or found is None or found.group("n") == "0":
        return None
    return (
        f"expired scratch: removed {found.group('n')} {found.group('noun')} (archived, restorable)"
    )


def sweep_expired_scratch(repo: Path) -> str | None:
    """Run the housekeeping ``scratch-sweep-apply`` step (Plan 00627 R13) on ``repo``.

    The owner granted that step alone to act with no confirmation; it is run as the
    daemon's own CLI in a child process so its printed report never mixes with the
    daemon's output. A refusal or a timeout removes nothing and reports nothing.
    """
    argv = [
        sys.executable,
        "-m",
        "claude_code_hooks_daemon.daemon.cli",
        "--project-root",
        str(repo),
        "housekeeping",
        "--run",
        "scratch-sweep-apply",
    ]
    try:
        done = subprocess.run(
            argv,
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=SCRATCH_STEP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the expired-scratch step did not finish; nothing is reported",
            level=logging.WARNING,
        )
        return None
    if done.returncode != 0:
        logger.warning("branch hygiene: scratch-sweep-apply refused: %s", done.stderr.strip())
    return scratch_clause(done.returncode, done.stdout)


def sweep_handed_over(
    repo: Path,
    config: BranchesConfig,
    pr_lookup: Callable[[Path], frozenset[str] | None] = open_pr_branches,
) -> HandoverRemoval:
    """Remove every branch R1 proves handed over.

    Nothing when the remote default is unknown, or when the open pull requests cannot
    be read: the head or base of an open pull request is never removed (review I-A).
    """
    default = resolve_remote_default_branch(config, repo, remote=config.remote)
    if not default:
        return HandoverRemoval()
    open_prs = pr_lookup(repo)
    if open_prs is None:
        return HandoverRemoval()
    # Refresh the copies of the remote's non-branch holders (refs/archive/*); a failed
    # fetch only leaves them as they were, since every delete checks the live remote.
    fetch_holder_refs(repo, config)
    found = handed_over(repo, config, default, keep=open_prs)
    return remove_handed_over(repo, config, default, found)


def _one_line(branches: str | None, scratch: str | None) -> str | None:
    """Both reports in ONE line: the branch summary, then the scratch clause."""
    if branches is None:
        return None if scratch is None else f"Branch hygiene: {scratch}"
    return branches if scratch is None else f"{branches} Also {scratch}."


def _background(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="branch-hygiene", daemon=True).start()


class HygieneRunner:
    """Throttled background runs and the report each leaves for the next prompt."""

    def __init__(
        self,
        *,
        sweep: Sweep = sweep_handed_over,
        scratch: Scratch = sweep_expired_scratch,
        start: Starter = _background,
        clock: Callable[[], float] = time.monotonic,
        interval: float = HYGIENE_INTERVAL_SECONDS,
    ) -> None:
        self._sweep = sweep
        self._scratch = scratch
        self._start = start
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._running: set[str] = set()
        self._reports: dict[str, str] = {}
        self._keys: dict[str, str] = {}

    def kick(self, repo: Path, config: BranchesConfig) -> None:
        """Start a run on ``repo`` when none is running and the interval has passed."""
        key = self._key(repo)
        with self._lock:
            now = self._clock()
            last = self._last.get(key)
            if key in self._running or (last is not None and now - last < self._interval):
                return
            self._last[key] = now
            self._running.add(key)

        def job() -> None:
            try:
                line = _one_line(self._sweep(repo, config).summary(), self._scratch(repo))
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

    def _key(self, repo: Path) -> str:
        """One key per REPOSITORY (its git common dir), so linked worktrees share a run."""
        cached = self._keys.get(str(repo))
        if cached is not None:
            return cached
        found = run_git(
            repo,
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            timeout=Timeout.GIT_CONTEXT,
        )
        key = found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else str(repo)
        self._keys[str(repo)] = key
        return key

    def take_report(self, repo: Path) -> str | None:
        """The one line the last run left for ``repo``, once; None when there is none."""
        key = self._key(repo)
        with self._lock:
            return self._reports.pop(key, None)


#: The runner the prompt surface shares across sessions of this daemon.
HYGIENE_RUNNER: Final[HygieneRunner] = HygieneRunner()
