"""When a linked worktree's scratch entry may be held (GitHub #1060, slice S1).

:func:`hold_linked_entry` puts one entry of a LINKED worktree's own scratch root into the hold
store, after every refusal below passed, asked under the store lock just before the move:

* the side: the main checkout's scratch root is never held, and a worktree is held from only
  when its origin marker (``worktree_side``) names this side's main checkout;
* the TTL: a "never" or unusable TTL keeps everything, and the entry must be idle for the whole
  TTL by the later of mtime and ctime of every node (an unpacked old tree reads as young);
* a background command that names the worktree;
* a process with its cwd anywhere in the worktree;
* a process holding any file open under the entry (``/proc/<pid>/fd``), or mapping one
  (``/proc/<pid>/maps``); an unreadable process table, or an unreadable process of ours, refuses.

The checks run under the store lock just before the rename, but they cannot close the window
between them and the rename: a process can open a file of the entry inside it. The store's
inventory comparison after the move and the restore verb are what cover that window.

It frees nothing by itself: the worktree reap still decides through its own proofs.
"""

from __future__ import annotations

import logging
import math
import os
import stat
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.scratch_hold_store import HeldRecord, HoldStore
from claude_code_hooks_daemon.core.scratch_own_plain import MAX_PLAIN_NODES, plain_refusal
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget, walk_entry
from claude_code_hooks_daemon.core.worktree_side import read_origin_marker
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import read_gitdir_value
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

_LOG = logging.getLogger(__name__)

#: The default process table.
PROC_ROOT: Final[Path] = Path("/proc")
_SECONDS_PER_HOUR: Final[float] = 3600.0
_NANOSECONDS: Final[float] = 1e9
_DELETED_SUFFIX: Final[str] = " (deleted)"
_WALK_SECONDS: Final[float] = 30.0
_MAPS_FIELDS: Final[int] = 6


def _newest_change(entry: Path) -> float | None:
    """Seconds since the epoch of the newest mtime or ctime of any node of ``entry``.

    ``None`` when the walk was cut short by the same budget the plain check uses. A node that
    vanishes mid-walk raises ``FileNotFoundError`` for the caller to turn into a refusal.
    """
    deadline = time.monotonic() + _WALK_SECONDS
    limit = MAX_PLAIN_NODES + 1
    seen = 0
    newest = 0
    pending = [entry]
    while pending:
        seen += 1
        if seen > limit or time.monotonic() > deadline:
            return None
        current = pending.pop()
        info = os.lstat(current)
        newest = max(newest, info.st_mtime_ns, info.st_ctime_ns)
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(current) as listing:
                pending.extend(Path(child.path) for child in listing)
    return newest / _NANOSECONDS


def _side_refusal(main_checkout: Path, worktree: Path) -> str:
    if worktree.resolve() == main_checkout.resolve():
        return "the main checkout's scratch root is never held"
    try:
        raw = read_gitdir_value(worktree)
    except OSError as exc:
        return f"{worktree}/.git could not be read: {exc}"
    if raw is None:
        return f"{worktree} is not a linked worktree"
    admin_dir = (worktree / raw).resolve()
    try:
        marker = read_origin_marker(admin_dir.parent.parent, admin_dir.name)
    except OSError as exc:
        return f"the origin marker of {worktree} could not be read: {exc}"
    if marker is None:
        return f"{worktree} has no origin marker, so its side is not known"
    if marker.resolve() != main_checkout.resolve():
        return f"the origin marker of {worktree} names another side ({marker})"
    return ""


def _ttl_refusal(entry: Path, now: float, ttl_hours: float | None) -> str:
    if ttl_hours is None or not math.isfinite(ttl_hours) or ttl_hours <= 0:
        return f"the TTL is never or unusable ({ttl_hours!r}): everything is kept"
    try:
        newest = _newest_change(entry)
    except OSError as exc:
        return f"the entry could not be walked to judge its TTL ({exc}): kept"
    if newest is None:
        return "the entry could not be walked whole to judge its TTL: kept"
    idle = now - newest
    if idle < ttl_hours * _SECONDS_PER_HOUR:
        return f"the entry is inside its {ttl_hours:g}h TTL (changed {idle / _SECONDS_PER_HOUR:.1f}h ago)"
    return ""


def _is_under(target: str, base: Path) -> bool:
    text = target.removesuffix(_DELETED_SUFFIX)
    if not text.startswith("/"):
        return False
    return path_is_relative_to(Path(text), base)


def _own_pid(directory: Path) -> bool:
    try:
        return directory.stat().st_uid == os.getuid()
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{directory}: owner unknown, so not ours")
        return False


def _process_refusal(proc_root: Path, worktree: Path, entry: Path) -> str:
    """Why a running process keeps the entry; "" when none does."""
    try:
        pids = [child for child in proc_root.iterdir() if child.name.isdigit()]
    except OSError as exc:
        return f"the process table {proc_root} could not be read ({exc}): treated as in use"
    worktree_real = worktree.resolve()
    entry_real = entry.resolve()
    for pid_dir in pids:
        try:
            if any(_is_under(target, worktree_real) for target in _targets(pid_dir, "cwd")):
                return f"process {pid_dir.name} has its cwd in the worktree"
            if any(_is_under(target, entry_real) for target in _targets(pid_dir, "fd")):
                return f"process {pid_dir.name} has a file open under the entry"
            if any(_is_under(target, entry_real) for target in _targets(pid_dir, "maps")):
                return f"process {pid_dir.name} has a file mapped under the entry"
        except _Unreadable as exc:
            return f"process {pid_dir.name} could not be read ({exc}): treated as in use"
    return ""


class _Unreadable(Exception):
    """A process of ours, or one the system would not let us judge, could not be read."""


def _mapped_paths(maps: Path) -> list[str]:
    """The file path of every mapping in ``<pid>/maps``; anonymous and ``[special]`` ones skipped."""
    found: list[str] = []
    for line in maps.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
        fields = line.split(None, 5)
        if len(fields) == _MAPS_FIELDS and fields[5].startswith("/"):
            found.append(fields[5])
    return found


def _targets(pid_dir: Path, kind: str) -> list[str]:
    """Where ``<pid>/cwd``, each ``<pid>/fd/*`` or each ``<pid>/maps`` path points.

    Empty for a process that ended.

    A process of another user that denies the read is not ours to judge and reads as empty.
    """
    try:
        path = pid_dir / kind
        if kind == "maps":
            return _mapped_paths(path)
        links = [path] if kind == "cwd" else list(path.iterdir())
        found: list[str] = []
        for link in links:
            try:
                found.append(str(link.readlink()))
            except FileNotFoundError as exc:
                log_and_continue(
                    _LOG, exc, reason=f"{link}: closed while read", level=logging.DEBUG
                )
        return found
    except FileNotFoundError as exc:
        log_and_continue(_LOG, exc, reason=f"{pid_dir}: ended while read", level=logging.DEBUG)
        return []
    except PermissionError as exc:
        if _own_pid(pid_dir):
            raise _Unreadable(str(exc)) from exc
        log_and_continue(
            _LOG,
            exc,
            reason=f"{pid_dir}: another user's process, not ours to judge",
            level=logging.DEBUG,
        )
        return []
    except OSError as exc:
        raise _Unreadable(str(exc)) from exc


def hold_refusal(
    *,
    main_checkout: Path,
    worktree: Path,
    entry: Path,
    now: float,
    ttl_hours: float | None,
    proc_root: Path,
    background_texts: Sequence[str],
) -> str:
    """Why the entry may not be held now; "" when every check passes."""
    side = _side_refusal(main_checkout, worktree)
    if side:
        return side
    ttl = _ttl_refusal(entry, now, ttl_hours)
    if ttl:
        return ttl
    # A substring match: a command naming a longer path that merely starts with the worktree's
    # also refuses. That over-refuses, which is the safe direction for a hold.
    if any(str(worktree) in text for text in background_texts):
        return "a background command names the worktree"
    return _process_refusal(proc_root, worktree, entry)


def plain_entry_refusal(root: Path, name: str, now: float) -> str:
    """Why entry ``name`` of ``root`` is not plain content a hold may take; "" when it is.

    Plain: no repository of any shape, no special file, one filesystem, at most
    ``MAX_PLAIN_NODES`` paths (the walk reads one more to know). Links inside are allowed: the
    store moves them as links and never follows them.
    """
    budget = WalkBudget(seconds=_WALK_SECONDS, max_inodes=MAX_PLAIN_NODES + 1)
    walked = walk_entry(root, name, now=now, budget=budget)
    if not walked.complete:
        return f"the entry could not be walked whole: {walked.reason}"
    stats = walked.value
    return plain_refusal(stats.nodes, stats.git_markers)


def hold_linked_entry(
    store: HoldStore,
    *,
    main_checkout: Path,
    worktree: Path,
    name: str,
    now: float,
    ttl_hours: float | None,
    proc_root: Path = PROC_ROOT,
    background_texts: Sequence[str] = (),
    budget_bytes: int | None = None,
) -> HeldRecord:
    """Hold entry ``name`` of ``worktree``'s own scratch root, or raise ``HoldRefused``.

    ``budget_bytes`` is what this pass may still move into the store; an entry larger than it
    raises :class:`~claude_code_hooks_daemon.core.scratch_hold_store.HoldBudgetSpent`.
    """
    scratch_root = worktree / "untracked" / "scratch"

    def refusal() -> str:
        return hold_refusal(
            main_checkout=main_checkout,
            worktree=worktree,
            entry=scratch_root / name,
            now=now,
            ttl_hours=ttl_hours,
            proc_root=proc_root,
            background_texts=background_texts,
        )

    return store.hold(
        scratch_root,
        name,
        now=now,
        origin={"worktree": str(worktree), "main_checkout": str(main_checkout)},
        before_move=refusal,
        budget_bytes=budget_bytes,
    )


__all__ = ["PROC_ROOT", "hold_linked_entry", "hold_refusal", "plain_entry_refusal"]
