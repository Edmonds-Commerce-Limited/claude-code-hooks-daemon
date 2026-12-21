"""The daemon runtime files a self-install worktree may lose on removal (GitHub #1006).

Owner rule Q44: the daemon's runtime files in a worktree are regenerable and should never
exist; #1020 stops a worktree from making new ones. The coordinator's ruling B names
which ones count, directly under ``untracked/`` of a worktree of the daemon's own
repository: venvs (``venv-*``), locks, sockets, pid files, the interpreter and exec-bit
caches, ``bin/`` and ``docs-qa/``. The list widens only on evidence, one named entry at
a time: an unnamed store (a spend ledger, a repair note) may be the only copy of
something.

An entry is still kept, whatever its name, when it is a symlink, when it is a directory
holding a git repository anywhere beneath it (its commits may exist nowhere else), when
it is a socket a process still listens on, or when anything about it cannot be read.
"""

from __future__ import annotations

import logging
import os
import socket
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.daemon.install_layout import is_self_install_mode
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

_UNTRACKED: Final[str] = "untracked"
#: An entry directly under ``untracked/`` splits into exactly these many path parts.
_DIRECT_CHILD_PARTS: Final[int] = 2
#: Directory names directly under ``untracked/`` (ruling B).
_RUNTIME_DIRS: Final[tuple[str, ...]] = ("venv-*", "bin", "docs-qa")
#: File names directly under ``untracked/`` (ruling B).
_RUNTIME_FILES: Final[tuple[str, ...]] = (
    "*.lock",
    "*.pid",
    "*.sock",
    ".python-cmd-cache",
    ".exec-bit-checked",
)
_SOCKET_GLOB: Final[str] = "*.sock"
#: The kernel's table of bound Unix sockets, one per line, the path last (Linux).
_UNIX_SOCKET_TABLE: Path = Path("/proc/net/unix")
#: Its columns before the path: Num RefCount Protocol Flags Type St Inode.
_TABLE_PATH_COLUMN: Final[int] = 7
#: How long a listening daemon the table cannot see has to accept the fallback probe.
_SOCKET_PROBE_SECONDS: Final[float] = 0.5
_GIT_NAME: Final[str] = ".git"


def is_daemon_runtime(worktree: Path, entry: str) -> bool:
    """Whether ``entry`` (as ``git ls-files --directory`` lists it) is a named runtime file.

    ``entry`` is relative to ``worktree``; a directory ends in ``/``.
    """
    parts = entry.rstrip("/").split("/")
    if len(parts) != _DIRECT_CHILD_PARTS or parts[0] != _UNTRACKED:
        return False
    name = parts[1]
    is_dir = entry.endswith("/")
    if not any(fnmatchcase(name, p) for p in (_RUNTIME_DIRS if is_dir else _RUNTIME_FILES)):
        return False
    if not is_self_install_mode(worktree):
        return False
    target = worktree / _UNTRACKED / name
    if target.is_symlink():
        return False
    if is_dir:
        return target.is_dir() and not _holds_repository(target)
    if fnmatchcase(name, _SOCKET_GLOB):
        return not _listened_on(target)
    return target.is_file()


def _holds_repository(root: Path) -> bool:
    """Whether a ``.git`` file or directory lies anywhere beneath ``root``.

    Links are not followed. A tree that cannot be fully read counts as holding one.
    """
    unreadable: list[OSError] = []
    for _dir, dirs, files in os.walk(root, onerror=unreadable.append):
        if _GIT_NAME in dirs or _GIT_NAME in files:
            return True
    if unreadable:
        log_and_continue(
            logger,
            unreadable[0],
            reason=f"worktree_daemon_runtime: {root} could not be fully read, so it is kept",
        )
        return True
    return False


def _listened_on(path: Path) -> bool:
    """Whether a process still holds the socket at ``path``.

    The kernel's table of bound Unix sockets answers first, with no connection: a
    connection reaches a live daemon as an empty request it logs a warning about. A
    miss there proves nothing (the table shows only this network namespace, and only
    the spelling the path was bound by), so a miss falls back to connecting, where
    only a refused connection proves nobody listens and every other answer is live.
    """
    if _in_socket_table(path):
        return True
    return _accepts_connection(path)


def _in_socket_table(path: Path) -> bool:
    try:
        table = _UNIX_SOCKET_TABLE.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: no socket table, so {path} is probed",
            level=logging.DEBUG,
        )
        return False
    spellings = {str(path), os.path.realpath(path)}
    rows = (line.split(maxsplit=_TABLE_PATH_COLUMN) for line in table.splitlines()[1:])
    return any(len(row) > _TABLE_PATH_COLUMN and row[-1] in spellings for row in rows)


def _accepts_connection(path: Path) -> bool:
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(_SOCKET_PROBE_SECONDS)
    try:
        probe.connect(str(path))
    except ConnectionRefusedError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: nothing listens on {path}, so it is stale",
            level=logging.DEBUG,
        )
        return False
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {path} could not be probed, so it is kept",
        )
        return True
    finally:
        probe.close()
    return True
