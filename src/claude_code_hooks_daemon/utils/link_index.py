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
- **A part answers for itself.** :meth:`LinkIndex.verify_beneath` checks only the folders
  asked for (GitHub #1001): what lies below a folder is told by it and its own folders, so
  the rest of the project need not be read.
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
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.bounded_walk import Bounded, finished, stopped
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.request_memo import request_memoised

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

#: The stops that are only time or size (GitHub #958). The rest say something is unknown
#: about the tree itself.
BUDGET_STOP_REASONS: Final[frozenset[str]] = frozenset({_OVERFLOWED, _STALE, _DEADLINE})

_Identity = tuple[int, int, int]


@dataclass(frozen=True)
class _Listing:
    """One directory as last listed.

    Its shape (every entry directly under ``directory``) is checked once, here, and
    kept in ``well_formed``: a listing is immutable, so a verify reads the answer
    rather than re-checking every entry of every directory (GitHub #1001).
    """

    #: The directory listed, in the index's spelling: the key it must be stored under.
    directory: str
    identity: _Identity | None
    listed_at_ns: int
    #: Subdirectories (not links; ``.git`` included, bash can move into it), as absolute paths.
    children: tuple[str, ...]
    #: Link entries, as absolute paths.
    links: tuple[str, ...]
    #: The directory could not be listed: it is judged as holding a link.
    unlistable: bool = False
    well_formed: bool = field(init=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "well_formed", _well_formed(self.directory, (*self.children, *self.links))
        )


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
    except (FileNotFoundError, NotADirectoryError) as exc:
        # GitHub #994: removed (or replaced by a file) since it was queued. It holds no
        # link and no `cd` lands in it, so it is listed as empty, never as unknown.
        log_and_continue(
            logger,
            exc,
            reason="a directory removed while the link index listed it holds no link",
            level=logging.DEBUG,
        )
        return _Listing(path, None, time.time_ns(), (), ())
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a directory the link index cannot list may hold a link, so it is judged as one that does (fail closed)",
            level=logging.DEBUG,
        )
        return _Listing(path, None, time.time_ns(), (), (), unlistable=True)
    identity = None if stat is None else _identity(stat)
    return _Listing(path, identity, time.time_ns(), tuple(children), tuple(links))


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

    def __init__(self, root: str, listings: dict[str, _Listing], *, overflowed: bool) -> None:
        self.root = root
        self._listings = listings
        self._overflowed = overflowed
        self._released: str | None = None
        self._lock = threading.Lock()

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
            self._released = reason

    def verify(self) -> Bounded[LinkScanResult]:
        """What the project holds NOW, or a stopped result naming why that cannot be told."""
        empty = LinkScanResult((), ())
        if self._overflowed:
            return stopped(empty, _OVERFLOWED)
        with self._lock:
            if self._released is not None:
                return stopped(empty, self._released)
            return self._verify_locked(empty)

    def verify_beneath(self, folders: tuple[str, ...]) -> Bounded[LinkScanResult]:
        """What ``folders`` hold NOW, read without the rest of the project.

        Each is a real directory of the project: no part of its path is a link.
        """
        empty = LinkScanResult((), ())
        if self._overflowed:
            return stopped(empty, _OVERFLOWED)
        with self._lock:
            if self._released is not None:
                return stopped(empty, self._released)
            return self._verify_locked(empty, folders)

    def _forget(self, paths: Iterable[str]) -> None:
        """Drop the listings of ``paths`` and of everything stored below them."""
        gone = list(paths)
        while gone:
            listing = self._listings.pop(gone.pop(), None)
            if listing is not None and listing.well_formed:
                gone.extend(listing.children)

    def _verify_locked(
        self, empty: LinkScanResult, folders: tuple[str, ...] | None = None
    ) -> Bounded[LinkScanResult]:
        deadline = time.monotonic() + VERIFY_DEADLINE_SECONDS
        racy_ns = int(RACY_SECONDS * _NANOSECONDS)
        if isinstance(_lstat(self.root), OSError):
            return stopped(empty, _UNREADABLE)
        holding: list[str] = []
        directory_links: list[str] = []
        links: list[str] = []
        unclassified = False
        unlisted: str | None = None
        relisted = 0
        seen: dict[str, _Listing] = {}
        queue: deque[str] = deque([self.root] if folders is None else folders)
        vanished: list[str] = []
        # Bound once: this loop runs once per directory of the project (GitHub #1001).
        monotonic = time.monotonic
        stored_listing = self._listings.get
        next_path = queue.popleft
        lstat = os.lstat
        directory_cap = BUILD_DIRECTORY_CAP
        while queue:
            if monotonic() > deadline:
                return stopped(empty, _DEADLINE)
            path = next_path()
            stored = stored_listing(path)
            if stored is not None and (stored.directory != path or not stored.well_formed):
                return stopped(empty, _CORRUPT)
            now: os.stat_result | None
            try:
                now = lstat(path)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a directory the link index cannot stat is listed again (fail closed)",
                    level=logging.DEBUG,
                )
                now = None
            if now is None and stored is not None and not os.path.lexists(path):
                # Gone since it was listed: a removal adds no link.
                vanished.append(path)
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
                if stored is not None:
                    vanished.extend(set(stored.children).difference(current.children))
            seen[path] = current
            if len(seen) > directory_cap:
                self._overflowed = True
                self._listings = {}
                return stopped(empty, _OVERFLOWED)
            if current.unlistable or current.links:
                holding.append(path)
            # What lies under a directory that cannot be listed is unknown, and bash
            # can still move through it (Plan 00623 review): the result is stopped.
            if current.unlistable and unlisted is None:
                unlisted = path
            links.extend(current.links)
            for link in current.links:
                kind = _link_kind(link)
                if kind is _LinkKind.UNKNOWN:
                    unclassified = True
                elif kind is _LinkKind.DIRECTORY:
                    directory_links.append(link)
            queue.extend(current.children)
        if folders is None:
            self._listings = seen
        else:
            self._forget(vanished)
            self._listings.update(seen)
        result = LinkScanResult(tuple(holding), tuple(directory_links), tuple(links))
        if unlisted is not None:
            return stopped(result, f"{_UNLISTED}: `{unlisted}`")
        return stopped(result, _UNCLASSIFIED) if unclassified else finished(result)

    def age_for_tests(self, *, seconds: float) -> None:
        """Pretend every directory was listed ``seconds`` later than its ctime (tests only)."""
        shift = int(seconds * _NANOSECONDS)
        self._listings = {
            path: _Listing(
                listing.directory,
                listing.identity,
                listing.listed_at_ns + shift,
                listing.children,
                listing.links,
                listing.unlistable,
            )
            for path, listing in self._listings.items()
        }

    def corrupt_for_tests(self) -> None:
        """Store a child outside its parent (tests only)."""
        listing = self._listings[self.root]
        self._listings[self.root] = _Listing(
            listing.directory,
            listing.identity,
            listing.listed_at_ns,
            (*listing.children, "/elsewhere"),
            listing.links,
            listing.unlistable,
        )

    def misfile_for_tests(self) -> None:
        """Store the root's listing under its first child's key (tests only)."""
        root = self._listings[self.root]
        self._listings[root.children[0]] = root


def _well_formed(path: str, entries: tuple[str, ...]) -> bool:
    """Is every entry directly under ``path``: the index's invariant for one listing."""
    prefix = path.rstrip("/") + "/"
    return all(entry.startswith(prefix) and "/" not in entry[len(prefix) :] for entry in entries)


def build_link_index(root: str) -> LinkIndex:
    """List every directory under ``root``, ``.git`` included, not following links."""
    root = os.path.normpath(root)
    deadline = time.monotonic() + BUILD_DEADLINE_SECONDS
    listings: dict[str, _Listing] = {}
    queue: deque[str] = deque([root])
    while queue:
        if len(listings) >= BUILD_DIRECTORY_CAP or time.monotonic() > deadline:
            return LinkIndex(root, {}, overflowed=True)
        path = queue.popleft()
        found = _lstat(path)
        listing = _list(path, found if isinstance(found, os.stat_result) else None)
        listings[path] = listing
        queue.extend(listing.children)
    return LinkIndex(root, listings, overflowed=False)


# ── Cache, built in the background ──────────────────────────────────────────

#: The name of the thread that builds an index in the background.
BUILD_THREAD_NAME: Final[str] = "link-index-build"

_lock = threading.Lock()
_indexes: OrderedDict[str, LinkIndex] = OrderedDict()
_building: dict[str, threading.Thread] = {}
_retry_after: dict[str, float] = {}


def link_scan_for(root: str) -> Bounded[LinkScanResult] | None:
    """The verified scan of ``root``'s index; None while there is none (a build is started).

    One hook request verifies an index once: every operand of every guard asks, and each
    verification reads the whole project (GitHub #1067). "None yet" is asked anew.
    """
    key = os.path.normpath(root)
    with _lock:
        held = _indexes.get(key)
        if held is not None:
            _indexes.move_to_end(key)
    if held is None:
        _start_build(key)
        return None
    return _verified_scan(held, key)


def links_beneath(root: str, folders: tuple[str, ...]) -> Bounded[LinkScanResult] | None:
    """The verified links below ``folders`` of ``root``; None while there is no index.

    ``folders`` are spelled as :meth:`LinkIndex.verify_beneath` takes them. Asked for the
    project itself it is :func:`link_scan_for`.
    """
    key = os.path.normpath(root)
    if key in folders:
        return link_scan_for(root)
    with _lock:
        held = _indexes.get(key)
        if held is not None:
            _indexes.move_to_end(key)
    if held is None:
        _start_build(key)
        return None
    return _verified_part(held, key, folders)


@request_memoised()
def _verified_scan(held: LinkIndex, key: str) -> Bounded[LinkScanResult]:
    """``held`` checked against the filesystem; one that cannot recover is built again."""
    return _rebuilt_when_lost(held, key, held.verify())


@request_memoised()
def _verified_part(held: LinkIndex, key: str, folders: tuple[str, ...]) -> Bounded[LinkScanResult]:
    return _rebuilt_when_lost(held, key, held.verify_beneath(folders))


def _rebuilt_when_lost(
    held: LinkIndex, key: str, result: Bounded[LinkScanResult]
) -> Bounded[LinkScanResult]:
    """``result``, with a build started when ``held`` cannot answer the next question."""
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
        with _lock:
            _indexes[key] = built
            _indexes.move_to_end(key)
            while len(_indexes) > MAX_INDEXES:
                _indexes.popitem(last=False)
            if built.overflowed:
                _retry_after[key] = time.monotonic() + RETRY_AFTER_SECONDS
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
        _indexes.clear()
        _retry_after.clear()
