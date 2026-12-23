"""The caller's own plain scratch content: who qualifies, and the race-safe removal (GitHub #1050).

A plain file a session wrote (a note, a captured output) matches no no-value proof, so the sweep
holds it as UNCERTAIN for ever. ``scratch retire`` alone may remove such an entry from the
caller's OWN session directory (the CLI proves the ownership). This module holds the two parts
that need care:

* :func:`plain_refusal` decides, from the walk's nodes, whether an entry is plain content:
  only regular files, links and directories, no repository of any shape, one filesystem.
* :func:`remove_inventory` deletes ONLY the nodes that were judged, each re-checked just before
  it goes, deepest first, never following a link and never recursing. Anything new or changed
  stays.

The removal is final: nothing is archived.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.scratch_walk import Node, NodeKind, kind_of
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

#: ``reason`` on the disposal event of an entry retired as the caller's own plain content.
RETIRE_OWN_PLAIN_REASON: Final[str] = "retire-own-plain"

#: Content whose newest change is younger than this is refused unless ``--now`` is given: a
#: sub-agent or a background command may still be writing it.
OWN_PLAIN_MIN_AGE_SECONDS: Final[float] = 300.0

#: An entry with more paths than this is not removed by retire (its inventory is held in memory).
MAX_PLAIN_NODES: Final[int] = 10_000

#: The command that removes a finished linked worktree, which retire's plain route refuses.
WORKTREE_ROUTE: Final[str] = "scratch retire --worktree <path>"

#: What a refusal adds to say the route is closed to every automatic remover.
NO_AUTOMATIC_ROUTE: Final[str] = "the TTL sweep will not take it either; a human removes it"

_NANOSECONDS = 1_000_000_000
_OPEN_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Removal:
    """What :func:`remove_inventory` did: nodes removed, and nodes left because they changed."""

    removed: int
    changed: int


def _bare_shapes(paths: set[str]) -> bool:
    """True when some directory holds ``HEAD``, ``objects`` and ``refs``: a git directory."""
    return any(
        path.endswith("/HEAD") and f"{path[:-5]}/objects" in paths and f"{path[:-5]}/refs" in paths
        for path in paths
    )


def plain_refusal(nodes: Sequence[Node], git_markers: Sequence[str]) -> str:
    """Why ``nodes`` are not plain content retire may remove; "" when they are.

    Plain means: every node (the whole list, never the few kept for display) is a regular
    file, a link or a directory; the entry holds no repository (a ``.git`` directory or file,
    or a bare ``HEAD`` + ``objects`` + ``refs`` shape); and every node is on the entry
    root's filesystem.
    """
    if len(nodes) > MAX_PLAIN_NODES:
        return f"holds more than {MAX_PLAIN_NODES} paths"
    by_path = {node.path: node for node in nodes}
    for marker in git_markers:
        found = by_path.get(marker)
        if found is not None and found.kind is NodeKind.FILE:
            return (
                "holds a repository (a .git file: a linked worktree; remove a finished "
                f"worktree with {WORKTREE_ROUTE})"
            )
    if git_markers:
        return "holds a repository (a .git directory)"
    if _bare_shapes(set(by_path)):
        return "holds a repository (a bare git directory with an object store)"
    special = next(
        (node.path for node in nodes if node.kind in (NodeKind.SPECIAL, NodeKind.UNREAD)), None
    )
    if special is not None:
        return f"holds a special file ({special})"
    if nodes:
        root_dev = min(nodes, key=lambda node: len(node.path)).dev
        if any(node.dev != root_dev for node in nodes):
            return "holds a path on another filesystem"
    return ""


def _by_path(node: Node) -> str:
    return node.path


def inventory_digest(nodes: Sequence[Node]) -> str:
    """sha256 of the sorted ``(path, size)`` list, as ``path NUL size LF`` lines; never content."""
    listing = "".join(f"{node.path}\0{node.size}\n" for node in sorted(nodes, key=_by_path))
    return hashlib.sha256(listing.encode("utf-8", errors="surrogateescape")).hexdigest()


def newest_change_seconds(nodes: Sequence[Node]) -> float:
    """The newest change of any node, in seconds since the epoch (0.0 for no nodes).

    The later of mtime and ctime per node: extracting tools write old mtimes, but none can
    set a change time back, so freshly unpacked content still reads as young.
    """
    newest = max((max(node.mtime_ns, node.ctime_ns) for node in nodes), default=0)
    return newest / _NANOSECONDS


def disposal_event(
    *, directory: Path, entry: str, nodes: Sequence[Node], removal: Removal, now: float
) -> dict[str, object]:
    """The event line for an own-plain retirement: counts and a digest, never any content."""
    return {
        "event": "scratch-delete",
        "path": str(directory / entry),
        "entry": entry,
        "nodes": len(nodes),
        "files": sum(1 for node in nodes if node.kind is not NodeKind.DIRECTORY),
        "size_bytes": sum(node.size for node in nodes),
        "inventory_sha256": inventory_digest(nodes),
        "removed": removal.removed,
        "changed": removal.changed,
        "reason": RETIRE_OWN_PLAIN_REASON,
        "at": now,
    }


def _matches(node: Node, info: os.stat_result) -> bool:
    """True when ``info`` (an ``lstat``) is still the node that was judged."""
    if info.st_dev != node.dev or info.st_ino != node.ino or kind_of(info.st_mode) is not node.kind:
        return False
    if node.kind is NodeKind.DIRECTORY:
        return True  # a directory's own mtime moves as its children go; rmdir checks the rest
    return info.st_size == node.size and info.st_mtime_ns == node.mtime_ns


def _open_parent(session_fd: int, parts: Sequence[str]) -> int:
    """A descriptor for the directory ``parts`` below ``session_fd``; no link is followed."""
    current = os.dup(session_fd)
    try:
        for part in parts:
            following = os.open(part, _OPEN_DIR, dir_fd=current)
            os.close(current)
            current = following
    except OSError:
        os.close(current)
        raise
    return current


def _remove_node(session_fd: int, node: Node) -> str:
    """Remove ``node`` if it is still as judged: "removed", "gone" or "changed"."""
    parts = node.path.split("/")
    try:
        parent = _open_parent(session_fd, parts[:-1])
    except FileNotFoundError as exc:
        log_and_continue(_LOG, exc, reason=f"{node.path}: parent gone", level=logging.DEBUG)
        return "gone"
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{node.path}: parent changed, kept")
        return "changed"
    try:
        # A writer can still change the file between this lstat and the unlink; no stat
        # check closes that window, and rm has the same one.
        info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        if not _matches(node, info):
            return "changed"
        if node.kind is NodeKind.DIRECTORY:
            os.rmdir(parts[-1], dir_fd=parent)
        else:
            os.unlink(parts[-1], dir_fd=parent)
    except FileNotFoundError as exc:
        log_and_continue(_LOG, exc, reason=f"{node.path}: gone", level=logging.DEBUG)
        return "gone"
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{node.path}: not removed, kept")
        return "changed"
    finally:
        os.close(parent)
    return "removed"


def _add_ancestors(into: set[str], path: str) -> None:
    """Add every directory above ``path`` (a relative, ``/``-separated path) to ``into``."""
    parent, separator, _ = path.rpartition("/")
    while separator:
        into.add(parent)
        parent, separator, _ = parent.rpartition("/")


def remove_inventory(session_dir: Path, nodes: Sequence[Node]) -> Removal:
    """Remove exactly ``nodes`` (paths relative to ``session_dir``), deepest first.

    Each node is ``lstat``ed again and removed only if its device, inode, type and (for a
    file or link) size and mtime are those judged; files and links are unlinked, directories
    ``rmdir``ed, so a directory that gained a child stays. A link is never followed, in the
    node or in any parent. Anything new or changed stays; a directory kept only because a
    judged node under it was kept is not counted again. Raises ``OSError`` when
    ``session_dir`` cannot be opened.
    """
    session_fd = os.open(session_dir, _OPEN_DIR)
    removed = changed = 0
    kept_ancestors: set[str] = set()
    try:
        for node in sorted(nodes, key=lambda each: (-each.path.count("/"), each.path)):
            if node.path in kept_ancestors:
                _add_ancestors(kept_ancestors, node.path)
                continue
            outcome = _remove_node(session_fd, node)
            if outcome == "removed":
                removed += 1
            elif outcome != "gone":
                changed += 1
                _add_ancestors(kept_ancestors, node.path)
    finally:
        os.close(session_fd)
    return Removal(removed, changed)
