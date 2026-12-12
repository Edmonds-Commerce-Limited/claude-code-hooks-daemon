"""The project link index: where a computed ``cd`` could meet a link, without a walk per call.

Plan 00623. A move bash computes (``cd "$D"``, ``cd -``, ``cd ~/x``) may land in
any project directory, so the secret guard judges a relative word read after it
from every directory holding a link and every directory link. Finding those by
walking the project on each call needed a cap (512 directories), and past the
cap the walk could not finish, so ordinary commands were denied in most real
repositories. The index finds them once, off the hot path, and is then CHECKED
rather than rebuilt.

Trust:

- **Memory only.** The index is held by the daemon process and never written
  to disk. Any file the daemon could keep in the project is one an agent can
  write, and a forged index that left out a directory would hide its link.
- **Verified before every use.** :meth:`LinkIndex.verify` lstats every stored
  directory and compares ``(st_dev, st_ino, st_ctime_ns)``. ctime, not mtime:
  ``touch -d`` resets mtime, and nothing unprivileged sets ctime. Adding,
  removing or renaming an entry changes the ctime of the directory holding it,
  so a changed directory is listed again, as is a new one under it. A
  directory listed within :data:`RACY_SECONDS` of its ctime is listed again
  every time, because a change in the same clock tick leaves ctime unchanged.
- **A warm index is proved current by a directory watch** (Plan 00652 Task 2.8,
  :mod:`link_watch`). Stat-ing every directory per use was linear in the tree
  (about 340 ms over 36,000 directories). A link can only appear, vanish or
  move by changing the entries of some directory, and the kernel reports each
  such change on a watched directory, synchronously with the syscall: the next
  verification drains the events, re-lists exactly the directories named, arms
  and lists any new ones, and so costs time in the changes, not the tree. Each
  directory is watched BEFORE it is listed, so no change falls between the two.
  The watch is used only where it can be exact: a local filesystem (not an
  overlay, whose layers can be written without an event), every directory armed
  and stat-ed before and after arming, none unlistable. Directories are told
  apart by inode and watch descriptor, never by path alone: a directory
  replaced at the same name while the old one is held open (which delays the old
  one's end event) is listed afresh, and the old one's late end never drops the
  new one. A mount over a watched directory raises no event, so every drain
  first polls the mount table. A queue overflow, a directory renamed or
  unmounted, the root replaced, a mount table change, a read error or more
  changed directories than :data:`VERIFY_RELIST_CAP` (new ones included) drops
  the watch and the call falls back to the full check above (still correct,
  just slow) while a background rebuild re-arms it.
  Chosen over a git-index approach, which cannot see ignored or untracked
  trees (where seeded links live), and over directory mtimes, which still need
  a stat per directory to read.
- **Link kinds are never stored.** Each link is stat-ed again on every
  verification: its target can change with no change to the directory
  holding it.
- **Fail closed.** A tree past :data:`BUILD_DIRECTORY_CAP` (overflowed), a
  verification past :data:`VERIFY_RELIST_CAP` re-listings (stale) or
  :data:`VERIFY_DEADLINE_SECONDS` (deadline), a root that cannot be stat-ed
  (unreadable), a stored entry that breaks the index's own invariants
  (corrupt), or a link whose target cannot be told: each returns a stopped
  :class:`~claude_code_hooks_daemon.utils.bounded_walk.Bounded`, which every
  caller denies. A directory that cannot be listed is reported as holding a
  link, and stops the result too: what lies under it is unknown (unlisted).
"""

from __future__ import annotations

import errno
import logging
import os
import stat
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.bounded_walk import Bounded, finished, stopped
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.link_watch import (
    DirectoryWatch,
    WatchEvents,
    watchable_filesystem,
)

logger = logging.getLogger(__name__)

#: A project with more directories than this is not indexed (overflowed: callers deny).
BUILD_DIRECTORY_CAP: Final[int] = 200_000
#: A build that takes longer than this is abandoned (overflowed).
BUILD_DEADLINE_SECONDS: Final[float] = 60.0
#: One verification lists at most this many changed or new directories again (stale past it).
VERIFY_RELIST_CAP: Final[int] = 4096
#: One verification gives up after this long (deadline).
VERIFY_DEADLINE_SECONDS: Final[float] = 2.0
#: A directory whose ctime is this close to when it was listed is listed again.
RACY_SECONDS: Final[float] = 3.0
#: A build that failed or overflowed is not retried for this long.
RETRY_AFTER_SECONDS: Final[float] = 30.0
#: How many projects' indexes the daemon holds.
MAX_INDEXES: Final[int] = 4

_NANOSECONDS: Final[int] = 1_000_000_000

_OVERFLOWED: Final[str] = "the project link index overflowed its directory cap"
_STALE: Final[str] = "the project link index is stale: too many directories changed to re-list"
_DEADLINE: Final[str] = "the project link index could not be verified before its deadline"
_UNREADABLE: Final[str] = "the project link index is unreadable: the project root cannot be stat-ed"
_CORRUPT: Final[str] = "the project link index is corrupt"
_UNCLASSIFIED: Final[str] = "the project link index holds a link whose target cannot be told"
_UNLISTED: Final[str] = "the project link index holds a directory that cannot be listed"

_Identity = tuple[int, int, int]


class _Applied(Enum):
    """How applying the watch events to the stored listings ended."""

    DONE = "done"
    LOST = "lost"
    DEADLINE = "deadline"
    OVERFLOW = "overflow"


@dataclass
class _Budget:
    """What one watched verification may still spend listing directories."""

    deadline: float
    relisted: int = 0

    def spend(self) -> _Applied:
        """Count one directory listed; the reason to stop (LOST: too many, DEADLINE) or DONE."""
        if time.monotonic() > self.deadline:
            return _Applied.DEADLINE
        self.relisted += 1
        return _Applied.LOST if self.relisted > VERIFY_RELIST_CAP else _Applied.DONE


@dataclass(frozen=True)
class _Listing:
    """One directory as last listed."""

    identity: _Identity | None
    listed_at_ns: int
    #: Subdirectories (not links; ``.git`` included, bash can move into it), as absolute paths.
    children: tuple[str, ...]
    #: Link entries, as absolute paths.
    links: tuple[str, ...]
    #: The directory could not be listed: it is judged as holding a link.
    unlistable: bool = False


@dataclass(frozen=True)
class LinkScanResult:
    """Every directory holding a link (or unlistable), and every link leading to a directory."""

    holding: tuple[str, ...]
    directory_links: tuple[str, ...]
    #: Every link entry of every listed directory, of any kind, as listed this verification.
    links: tuple[str, ...] = ()


def _identity(stat: os.stat_result) -> _Identity:
    return (stat.st_dev, stat.st_ino, stat.st_ctime_ns)


def _list(path: str, stat: os.stat_result | None) -> _Listing:
    """List ``path`` now; ``stat`` is its lstat taken BEFORE the listing (None: none could be taken)."""
    children: list[str] = []
    links: list[str] = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.is_symlink():
                    links.append(entry.path)
                elif _may_be_directory(entry):
                    children.append(entry.path)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a directory the link index cannot list may hold a link, so it is judged as one that does (fail closed)",
            level=logging.DEBUG,
        )
        return _Listing(None, time.time_ns(), (), (), unlistable=True)
    identity = None if stat is None else _identity(stat)
    return _Listing(identity, time.time_ns(), tuple(children), tuple(links))


def _may_be_directory(entry: os.DirEntry[str]) -> bool:
    """Is non-link ``entry`` a directory: True when that cannot be told, so it is listed."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an entry the link index cannot classify may be a directory, so it is listed (fail closed)",
            level=logging.DEBUG,
        )
        return True


def _lstat(path: str) -> os.stat_result | OSError:
    """``path``'s lstat, or the error that refused it (the caller re-lists, failing closed)."""
    try:
        return os.lstat(path)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a directory the link index cannot stat is listed again (fail closed)",
            level=logging.DEBUG,
        )
        return exc


def arm_checked(watch: DirectoryWatch, path: str) -> os.stat_result | None:
    """Watch directory ``path`` and return its stat, taken before it is listed.

    None unless the watch provably sits on the directory the stat describes: the path
    is stat-ed before and after it is armed and must name the same ``(st_dev, st_ino)``
    both times, so a directory swapped in between is never listed under another's watch.
    """
    before = _lstat(path)
    if not isinstance(before, os.stat_result) or not watch.arm(path):
        return None
    after = _lstat(path)
    if not isinstance(after, os.stat_result):
        return None
    if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
        return None
    return after


class _LinkKind(Enum):
    DIRECTORY = "directory"
    OTHER = "other"
    UNKNOWN = "unknown"


def _link_kind(link: str) -> _LinkKind:
    """Does ``link`` lead to a directory; UNKNOWN when that cannot be told."""
    try:
        return _LinkKind.DIRECTORY if stat.S_ISDIR(Path(link).stat().st_mode) else _LinkKind.OTHER
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOENT, errno.ENOTDIR):
            # A loop or a dangling link leads nowhere a `cd` can land.
            return _LinkKind.OTHER
        log_and_continue(
            logger,
            exc,
            reason="a link whose target cannot be stat-ed may lead to a directory (fail closed)",
            level=logging.DEBUG,
        )
        return _LinkKind.UNKNOWN


class LinkIndex:
    """One project's directories and links, checked against the filesystem on each use."""

    def __init__(
        self,
        root: str,
        listings: dict[str, _Listing],
        *,
        overflowed: bool,
        watch: DirectoryWatch | None = None,
    ) -> None:
        self.root = root
        self._listings = listings
        self._overflowed = overflowed
        self._released: str | None = None
        self._lock = threading.Lock()
        self._watch = watch
        self._watch_lost = False
        #: Paths of the listings that hold a link (or cannot be listed), in the order found.
        self._holding: dict[str, None] = {
            path: None for path, listing in listings.items() if _holds(listing)
        }

    @property
    def watching(self) -> bool:
        """Is a directory watch proving this index current (the warm path)?"""
        return self._watch is not None

    def take_watch_lost(self) -> bool:
        """True once after an armed watch had to be given up (a rebuild re-arms it)."""
        with self._lock:
            lost, self._watch_lost = self._watch_lost, False
            return lost

    def close(self) -> None:
        """Give up the directory watch (the index is being replaced or evicted)."""
        with self._lock:
            self._drop_watch()

    def _drop_watch(self) -> None:
        if self._watch is not None:
            self._watch.close()
            self._watch = None

    def _lose_watch(self) -> None:
        """Give up a watch that can no longer vouch for the listings; a rebuild is asked for."""
        if self._watch is not None:
            self._drop_watch()
            self._watch_lost = True

    @property
    def overflowed(self) -> bool:
        return self._overflowed

    def directory_count_for_tests(self) -> int:
        """How many directory listings the index holds (tests only)."""
        with self._lock:
            return len(self._listings)

    def release(self, reason: str) -> None:
        """Drop the listings while a rebuild replaces this index; each verify reports ``reason``.

        Plan 00648 Task 2.5: a stale or corrupt index can never verify again, and
        holding its listings beside the new build doubled the index's peak memory.
        """
        with self._lock:
            self._listings = {}
            self._holding = {}
            self._released = reason
            self._drop_watch()

    def verify(self) -> Bounded[LinkScanResult]:
        """What the project holds NOW, or a stopped result naming why that cannot be told."""
        empty = LinkScanResult((), ())
        if self._overflowed:
            return stopped(empty, _OVERFLOWED)
        with self._lock:
            if self._released is not None:
                return stopped(empty, self._released)
            if self._watch is not None:
                answered = self._verify_watched(empty)
                if answered is not None:
                    return answered
            return self._verify_locked(empty)

    def _overflow(self, empty: LinkScanResult) -> Bounded[LinkScanResult]:
        self._overflowed = True
        self._listings = {}
        self._holding = {}
        self._drop_watch()
        return stopped(empty, _OVERFLOWED)

    def _verify_watched(self, empty: LinkScanResult) -> Bounded[LinkScanResult] | None:
        """The result from the watch events; None when the full check must answer instead."""
        deadline = time.monotonic() + VERIFY_DEADLINE_SECONDS
        found = _lstat(self.root)
        if isinstance(found, OSError):
            return stopped(empty, _UNREADABLE)
        if len(self._listings) > BUILD_DIRECTORY_CAP:
            return self._overflow(empty)
        if time.monotonic() > deadline:
            return stopped(empty, _DEADLINE)
        top = self._listings.get(self.root)
        if top is None or top.identity is None or top.identity[:2] != (found.st_dev, found.st_ino):
            self._lose_watch()
            return None
        events = None if self._watch is None else self._watch.drain()
        if events is None:
            self._lose_watch()
            return None
        applied = self._apply(events, deadline)
        if applied is _Applied.OVERFLOW:
            return self._overflow(empty)
        if applied is _Applied.LOST or self.root not in self._listings:
            self._lose_watch()
            return None
        if applied is _Applied.DEADLINE:
            # Events were taken but not all applied: the watch can no longer vouch.
            self._lose_watch()
            return stopped(empty, _DEADLINE)
        return self._result_from_listings(empty, deadline)

    def _result_from_listings(
        self, empty: LinkScanResult, deadline: float
    ) -> Bounded[LinkScanResult]:
        holding = tuple(self._holding)
        directory_links: list[str] = []
        links: list[str] = []
        unclassified = False
        for path in holding:
            if time.monotonic() > deadline:
                return stopped(empty, _DEADLINE)
            for link in self._listings[path].links:
                links.append(link)
                kind = _link_kind(link)
                if kind is _LinkKind.UNKNOWN:
                    unclassified = True
                elif kind is _LinkKind.DIRECTORY:
                    directory_links.append(link)
        result = LinkScanResult(holding, tuple(directory_links), tuple(links))
        return stopped(result, _UNCLASSIFIED) if unclassified else finished(result)

    def _store(self, path: str, listing: _Listing) -> None:
        self._listings[path] = listing
        if _holds(listing):
            self._holding[path] = None
        else:
            self._holding.pop(path, None)

    def _drop_subtree(self, path: str) -> None:
        """Forget ``path`` and every listing beneath it, and stop watching them."""
        pending = [path]
        while pending:
            current = pending.pop()
            listing = self._listings.pop(current, None)
            self._holding.pop(current, None)
            if self._watch is not None:
                self._watch.forget(current)
            if listing is not None:
                pending.extend(listing.children)

    def _apply(self, events: WatchEvents, deadline: float) -> _Applied:
        """Bring the listings up to date with ``events``."""
        for path in sorted(events.gone, key=lambda p: p.count("/")):
            if self._parent_still_lists(path) and _parent_of(path) not in events.changed:
                # A directory ended but nothing said its parent changed: not understood.
                return _Applied.LOST
            self._drop_subtree(path)
        budget = _Budget(deadline)
        for path in sorted(events.changed, key=lambda p: p.count("/")):
            if path not in self._listings:
                continue
            spent = budget.spend()
            if spent is not _Applied.DONE:
                return spent
            applied = self._refresh(path, budget)
            if applied is not _Applied.DONE:
                return applied
        return _Applied.DONE

    def _parent_still_lists(self, path: str) -> bool:
        parent = self._listings.get(_parent_of(path))
        return parent is not None and path in parent.children

    def _arm_and_stat(self, path: str) -> os.stat_result | None:
        """Watch directory ``path`` and stat it; None unless the watch is on that very directory."""
        if self._watch is None:
            return None
        return arm_checked(self._watch, path)

    def _refresh(self, path: str, budget: _Budget) -> _Applied:
        """List ``path`` again, and arm and list every directory new under it."""
        found = _lstat(path)
        if not isinstance(found, os.stat_result):
            if path == self.root:
                return _Applied.LOST
            # Gone: its parent reported the removal and lists without it.
            self._drop_subtree(path)
            return _Applied.DONE
        previous = self._listings[path]
        listing = _list(path, found)
        if listing.unlistable:
            return _Applied.LOST
        self._store(path, listing)
        for child in previous.children:
            if child not in listing.children:
                self._drop_subtree(child)
        pending: list[str] = []
        for child in listing.children:
            if child not in self._listings:
                pending.append(child)
            elif not self._still_the_watched_directory(child):
                # The name now holds another directory (the old one may be held open, which
                # delays its end): the old listing and watch are dropped, the new one is read.
                self._drop_subtree(child)
                pending.append(child)
        while pending:
            spent = budget.spend()
            if spent is not _Applied.DONE:
                return spent
            child = pending.pop()
            seen = self._arm_and_stat(child)
            if seen is None:
                return _Applied.LOST
            fresh = _list(child, seen)
            if fresh.unlistable:
                return _Applied.LOST
            self._store(child, fresh)
            if len(self._listings) > BUILD_DIRECTORY_CAP:
                return _Applied.OVERFLOW
            pending.extend(fresh.children)
        return _Applied.DONE

    def _still_the_watched_directory(self, path: str) -> bool:
        """Is ``path`` the very directory its stored listing (and watch) describe."""
        stored = self._listings[path]
        found = _lstat(path)
        if stored.identity is None or not isinstance(found, os.stat_result):
            return False
        return stored.identity[:2] == (found.st_dev, found.st_ino)

    def _verify_locked(self, empty: LinkScanResult) -> Bounded[LinkScanResult]:
        deadline = time.monotonic() + VERIFY_DEADLINE_SECONDS
        racy_ns = int(RACY_SECONDS * _NANOSECONDS)
        if isinstance(_lstat(self.root), OSError):
            return stopped(empty, _UNREADABLE)
        holding: list[str] = []
        directory_links: list[str] = []
        links: list[str] = []
        unclassified = False
        unlisted = False
        relisted = 0
        seen: dict[str, _Listing] = {}
        queue: deque[str] = deque([self.root])
        while queue:
            if time.monotonic() > deadline:
                return stopped(empty, _DEADLINE)
            path = queue.popleft()
            stored = self._listings.get(path)
            if stored is not None and not _well_formed(path, stored):
                return stopped(empty, _CORRUPT)
            found = _lstat(path)
            now = found if isinstance(found, os.stat_result) else None
            if now is None and stored is not None and not os.path.lexists(path):
                # Gone since it was listed: a removal adds no link.
                continue
            current = stored
            if (
                current is None
                or current.unlistable
                or now is None
                or current.identity != _identity(now)
                or now.st_ctime_ns + racy_ns >= current.listed_at_ns
            ):
                relisted += 1
                if relisted > VERIFY_RELIST_CAP:
                    return stopped(empty, _STALE)
                current = _list(path, now)
            seen[path] = current
            if len(seen) > BUILD_DIRECTORY_CAP:
                return self._overflow(empty)
            if current.unlistable or current.links:
                holding.append(path)
            # What lies under a directory that cannot be listed is unknown, and bash
            # can still move through it (Plan 00623 review): the result is stopped.
            unlisted = unlisted or current.unlistable
            links.extend(current.links)
            for link in current.links:
                kind = _link_kind(link)
                if kind is _LinkKind.UNKNOWN:
                    unclassified = True
                elif kind is _LinkKind.DIRECTORY:
                    directory_links.append(link)
            queue.extend(current.children)
        self._listings = seen
        self._holding = dict.fromkeys(holding)
        result = LinkScanResult(tuple(holding), tuple(directory_links), tuple(links))
        if unlisted:
            return stopped(result, _UNLISTED)
        return stopped(result, _UNCLASSIFIED) if unclassified else finished(result)

    def age_for_tests(self, *, seconds: float) -> None:
        """Pretend every directory was listed ``seconds`` later than its ctime (tests only)."""
        shift = int(seconds * _NANOSECONDS)
        self._listings = {
            path: _Listing(
                listing.identity,
                listing.listed_at_ns + shift,
                listing.children,
                listing.links,
                listing.unlistable,
            )
            for path, listing in self._listings.items()
        }

    def corrupt_for_tests(self) -> None:
        """Store a child outside its parent (tests only); the full check must find it."""
        self._drop_watch()
        listing = self._listings[self.root]
        self._listings[self.root] = _Listing(
            listing.identity,
            listing.listed_at_ns,
            (*listing.children, "/elsewhere"),
            listing.links,
            listing.unlistable,
        )


def _parent_of(path: str) -> str:
    return str(Path(path).parent)


def _holds(listing: _Listing) -> bool:
    """Does ``listing`` count as a directory holding a link."""
    return listing.unlistable or bool(listing.links)


def _well_formed(path: str, listing: _Listing) -> bool:
    """Does ``listing`` keep the index's invariants: every entry directly under ``path``."""
    prefix = path.rstrip("/") + "/"
    return all(
        entry.startswith(prefix) and "/" not in entry[len(prefix) :]
        for entry in (*listing.children, *listing.links)
    )


def build_link_index(root: str) -> LinkIndex:
    """List every directory under ``root``, ``.git`` included, not following links."""
    root = os.path.normpath(root)
    deadline = time.monotonic() + BUILD_DEADLINE_SECONDS
    listings: dict[str, _Listing] = {}
    queue: deque[str] = deque([root])
    watch = DirectoryWatch.open() if watchable_filesystem(root) else None
    while queue:
        if len(listings) >= BUILD_DIRECTORY_CAP or time.monotonic() > deadline:
            if watch is not None:
                watch.close()
            return LinkIndex(root, {}, overflowed=True)
        path = queue.popleft()
        # Watched BEFORE it is listed: a change after the listing is then an event.
        found: os.stat_result | OSError | None = None
        if watch is not None:
            found = arm_checked(watch, path)
            if found is None:
                watch.close()
                watch = None
        if found is None:
            found = _lstat(path)
        listing = _list(path, found if isinstance(found, os.stat_result) else None)
        if listing.unlistable and watch is not None:
            watch.close()
            watch = None
        listings[path] = listing
        queue.extend(listing.children)
    return LinkIndex(root, listings, overflowed=False, watch=watch)


# ── Cache, built in the background ──────────────────────────────────────────

#: The name of the thread that builds an index in the background.
BUILD_THREAD_NAME: Final[str] = "link-index-build"

_lock = threading.Lock()
_indexes: OrderedDict[str, LinkIndex] = OrderedDict()
_building: dict[str, threading.Thread] = {}
_retry_after: dict[str, float] = {}


def link_scan_for(root: str) -> Bounded[LinkScanResult] | None:
    """The verified scan of ``root``'s index; None while there is none (a build is started)."""
    key = os.path.normpath(root)
    with _lock:
        held = _indexes.get(key)
        if held is not None:
            _indexes.move_to_end(key)
    if held is None:
        _start_build(key)
        return None
    result = held.verify()
    if held.take_watch_lost():
        _start_build(key)
    if not result.complete and result.reason in (_OVERFLOWED, _STALE, _DEADLINE, _CORRUPT):
        if result.reason in (_STALE, _CORRUPT):
            # Neither recovers on a later verify; a deadline miss may, so it keeps its listings.
            held.release(result.reason)
        _start_build(key)
    return result


def prewarm(root: str) -> None:
    """Start building ``root``'s index now; never waits for it."""
    key = os.path.normpath(root)
    with _lock:
        held = key in _indexes
    if not held:
        _start_build(key)


def _start_build(key: str) -> None:
    now = time.monotonic()
    with _lock:
        if key in _building or now < _retry_after.get(key, 0.0):
            return
        thread = threading.Thread(
            target=_build_and_remember, args=(key,), name=BUILD_THREAD_NAME, daemon=True
        )
        _building[key] = thread
    thread.start()


def _build_and_remember(key: str) -> None:
    try:
        built = build_link_index(key)
        replaced: list[LinkIndex] = []
        with _lock:
            previous = _indexes.get(key)
            if previous is not None:
                replaced.append(previous)
            _indexes[key] = built
            _indexes.move_to_end(key)
            while len(_indexes) > MAX_INDEXES:
                replaced.append(_indexes.popitem(last=False)[1])
            if built.overflowed:
                _retry_after[key] = time.monotonic() + RETRY_AFTER_SECONDS
        for old in replaced:
            old.close()
    except Exception as exc:
        # A thread's uncaught exception goes to stderr, which nothing reads.
        logger.warning("link index for %s could not be built: %s", key, type(exc).__name__)
        with _lock:
            _retry_after[key] = time.monotonic() + RETRY_AFTER_SECONDS
    finally:
        with _lock:
            _building.pop(key, None)


def wait_for_link_index(timeout: float) -> None:
    """Block until the builds in flight finish; for tests and the comparison harness."""
    with _lock:
        threads = list(_building.values())
    for thread in threads:
        thread.join(timeout=timeout)


def reset_link_indexes() -> None:
    """Forget every index (tests)."""
    wait_for_link_index(timeout=BUILD_DEADLINE_SECONDS)
    with _lock:
        dropped = list(_indexes.values())
        _indexes.clear()
        _retry_after.clear()
    for index in dropped:
        index.close()
