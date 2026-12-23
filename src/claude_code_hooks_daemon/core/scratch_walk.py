"""Walk one scratch entry and record what it holds (Plan 00627 Task 1.3).

The walk reads ``lstat`` data and directory listings only. It never follows a
link, never opens a file and never leaves the entry root's device. It shares
one :class:`WalkBudget` (a deadline and an inode cap) with every other entry
of the same sweep, and any stop -- an unreadable directory, a spent budget, a
second device, an entry that vanished -- is returned as
:func:`~claude_code_hooks_daemon.utils.bounded_walk.stopped` with its reason.
An incomplete walk is never read as "nothing there" (DESIGN.md section 5.3).
"""

from __future__ import annotations

import enum
import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from claude_code_hooks_daemon.utils.bounded_walk import Bounded, finished, stopped
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs

#: ``os.scandir`` as the walker calls it: one string path in, an iterator of entries out.
ScandirFn = Callable[[str], AbstractContextManager[Iterator[os.DirEntry[str]]]]

#: The name git gives its directory, or the file pointing at it, in a checkout.
GIT_MARKER = ".git"

#: A repository's list of other object stores it borrows from (N1).
ALTERNATES_PATH = "objects/info/alternates"

#: A scratch root's own ignore file: part of the root, never an entry.
ROOT_IGNORE_FILE = ".gitignore"

_NANOSECONDS = 1_000_000_000

#: ``st_blocks`` counts 512-byte units whatever the filesystem's block size.
_BLOCK_BYTES = 512


class NodeKind(enum.Enum):
    """What one inode in an entry is, from ``lstat`` alone."""

    DIRECTORY = "directory"
    FILE = "file"
    SYMLINK = "symlink"
    SPECIAL = "special"
    #: A node that could not be ``lstat``ed: an entry root (its walk is always
    #: stopped), or a keep marker ``scratch_verdict.keep_marker_present`` could
    #: not read (read as kept).
    UNREAD = "unread"


@dataclass(frozen=True)
class Node:
    """One inode of an entry. ``path`` is relative to the scratch root, entry name first."""

    path: str
    kind: NodeKind
    size: int
    #: True only for a directory the walk listed and found with no children.
    empty: bool = False
    #: The inode's identity and last write as the walk's ``lstat`` read them, so a later
    #: removal can tell the node it judged from one that replaced or changed it (#1050).
    #: Left out of equality: two reads of the same path are the same node of the entry.
    dev: int = field(default=0, compare=False)
    ino: int = field(default=0, compare=False)
    mtime_ns: int = field(default=0, compare=False)
    #: The inode's change time: unlike ``mtime_ns`` no extracting tool can set it back.
    ctime_ns: int = field(default=0, compare=False)


@dataclass
class EntryStats:
    """What a walk found in one entry; for a stopped walk, what it found before stopping."""

    name: str
    kind: NodeKind
    root_ctime_ns: int
    directories: int = 0
    files: int = 0
    bytes: int = 0
    #: Sum of every leaf's apparent size: what git would store if the entry were filed.
    apparent_bytes: int = 0
    #: Newest mtime of any inode; an mtime after ``now`` counts as that inode's ctime.
    newest_mtime_ns: int = 0
    #: Newest ctime of any inode, as read: it moves when a write keeps the old mtime
    #: (``rsync -a``, ``cp -p``, ``tar -x``). Read only by the finished-record release.
    newest_ctime_ns: int = 0
    nodes: list[Node] = field(default_factory=list)
    special_files: tuple[str, ...] = ()
    git_markers: tuple[str, ...] = ()
    #: Where an entry that is itself a link points; never followed.
    link_target: str | None = None


#: Said by every budget stop: the CLI sweep has the larger budget that walks an entry whole.
def cli_sweep_route() -> str:
    """The budget-stop advice, naming the sweep command as this install mode spells it."""
    return (
        f"run `{daemon_cli_command_for_docs('scratch-sweep')}` "
        "(its budget is larger; --budget-seconds raises it)"
    )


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
            self.spent_reason = f"inode cap of {self._max_inodes} reached; {cli_sweep_route()}"
            return self.spent_reason
        now = self._clock()
        if now >= self._deadline:
            self.spent_reason = f"walk deadline reached; {cli_sweep_route()}"
            return self.spent_reason
        if self._entry_deadline is not None and now >= self._entry_deadline:
            share = f"{(self._entry_share or 0):.0%}"
            self._entry_reason = (
                f"entry cap of {share} of the walk deadline reached; {cli_sweep_route()}"
            )
        return self._entry_reason


def kind_of(mode: int) -> NodeKind:
    """The :class:`NodeKind` of an ``lstat`` mode."""
    if stat.S_ISDIR(mode):
        return NodeKind.DIRECTORY
    if stat.S_ISLNK(mode):
        return NodeKind.SYMLINK
    if stat.S_ISREG(mode):
        return NodeKind.FILE
    return NodeKind.SPECIAL


@dataclass
class _LinkedFile:
    """A hard-linked regular file: its link count, the names the walk met, one stat."""

    nlink: int
    names: int
    info: os.stat_result


class _Walk:
    """The state of one entry's walk."""

    def __init__(self, root: Path, now: float, budget: WalkBudget, scandir: ScandirFn) -> None:
        self._root = root
        self._now_ns = int(now * _NANOSECONDS)
        self._budget = budget
        self._scandir = scandir
        self._specials: list[str] = []
        self._markers: list[str] = []
        self._linked: dict[tuple[int, int], _LinkedFile] = {}
        self.stats = EntryStats(name="", kind=NodeKind.UNREAD, root_ctime_ns=0)

    def run(self, name: str) -> str:
        """Walk entry ``name``. Returns why the walk stopped, or "" when it finished."""
        top = self._root / name
        self.stats.name = name
        try:
            info = os.lstat(top)
        except OSError as exc:
            return f"entry {name} could not be read: {type(exc).__name__}"
        kind = kind_of(info.st_mode)
        self.stats.kind = kind
        self.stats.root_ctime_ns = info.st_ctime_ns
        device = info.st_dev
        reason = self._budget.spend()
        if reason:
            return reason
        if kind is NodeKind.SYMLINK:
            try:
                self.stats.link_target = str(top.readlink())
            except OSError as exc:
                return f"entry link {name} could not be read: {type(exc).__name__}"
        pending: list[tuple[Path, str, os.stat_result]] = [(top, name, info)]
        while pending:
            path, rel, node_info = pending.pop()
            reason = self._record(path, rel, node_info, device, pending)
            if reason:
                return reason
        return ""

    def _record(
        self,
        path: Path,
        rel: str,
        info: os.stat_result,
        device: int,
        pending: list[tuple[Path, str, os.stat_result]],
    ) -> str:
        if info.st_dev != device:
            return f"{rel} is on a second device"
        kind = kind_of(info.st_mode)
        if kind is NodeKind.FILE and info.st_nlink > 1:
            self._defer_linked(info)
        else:
            self._count_change(info)
        if path.name == GIT_MARKER:
            self._markers.append(rel)
        if kind is not NodeKind.DIRECTORY:
            self._record_leaf(rel, kind, info)
            return ""
        self.stats.directories += 1
        try:
            with self._scandir(str(path)) as listing:
                children = sorted(child.name for child in listing)
        except OSError as exc:
            return f"directory {rel} could not be listed: {type(exc).__name__}"
        self.stats.nodes.append(
            Node(
                rel,
                kind,
                0,
                empty=not children,
                dev=info.st_dev,
                ino=info.st_ino,
                mtime_ns=info.st_mtime_ns,
                ctime_ns=info.st_ctime_ns,
            )
        )
        for child in children:
            reason = self._budget.spend()
            if reason:
                return reason
            child_path = path / child
            try:
                child_info = os.lstat(child_path)
            except OSError as exc:
                return f"{rel}/{child} could not be read: {type(exc).__name__}"
            pending.append((child_path, f"{rel}/{child}", child_info))
        return ""

    def _count_change(self, info: os.stat_result) -> None:
        """Let this inode's mtime and ctime move the entry's newest-change times."""
        mtime_ns = info.st_ctime_ns if info.st_mtime_ns > self._now_ns else info.st_mtime_ns
        self.stats.newest_mtime_ns = max(self.stats.newest_mtime_ns, mtime_ns)
        self.stats.newest_ctime_ns = max(self.stats.newest_ctime_ns, info.st_ctime_ns)

    def _defer_linked(self, info: os.stat_result) -> None:
        """Hold a hard-linked file's change times back until its link count is known.

        A write through a name OUTSIDE the entry (git freshening an object of the
        repository a local ``git clone`` shares objects with) moves the inode's times
        although nobody worked in the entry; counting it would keep such an entry
        LIVE for as long as the other name is busy. When every name of the inode is
        inside the entry the write was the owner's own, so :meth:`finish` counts it.
        """
        key = (info.st_dev, info.st_ino)
        seen = self._linked.get(key)
        if seen is None:
            self._linked[key] = _LinkedFile(info.st_nlink, 1, info)
        else:
            seen.names += 1

    def _record_leaf(self, rel: str, kind: NodeKind, info: os.stat_result) -> None:
        self.stats.nodes.append(
            Node(
                rel,
                kind,
                info.st_size,
                dev=info.st_dev,
                ino=info.st_ino,
                mtime_ns=info.st_mtime_ns,
                ctime_ns=info.st_ctime_ns,
            )
        )
        # Disk use, not apparent size: a sparse file's holes take no space, and
        # counting them held the bytes cap at block over almost-empty disk (#732).
        self.stats.bytes += info.st_blocks * _BLOCK_BYTES
        self.stats.apparent_bytes += info.st_size
        if kind is NodeKind.SPECIAL:
            self._specials.append(rel)
        else:
            self.stats.files += 1

    def finish(self) -> EntryStats:
        """The stats, with the lists that need the whole walk filled in."""
        for linked in self._linked.values():
            if linked.names >= linked.nlink:
                self._count_change(linked.info)
        self.stats.special_files = tuple(sorted(self._specials))
        self.stats.git_markers = tuple(sorted(self._markers))
        self.stats.nodes.sort(key=lambda node: node.path)
        return self.stats


def walk_entry(
    root: Path,
    name: str,
    *,
    now: float,
    budget: WalkBudget,
    scandir: ScandirFn = os.scandir,
) -> Bounded[EntryStats]:
    """Walk entry ``name`` of scratch root ``root``, charging ``budget``.

    ``now`` is the wall clock in seconds, for spotting an mtime in the future.
    An entry root that could not be read has kind :attr:`NodeKind.UNREAD`.
    """
    walk = _Walk(root, now, budget, scandir)
    reason = walk.run(name)
    stats = walk.finish()
    return stopped(stats, reason) if reason else finished(stats)


def list_entries(root: Path, *, scandir: ScandirFn = os.scandir) -> Bounded[tuple[str, ...]]:
    """The entries of scratch root ``root``, sorted, without the root's own ignore file."""
    try:
        with scandir(str(root)) as listing:
            names = sorted(child.name for child in listing if child.name != ROOT_IGNORE_FILE)
    except OSError as exc:
        return stopped((), f"scratch root {root} could not be listed: {type(exc).__name__}")
    return finished(tuple(names))


__all__ = [
    "GIT_MARKER",
    "ROOT_IGNORE_FILE",
    "EntryStats",
    "Node",
    "NodeKind",
    "ScandirFn",
    "WalkBudget",
    "cli_sweep_route",
    "kind_of",
    "list_entries",
    "walk_entry",
]
