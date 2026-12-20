"""The protected files a link-following recursive read reaches through a link (Plan 00613).

A worktree seeded in link mode holds links into the main checkout, and
``grep -R``, ``find -L``, ``zip -r`` and the like FOLLOW every link below the
root they are handed. The protected-file index answers only for what a root
lexically holds (:meth:`ProtectedFileIndex.find_under`), so a protected file
behind a link below the root was read with no word of the command naming it.

:func:`reached_through_links` lists the links below a root and judges each
target as a read of the target itself would be judged:

- a directory link (followed only by a :attr:`LinkFollow.ALL` reader) is a root
  of its own, asked of :meth:`~ProtectedFileIndex.find_under`, which fails closed
  for a target outside the project; the links inside it are listed in turn;
- a file link (followed by :attr:`LinkFollow.FILES` and ``ALL`` readers) is
  protected when its target is an indexed file or a protected glob matches the
  link or its target.

The links come from the verified in-memory link index (Plan 00623) when the
root lies in the project and the index is complete, and otherwise from a
bounded walk that does not follow links. A walk past its caps or deadline, or
more links than :data:`LINK_CAP`, stop the judgement for want of time or size: a
caller that passes ``on_stopped`` is told why (and can warn). Every other stop (a
link whose target cannot be stat-ed, a directory that cannot be listed, a project
with no link index for a root above it), and any stop for a caller without
``on_stopped``, answers the first protected pattern, so the caller denies.
"""

from __future__ import annotations

import contextlib
import contextvars
import errno
import logging
import os
import stat
import time
from collections import deque
from collections.abc import Callable, Iterator
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.bounded_walk import Bounded
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import deadline_within
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex, TreeView

logger = logging.getLogger(__name__)

#: Directories one bounded walk lists before it stops (the read is then denied).
WALK_DIRECTORY_CAP: Final[int] = 4096
#: Links one judgement follows before it stops (the read is then denied).
LINK_CAP: Final[int] = 4096
#: Wall-clock budget of one judgement (the read is then denied).
DEADLINE_SECONDS: Final[float] = 2.0
_DEADLINE_PASSED: Final[str] = "the walk passed its deadline"


class LinkFollow(Enum):
    """Which links below its root a recursive reader follows."""

    #: Proven to follow none (``grep -r``, ``rg`` without ``-L``, ``git grep``).
    NONE = "none"
    #: Opens file links but does not descend directory links (``find -exec cat``).
    FILES = "files"
    #: Follows every link (``grep -R``, ``find -L``, ``zip``, anything not proven otherwise).
    ALL = "all"


class _Stopped(Exception):
    """The links below a root could not all be judged: the read fails closed."""


class _OutOfBudget(_Stopped):
    """The judgement ran past its deadline or a cap: only time or size stopped it.

    The one stop an ``on_stopped`` listener is told of (GitHub #952), including the
    walk that stands in for a link index that is not available (GitHub #994): every
    other stop (a target that cannot be stat-ed or listed) fails closed.
    """


class _Kind(Enum):
    DIRECTORY = "directory"
    FILE = "file"
    GONE = "gone"


def _is_under(path: str, base: str) -> bool:
    return path == base or path.startswith(base.rstrip("/") + "/")


def _strictly_under(path: str, base: str) -> bool:
    return path != base and _is_under(path, base)


def _kind(link: str) -> _Kind:
    """What ``link`` leads to; a loop or a dangling link leads nowhere a reader opens."""
    try:
        mode = Path(link).stat().st_mode
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOENT, errno.ENOTDIR):
            return _Kind.GONE
        raise _Stopped("a link whose target cannot be stat-ed") from exc
    return _Kind.DIRECTORY if stat.S_ISDIR(mode) else _Kind.FILE


#: The directories proved during the current judgement, by project root (design C2); None outside one.
#: Set only by :func:`judgement_share` and reset when it ends, so nothing outlives the call; it is
#: kept apart from ``secret_file_matching``'s computed-``cd`` scan, which needs the whole project.
_judgement_share: contextvars.ContextVar[dict[str, link_index.ProvenListings] | None] = (
    contextvars.ContextVar("link_reach_judgement_share", default=None)
)


@contextlib.contextmanager
def judgement_share() -> Iterator[None]:
    """Share the directories proved by the link-following reads inside it, until it ends.

    A tool call's reads are judged against one snapshot taken during the judgement:
    the command runs after all of them. Re-entrant: a nested use joins the share of
    the outermost one.
    """
    if _judgement_share.get() is not None:
        yield
        return
    token = _judgement_share.set({})
    try:
        yield
    finally:
        _judgement_share.reset(token)


class _Links:
    """Where the links below a directory are found: the link index, else a bounded walk."""

    def __init__(self, project_root: str, deadline: float) -> None:
        self._root = os.path.normpath(project_root)
        self._real_root = os.path.realpath(project_root)
        self._deadline = deadline
        shares = _judgement_share.get()
        # The directories proved in this judgement, reused by every read in it (design C2).
        self._proven: link_index.ProvenListings = (
            {} if shares is None else shares.setdefault(self._root, {})
        )

    def _scan_under(self, scope: str) -> Bounded[link_index.LinkScanResult] | None:
        """The link index's verified scan of ``scope``, within what the judgement has left."""
        remaining = self._deadline - time.monotonic()
        if remaining < 0:
            raise _OutOfBudget(_DEADLINE_PASSED)
        return link_index.link_scan_under(
            self._root, scope, budget_seconds=remaining, proven=self._proven
        )

    def _links_under(self, scope: str) -> list[str] | None:
        """Every link below ``scope`` from the link index; None when it cannot say (walk instead)."""
        scan = self._scan_under(scope)
        if scan is not None and not scan.complete and scan.reason == link_index.SCOPE_IS_LINK:
            # The scope was swapped for a link after its real path was taken: resolve it once more.
            again = self._in_project(os.path.realpath(scope))
            scan = None if again is None else self._scan_under(again)
        if scan is not None and not scan.complete and scan.reason == link_index.JUDGEMENT_BUDGET:
            raise _OutOfBudget("the judgement ran out of time verifying the link index")
        return list(scan.value.links) if scan is not None and scan.complete else None

    def _in_project(self, path: str) -> str | None:
        """``path`` spelled as the link index spells it, when it lies in the project."""
        if _is_under(path, self._root):
            return path
        if _is_under(path, self._real_root):
            return self._root + path[len(self._real_root) :]
        return None

    def beneath(self, directory: str) -> list[str]:
        """Every link below ``directory`` (it may itself be a link, which is followed)."""
        if time.monotonic() > self._deadline:
            raise _OutOfBudget(_DEADLINE_PASSED)
        lexical = os.path.normpath(directory)
        real = os.path.realpath(directory)
        scope = self._in_project(real)
        if scope is not None:
            # The links below a root are the links of the directories reachable from its
            # REAL path, so only that spelling is verified (design C1, R4): never the lexical
            # one, which may run through a link the index does not follow.
            if self._in_project(os.path.realpath(scope)) != scope:
                raise _Stopped("a read root's scope is not its own real path")
            indexed = self._links_under(scope)
            return self._walk(lexical) if indexed is None else indexed
        if any(
            _is_under(self._real_root, s) or _is_under(self._root, s)
            for s in dict.fromkeys((lexical, real))
            if s
        ):
            # A root above the project (``/`` for a read that cannot be placed): the
            # project's links are judged, and only the link index lists them all.
            indexed = self._links_under(self._root)
            if indexed is None:
                # GitHub #994, owner rule 41: with no index the project is walked within the
                # same bounds as any root inside it, so a real link is still found and denied;
                # only a walk stopped on its deadline or cap is a budget stop, which warns.
                return self._walk(self._root)
            return indexed
        return self._walk(lexical)

    def _walk(self, directory: str) -> list[str]:
        """The links below ``directory``, listed without following any below it."""
        links: list[str] = []
        queue: deque[str] = deque([directory])
        listed = 0
        while queue:
            if time.monotonic() > self._deadline:
                raise _OutOfBudget(_DEADLINE_PASSED)
            listed += 1
            if listed > WALK_DIRECTORY_CAP:
                raise _OutOfBudget("the walk passed its directory cap")
            path = queue.popleft()
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        if entry.is_symlink():
                            links.append(entry.path)
                        elif entry.is_dir(follow_symlinks=False):
                            queue.append(entry.path)
            except (FileNotFoundError, NotADirectoryError) as exc:
                # A file root that is itself a link is find_under's to judge.
                log_and_continue(
                    logger,
                    exc,
                    reason="a missing root, or a file, holds no link below it",
                    level=logging.DEBUG,
                )
                continue
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a directory a link-following read enters cannot be listed (fail closed)",
                    level=logging.DEBUG,
                )
                raise _Stopped("a directory cannot be listed") from exc
        return links


def reached_through_links(
    root: str,
    follow: LinkFollow,
    index: ProtectedFileIndex,
    *,
    is_exempt: Callable[[str], bool] | None = None,
    on_stopped: Callable[[str], None] | None = None,
    on_fail_closed: Callable[[str], None] | None = None,
) -> str | None:
    """The protected pattern a read of ``root`` that follows ``follow`` links reaches, else None.

    Only what lies BEHIND a link is judged here: what ``root`` lexically holds is
    :meth:`ProtectedFileIndex.find_under`'s answer. A root that is not a directory
    (a copier's file operand, a missing path, a link to a file) holds no link below
    it and is never walked (GitHub #952: a slow evaluation's spent deadline denied a
    plain ``cp``). A walk stopped only by its deadline or a cap is handed to
    ``on_stopped`` with why, and answers None; with no ``on_stopped``, and for every
    other stop, it fails closed on the first protected pattern. That other stop is
    handed to ``on_fail_closed`` with why, so the caller can tell its deny from a real
    reach (GitHub #998).
    """
    if follow is LinkFollow.NONE or not index.patterns:
        return None
    if not _is_directory(root):
        return None
    deadline = deadline_within(DEADLINE_SECONDS)
    try:
        with judgement_share():
            links = _Links(index.project_root, deadline)
            return _judge(root, follow, index, links, is_exempt, deadline)
    except _OutOfBudget as stopped:
        if on_stopped is None:
            logger.debug("link-following read not judged in time: %s (fail closed)", stopped)
            return index.patterns[0]
        log_and_continue(
            logger,
            stopped,
            reason="link-following read not judged in time; reported to the caller, which warns",
            level=logging.WARNING,
        )
        on_stopped(str(stopped))
        return None
    except _Stopped as stopped:
        logger.debug("link-following read not judged in full: %s (fail closed)", stopped)
        if on_fail_closed is not None:
            on_fail_closed(str(stopped))
        return index.patterns[0]


def _is_directory(root: str) -> bool:
    """Is ``root`` a directory (following a link)? A missing path or a file is not.

    Any other failure (a root holding a NUL byte, a permission error) raises, so the
    caller fails closed rather than reading the root as holding nothing.
    """
    try:
        return stat.S_ISDIR(Path(root).stat().st_mode)
    except (FileNotFoundError, NotADirectoryError) as exc:
        log_and_continue(
            logger, exc, reason=f"{root}: not a directory, so nothing to judge", level=logging.DEBUG
        )
        return False


def _judge(
    root: str,
    follow: LinkFollow,
    index: ProtectedFileIndex,
    links: _Links,
    is_exempt: Callable[[str], bool] | None,
    deadline: float,
) -> str | None:
    from claude_code_hooks_daemon.utils.secret_file_matching import protecting_pattern_under

    queue: deque[str] = deque([root])
    entered: set[str] = set()
    judged = 0
    while queue:
        directory = queue.popleft()
        real = os.path.realpath(directory)
        if real in entered:
            continue
        entered.add(real)
        for link in links.beneath(directory):
            judged += 1
            if judged > LINK_CAP or time.monotonic() > deadline:
                raise _OutOfBudget("more links than one judgement follows")
            kind = _kind(link)
            if kind is _Kind.GONE:
                continue
            if kind is _Kind.DIRECTORY:
                if follow is not LinkFollow.ALL:
                    continue
                hit = index.find_under(link, view=TreeView.ALL, is_exempt=is_exempt)
                if hit is not None:
                    return hit
                queue.append(link)
                continue
            target = os.path.realpath(link)
            if is_exempt is not None and is_exempt(target):
                continue
            hit = index.find_under(link, view=TreeView.ALL, is_exempt=is_exempt)
            if hit is None:
                hit = protecting_pattern_under(link, index.patterns, index.project_root)
            if hit is not None:
                return hit
    return None
