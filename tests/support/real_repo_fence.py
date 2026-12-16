"""A fence that keeps the daemon's acting code off any real repository during a test run.

The daemon's automatic branch hygiene runs on a background thread against the project
root. A test that leaves that root pointing at the checkout pytest runs in lets the run
act on the real repository and its remote. This module fences the ACTING paths only:

* ``HygieneRunner.kick`` (the entry point of the automatic run), and
* the daemon's one git spawner, for commands that delete or publish (``push``,
  ``branch -d/-D``, ``worktree remove/prune``, ``update-ref -d``).

A target is acceptable when its ``git rev-parse --git-common-dir`` lies under a tmp root
(the system tmp directory, ``TMPDIR`` and pytest's base temp directory). A refused action
is recorded in a lock-guarded list shared by every thread and is not performed; the
autouse fixture in ``tests/conftest.py`` fails the test at teardown with the record.
Reading a real repository is never fenced, and there is no allow-list: a test that must
act uses a tmp repository.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from time import monotonic as _monotonic  # bound at import: a test may patch time.monotonic
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_hygiene_runner
from claude_code_hooks_daemon.utils import git_repo

_PROBE_SECONDS = 15.0
_REFUSED = 1


def _short_flags_delete(arg: str) -> bool:
    """True for a short-flag cluster (``-d``, ``-D``, ``-df``) that carries a delete."""
    return arg.startswith("-") and not arg.startswith("--") and "d" in arg.lower()


def acting_git(args: Sequence[str]) -> bool:
    """True when ``git <args>`` deletes a ref or worktree, or publishes to a remote."""
    if not args:
        return False
    command, rest = args[0], args[1:]
    if command == "push":
        return True
    if command == "branch":
        return any(arg == "--delete" or _short_flags_delete(arg) for arg in rest)
    if command == "worktree":
        return bool(rest) and rest[0] in ("remove", "prune")
    if command == "update-ref":
        return "-d" in rest
    return False


def _common_dir(path: Path) -> Path | None:
    """The git common directory of the repository at ``path``; None when there is none."""
    if not path.exists():
        return None
    found = subprocess.run(  # fixed argv, no shell, the trusted git binary
        ["git", "-C", str(path), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        timeout=_PROBE_SECONDS,
        check=False,
    )
    text = found.stdout.strip()
    return Path(text).resolve() if found.returncode == 0 and text else None


def _within(path: Path, root: Path) -> bool:
    """True when ``path`` is ``root`` or below it."""
    return path == root or root in path.parents


class RealRepoFence:
    """Decide whether the daemon may act on a repository, and keep the refusals."""

    def __init__(self, tmp_roots: Iterable[Path]) -> None:
        self._roots = tuple(root.resolve() for root in tmp_roots)
        self._lock = threading.Lock()
        self._violations: list[str] = []

    def permits(self, path: Path, action: str) -> bool:
        """True when ``path`` is no repository or one under a tmp root; else record, False."""
        common = _common_dir(path)
        if common is None or any(_within(common, root) for root in self._roots):
            return True
        with self._lock:
            self._violations.append(f"{action} on {path} (git dir {common})")
        return False

    def drain(self) -> list[str]:
        """The recorded refusals so far; the record is emptied."""
        with self._lock:
            taken, self._violations = self._violations, []
        return taken

    def raise_if_violated(self) -> None:
        """Fail with every recorded refusal (and clear them)."""
        violations = self.drain()
        if violations:
            raise AssertionError(
                "The daemon tried to act on a git repository outside the tmp area; the "
                "fence refused every attempt:\n  "
                + "\n  ".join(violations)
                + "\nPoint the test at a tmp_path repository or project root "
                "(ProjectContext, or the handler's project root override). See "
                "tests/support/real_repo_fence.py."
            )


HYGIENE_THREAD_NAME = branch_hygiene_runner.HYGIENE_THREAD_NAME


def join_hygiene_threads(timeout: float) -> list[str]:
    """Wait for every background hygiene thread to finish; name those still running.

    A run a test started on a tmp project must end with that test. Left running, it
    calls ``subprocess.run`` and git while a later test has it patched, consuming that
    test's finite ``side_effect`` list. ``timeout`` is the total wait.

    It runs at teardown, where the finishing test's own patch of ``time.monotonic``
    may still be live, so it reads the clock bound at import and only when a
    hygiene thread exists.
    """
    running = [t for t in threading.enumerate() if t.name == HYGIENE_THREAD_NAME]
    if not running:
        return []
    deadline = _monotonic() + timeout
    for thread in running:
        thread.join(timeout=max(0.0, deadline - _monotonic()))
    return [t.name for t in running if t.is_alive()]


_installed: RealRepoFence | None = None


def installed_fence() -> RealRepoFence:
    """The fence the session installed."""
    if _installed is None:
        raise RuntimeError("the real-repository fence is not installed")
    return _installed


def tmp_roots(base_temp: Path) -> list[Path]:
    """The tmp area: the system tmp directory, ``TMPDIR`` and pytest's base temp directory."""
    roots = [Path(tempfile.gettempdir()), base_temp]
    from_env = os.environ.get("TMPDIR")
    if from_env:
        roots.append(Path(from_env))
    return roots


def install(patch: pytest.MonkeyPatch, fence: RealRepoFence) -> None:
    """Wrap the two acting chokepoints with ``fence`` until ``patch`` is undone."""
    global _installed
    _installed = fence
    original_spawn = git_repo._spawn_git
    original_kick = branch_hygiene_runner.HygieneRunner.kick

    def spawn(
        cwd: Path,
        args: Sequence[str],
        stdin_text: str | None,
        timeout: float,
        child_env: Any,
    ) -> subprocess.CompletedProcess[str]:
        if acting_git(args) and not fence.permits(cwd, f"git {' '.join(args)}"):
            return subprocess.CompletedProcess(
                git_repo._git_argv(cwd, args), _REFUSED, "", "refused by the real-repo fence"
            )
        return original_spawn(cwd, args, stdin_text, timeout, child_env)

    def kick(
        self: branch_hygiene_runner.HygieneRunner,
        repo: Path,
        config: BranchesConfig,
        session_id: str | None = None,
    ) -> None:
        if fence.permits(repo, "branch hygiene run"):
            original_kick(self, repo, config, session_id)

    patch.setattr(git_repo, "_spawn_git", spawn)
    patch.setattr(branch_hygiene_runner.HygieneRunner, "kick", kick)
