"""A kernel watch on directories, so the link index need not stat each one per use (Plan 00652 Task 2.8).

The link index (:mod:`link_index`) proved itself current by lstat-ing every
directory it holds on every use: linear in the tree, about 340 ms over 36,000
directories. A link can only appear, vanish or move by changing the entries of
some directory, so a kernel watch (inotify) on every directory sees every such
change, and asking "did anything change" costs one non-blocking read.

The watch never guesses. :meth:`DirectoryWatch.drain` answers ``None`` (cannot
be trusted) when the kernel queue overflowed, a directory was unmounted or
renamed (the stored paths would be wrong), the mount table changed (a mount over
a watched directory raises no event), or the read failed; the caller then
falls back to the full check. :meth:`DirectoryWatch.arm` refuses a directory it
cannot watch exactly (a watch limit, a second path to the same directory).
:func:`watchable_filesystem` limits the watch to local filesystems, where the
kernel sees every change: a network or FUSE mount may change without an event.

Linux only: elsewhere :meth:`DirectoryWatch.open` returns ``None``.
"""

from __future__ import annotations

import ctypes
import logging
import os
import select
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

IN_MOVED_FROM: Final[int] = 0x40
IN_MOVED_TO: Final[int] = 0x80
IN_ATTRIB: Final[int] = 0x4
IN_CREATE: Final[int] = 0x100
IN_DELETE: Final[int] = 0x200
IN_DELETE_SELF: Final[int] = 0x400
IN_MOVE_SELF: Final[int] = 0x800
IN_UNMOUNT: Final[int] = 0x2000
IN_Q_OVERFLOW: Final[int] = 0x4000
IN_IGNORED: Final[int] = 0x8000
IN_ONLYDIR: Final[int] = 0x01000000
IN_DONT_FOLLOW: Final[int] = 0x02000000
IN_ISDIR: Final[int] = 0x40000000
_IN_NONBLOCK: Final[int] = os.O_NONBLOCK
_IN_CLOEXEC: Final[int] = os.O_CLOEXEC

#: What changes a directory's entries: an entry added, removed, or renamed in or out.
_ENTRY_EVENTS: Final[int] = IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO
#: IN_ATTRIB is watched so a directory whose own mode changed (``chmod 000``) is
#: listed again and judged exactly as the full check judges it; an attribute change
#: of an ENTRY (an event that names one) changes no entry list and is ignored.
_WATCH_MASK: Final[int] = (
    _ENTRY_EVENTS | IN_ATTRIB | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR | IN_DONT_FOLLOW
)
_HEADER: Final[struct.Struct] = struct.Struct("iIII")
_READ_SIZE: Final[int] = 65536

#: Filesystems on which the kernel reports every change made to them.
#:
#: ``overlay`` is deliberately absent. inotify on an overlay reports what is written
#: through the merged view, but not a write made straight to one of its layers
#: (an upper or lower directory), and a guarded agent can reach one: with access to
#: a container engine's socket it can mount the engine's storage directory into a
#: container and write a layer. Such a link would appear with no event, so a tree on
#: an overlay is checked directory by directory, as it was before the watch (slower,
#: never wrong). A writable project is normally a bind mount of a real filesystem,
#: which this list does cover.
LOCAL_FILESYSTEMS: Final[frozenset[str]] = frozenset(
    {
        "ext2",
        "ext3",
        "ext4",
        "xfs",
        "btrfs",
        "tmpfs",
        "ramfs",
        "f2fs",
        "zfs",
        "reiserfs",
        "jfs",
    }
)
_MOUNTINFO: Final[str] = "/proc/self/mountinfo"


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _init() -> int:
    """A new non-blocking inotify descriptor; raises ``OSError`` when the kernel refuses."""
    fd = int(_libc().inotify_init1(_IN_NONBLOCK | _IN_CLOEXEC))
    if fd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return fd


def _add_watch(fd: int, path: bytes, mask: int) -> int:
    """Watch ``path``; the watch descriptor, or ``OSError`` when the kernel refuses."""
    wd = int(_libc().inotify_add_watch(fd, path, mask))
    if wd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return wd


def _read(fd: int) -> bytes:
    return os.read(fd, _READ_SIZE)


def _rm_watch(fd: int, wd: int) -> None:
    _libc().inotify_rm_watch(fd, wd)


@dataclass(frozen=True)
class WatchEvents:
    """What happened to the watched directories since the last drain."""

    #: Directories whose entries were added, removed or renamed (absolute paths).
    changed: frozenset[str]
    #: Directories that no longer exist (or whose watch ended).
    gone: frozenset[str]


def _open_mount_table() -> int:
    """A read-only descriptor on the mount table, for :func:`_mount_table_changed`."""
    return os.open(_MOUNTINFO, os.O_RDONLY | os.O_CLOEXEC)


def _mount_table_changed(fd: int) -> bool:
    """Has the mount table changed since ``fd`` was opened.

    The kernel reports a mount or unmount to a poll on the table's descriptor as
    POLLPRI | POLLERR, and nothing else does: mounting over a watched directory
    produces no inotify event, and the watch would go on describing the covered
    directory. A poll that cannot be asked counts as a change (fail closed).
    """
    poller = select.poll()
    poller.register(fd, select.POLLPRI | select.POLLERR)
    try:
        return bool(poller.poll(0))
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a mount table that cannot be polled is treated as changed, so the full check answers",
            level=logging.DEBUG,
        )
        return True


class DirectoryWatch:
    """An inotify instance and the directories it watches, by absolute path.

    Directories are told apart by watch descriptor, never by path alone: a path
    can name a different directory by the time an event for the old one arrives.
    """

    def __init__(self, fd: int, mount_table_fd: int) -> None:
        self._fd = fd
        self._mount_table_fd = mount_table_fd
        self._paths: dict[int, str] = {}
        self._wds: dict[str, int] = {}
        self._closed = False

    @classmethod
    def open(cls) -> DirectoryWatch | None:
        """A new watch, or None where there is no inotify or the kernel refuses one.

        The mount table is opened here, before anything is armed, so a mount made
        after the first directory is watched is seen by every later drain.
        """
        if sys.platform != "linux":
            return None
        try:
            fd = _init()
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="no directory watch could start, so the link index re-checks every directory instead",
                level=logging.DEBUG,
            )
            return None
        try:
            return cls(fd, _open_mount_table())
        except OSError as exc:
            os.close(fd)
            log_and_continue(
                logger,
                exc,
                reason="a watch that cannot see mounts cannot vouch for the tree, so the index re-checks every directory instead",
                level=logging.DEBUG,
            )
            return None

    @property
    def watched_count(self) -> int:
        return len(self._paths)

    def arm(self, path: str) -> bool:
        """Watch directory ``path`` (never a link); False when it cannot be watched exactly."""
        if self._closed:
            return False
        try:
            wd = _add_watch(self._fd, os.fsencode(path), _WATCH_MASK)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a directory that cannot be watched leaves the index to re-check every directory",
                level=logging.DEBUG,
            )
            return False
        known = self._paths.get(wd)
        if known is not None and known != path:
            # One kernel watch for two paths: an event could not say which one changed.
            return False
        superseded = self._wds.get(path)
        if superseded is not None and superseded != wd:
            # The path now names another directory: the old one's watch is released.
            self._paths.pop(superseded, None)
            _rm_watch(self._fd, superseded)
        self._paths[wd] = path
        self._wds[path] = wd
        return True

    def forget(self, path: str) -> None:
        """Stop watching ``path`` (a no-op when it is not watched)."""
        wd = self._wds.pop(path, None)
        if wd is None:
            return
        self._paths.pop(wd, None)
        if not self._closed:
            _rm_watch(self._fd, wd)

    def drain(self) -> WatchEvents | None:
        """The changes since the last drain; None when they cannot be told exactly."""
        if self._closed:
            return None
        if _mount_table_changed(self._mount_table_fd):
            return None
        changed: set[str] = set()
        gone: set[str] = set()
        while True:
            try:
                data = _read(self._fd)
            except BlockingIOError:
                break
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a watch that cannot be read is not trusted, so the index re-checks every directory",
                    level=logging.DEBUG,
                )
                return None
            if not data or not self._take(data, changed, gone):
                return None
        return WatchEvents(frozenset(changed), frozenset(gone))

    def _take(self, data: bytes, changed: set[str], gone: set[str]) -> bool:
        """Sort one read's events into ``changed`` and ``gone``; False: cannot be trusted."""
        offset = 0
        while offset < len(data):
            if offset + _HEADER.size > len(data):
                return False
            wd, mask, _cookie, length = _HEADER.unpack_from(data, offset)
            offset += _HEADER.size + length
            if mask & (IN_Q_OVERFLOW | IN_UNMOUNT | IN_MOVE_SELF):
                return False
            if mask & IN_ISDIR and mask & (IN_MOVED_FROM | IN_MOVED_TO):
                # A directory moved: every path stored beneath it is now wrong.
                return False
            path = self._paths.get(wd)
            if path is None:
                continue
            if mask & (IN_DELETE_SELF | IN_IGNORED):
                # This descriptor is finished. The path is reported gone only while
                # the descriptor is still the one stored for it: an old directory's
                # delayed end must not drop what now stands at its path.
                del self._paths[wd]
                if self._wds.get(path) == wd:
                    del self._wds[path]
                    gone.add(path)
                continue
            if mask & _ENTRY_EVENTS or (mask & IN_ATTRIB and length == 0):
                changed.add(path)
        return True

    def close(self) -> None:
        """Release the kernel instance; every later drain is untrusted."""
        if self._closed:
            return
        self._closed = True
        self._paths.clear()
        self._wds.clear()
        os.close(self._fd)
        os.close(self._mount_table_fd)

    def __del__(self) -> None:
        if not getattr(self, "_closed", True):
            self.close()


def _unescape(field: str) -> str:
    """A mountinfo path with its ``\\040``-style octal escapes decoded."""
    out: list[str] = []
    index = 0
    while index < len(field):
        if field[index] == "\\" and field[index + 1 : index + 4].isdigit():
            out.append(chr(int(field[index + 1 : index + 4], 8)))
            index += 4
        else:
            out.append(field[index])
            index += 1
    return "".join(out)


def _mounts(table: str) -> list[tuple[str, str]]:
    """``(mount point, filesystem type)`` for each line of a mountinfo table."""
    mounts: list[tuple[str, str]] = []
    for line in table.splitlines():
        head, separator, tail = line.partition(" - ")
        fields = head.split()
        types = tail.split()
        if not separator or len(fields) < 5 or not types:
            continue
        mounts.append((_unescape(fields[4]), types[0]))
    return mounts


def _is_under(path: str, base: str) -> bool:
    return path == base or path.startswith(base.rstrip("/") + "/")


def watchable_filesystem(root: str, *, mountinfo: str | None = None) -> bool:
    """Is every mount at or holding ``root`` a local filesystem the kernel reports changes on."""
    if mountinfo is None:
        try:
            mountinfo = Path(_MOUNTINFO).read_text(encoding="utf-8")
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="without the mount table the filesystem is not known to be local",
                level=logging.DEBUG,
            )
            return False
    root = os.path.normpath(root)
    holding: tuple[str, str] | None = None
    for point, kind in _mounts(mountinfo):
        if _is_under(point, root) and point != root and kind not in LOCAL_FILESYSTEMS:
            return False
        if _is_under(root, point) and (holding is None or len(point) >= len(holding[0])):
            holding = (point, kind)
    return holding is not None and holding[1] in LOCAL_FILESYSTEMS
