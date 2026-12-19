"""A fixture repository, and a private daemon rooted at it, for the playbook harness.

A probe's verdict must come from its handler, not from the checkout the suite
happens to run in. Two handler families read repository state the harness does
not control: the detached-HEAD commit guard reads HEAD, and the branch-creation
guard counts the branch pool. Run against the real checkout, a release lane
(detached, pool at its cap) failed ten probes that had nothing wrong with them.

So the repository is BUILT here: the source's tracked files, as they are on
disk, committed on a named branch in a fresh ``git init`` with no other branch
and no remote. A daemon rooted at that repository answers the probes, which
makes HEAD, the pool and the ledgers it consults the fixture's own.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from claude_code_hooks_daemon.constants.protocol import (
    TEAMCHAT_KIT_ENV_VAR,
    TEAMCHAT_RUNTIME_ENV_VAR,
)
from claude_code_hooks_daemon.daemon.paths import get_socket_path

#: The one branch the fixture holds, and the one HEAD is attached to.
FIXTURE_BRANCH = "playbook-fixture"

#: A teamchat seat of the session running the suite. The wrapper stamps these
#: onto every payload, so inherited they turn each probe into a seat session and
#: the seat denies (GitHub #843) answer ahead of the handler a probe declares.
_SESSION_TEAMCHAT_VARIABLES = (TEAMCHAT_RUNTIME_ENV_VAR, TEAMCHAT_KIT_ENV_VAR)

#: An address nothing listens on; the fixture never fetches or pushes.
FIXTURE_REMOTE_URL = "https://example.invalid/playbook-fixture.git"

_GIT_TIMEOUT_SECONDS = 300
_DAEMON_CONTROL_TIMEOUT_SECONDS = 180
_STOP_SETTLE_SECONDS = 15


def _isolated_env(ceiling: Path) -> dict[str, str]:
    """An environment in which git reads no ambient config and cannot climb out.

    Identity comes from the environment rather than ``-c`` so a command that
    itself spawns git (a commit hook) inherits it too.
    """
    env = dict(os.environ)
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "playbook-fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "playbook-fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "GIT_CEILING_DIRECTORIES": str(ceiling),
        }
    )
    for ambient in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(ambient, None)
    return env


def _git(directory: Path, *args: str, ceiling: Path | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(directory), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=_GIT_TIMEOUT_SECONDS,
        env=_isolated_env(ceiling or directory.parent),
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {directory}: {result.stderr.strip()[-400:]}"
        )
    return result.stdout


def _tracked_paths(source: Path) -> list[str]:
    raw = _git(source, "ls-files", "-z", ceiling=source.parent)
    return [entry for entry in raw.split("\0") if entry]


def _copy_entry(source: Path, destination: Path, relative: str) -> None:
    origin = source / relative
    target = destination / relative
    if origin.is_symlink():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(origin.readlink())
    elif origin.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target)
    # A path tracked but absent on disk (deleted, or a submodule directory) is
    # not part of the tree the suite is judging, so it is not part of the fixture.


def build_fixture_repo(destination: Path, source: Path) -> Path:
    """Create ``destination`` as a fresh repository holding ``source``'s tracked files.

    HEAD is attached to ``FIXTURE_BRANCH``, which is the only ref, and the tree
    is clean. Nothing about ``source``'s HEAD, branches or remotes is carried.

    Raises:
        FileExistsError: ``destination`` already exists; a fixture is never
            built over something that was there.
    """
    if destination.exists():
        raise FileExistsError(f"refusing to build a fixture over {destination}")
    destination.mkdir(parents=True)
    for relative in _tracked_paths(source):
        _copy_entry(source, destination, relative)
    _git(destination, "init", "-q", "-b", FIXTURE_BRANCH)
    # The daemon refuses a project with no `origin` (it names the repository
    # from it). The URL is never contacted: nothing here fetches, so the remote
    # adds no ref to the pool.
    _git(destination, "remote", "add", "origin", FIXTURE_REMOTE_URL)
    _git(destination, "add", "-A")
    _git(destination, "commit", "-q", "--no-verify", "-m", "playbook fixture")
    return destination


def detach_head(fixture: Path) -> None:
    """Detach the fixture's HEAD at its own tip."""
    _git(fixture, "checkout", "-q", "--detach")


def reattach_head(fixture: Path) -> None:
    """Attach the fixture's HEAD to ``FIXTURE_BRANCH`` again."""
    _git(fixture, "checkout", "-q", FIXTURE_BRANCH)


def _daemon_command(fixture: Path, verb: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "claude_code_hooks_daemon.daemon.cli",
        "--project-root",
        str(fixture),
        verb,
    ]


def _daemon_env(source_src: Path) -> dict[str, str]:
    """The environment of a daemon that must run the code under test.

    PYTHONPATH names the source tree being judged, so the private daemon loads
    the handlers of that checkout and not whatever an installed copy holds. An
    ambient path override would move the daemon off the place the fixture's
    wrapper looks for it, so none is inherited.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(source_src)
    for ambient in (
        "CLAUDE_HOOKS_SOCKET_PATH",
        "CLAUDE_HOOKS_PID_PATH",
        "CLAUDE_HOOKS_LOG_PATH",
        *_SESSION_TEAMCHAT_VARIABLES,
    ):
        env.pop(ambient, None)
    return env


def _is_listening(socket_path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(2.0)
            probe.connect(str(socket_path))
        return True
    except OSError:
        return False


@dataclass(frozen=True)
class PrivateDaemon:
    """A daemon guarding the fixture, and how a wrapper is made to reach it."""

    socket_path: Path

    def wrapper_env(self) -> dict[str, str]:
        """The environment a production wrapper needs to reach THIS daemon.

        The wrapper run is the fixture's own, so it finds the fixture's daemon
        by the same rule a real project does. It needs only an interpreter
        (the fixture has no venv of its own) and no inherited override that
        would send it to the checkout's daemon instead, and no teamchat seat of
        the session running the suite, so each probe is judged as a no-team
        session whoever runs it.
        """
        env = dict(os.environ)
        for ambient in (
            "CLAUDE_HOOKS_SOCKET_PATH",
            "CLAUDE_HOOKS_PID_PATH",
            *_SESSION_TEAMCHAT_VARIABLES,
        ):
            env.pop(ambient, None)
        env["HOOKS_DAEMON_VENV_PATH"] = sys.prefix
        return env


@contextmanager
def private_daemon(fixture: Path, source_src: Path) -> Iterator[PrivateDaemon]:
    """Run a daemon that guards ``fixture`` and nothing else; yield where it listens.

    Stopped on the way out whether or not the body raised. ``start`` is judged
    by whether the socket answers rather than by its own exit status: on a
    loaded host its "no progress" budget can lapse while the daemon is still
    coming up, and the daemon then does come up.
    """
    env = _daemon_env(source_src)
    socket_path = _socket_path_under(env, fixture)
    try:
        started = subprocess.run(
            _daemon_command(fixture, "start"),
            capture_output=True,
            text=True,
            check=False,
            timeout=_DAEMON_CONTROL_TIMEOUT_SECONDS,
            cwd=str(fixture),
            env=env,
        )
        deadline = time.monotonic() + _DAEMON_CONTROL_TIMEOUT_SECONDS
        while not _is_listening(socket_path):
            if time.monotonic() > deadline:
                raise RuntimeError(
                    f"the private daemon never listened on {socket_path} "
                    f"(start exit {started.returncode}): "
                    f"{(started.stdout + started.stderr)[-600:]}"
                )
            time.sleep(0.5)
        yield PrivateDaemon(socket_path=socket_path)
    except BaseException as original:
        # The body's own failure is the one to report; a stop failure rides along as a note.
        problem = _stop_problem(fixture, env, socket_path)
        if problem is not None:
            original.add_note(problem)
        raise
    else:
        problem = _stop_problem(fixture, env, socket_path)
        if problem is not None:
            raise RuntimeError(problem)


def _socket_path_under(env: dict[str, str], fixture: Path) -> Path:
    """The socket ``fixture``'s daemon listens on, resolved in the environment it is given.

    ``get_socket_path`` reads the process environment, so an ambient
    ``CLAUDE_HOOKS_SOCKET_PATH`` would name the checkout's daemon here while the
    daemon, started with ``env``, listens elsewhere.
    """
    with patch.dict(os.environ, env, clear=True):
        return get_socket_path(fixture)


def _stop_problem(fixture: Path, env: dict[str, str], socket_path: Path) -> str | None:
    """Stop the fixture's daemon; the reason it is not stopped, None when it is."""
    stopped = subprocess.run(
        _daemon_command(fixture, "stop"),
        capture_output=True,
        text=True,
        check=False,
        timeout=_DAEMON_CONTROL_TIMEOUT_SECONDS,
        cwd=str(fixture),
        env=env,
    )
    if stopped.returncode != 0:
        return (
            f"stopping the private daemon exited {stopped.returncode}: "
            f"{(stopped.stdout + stopped.stderr)[-600:]}"
        )
    deadline = time.monotonic() + _STOP_SETTLE_SECONDS
    while _is_listening(socket_path):
        if time.monotonic() > deadline:
            return f"the private daemon still listens on {socket_path} after stop"
        time.sleep(0.2)
    return None
