"""Delete a proven-merged worktree's untracked leftovers with the worktree (Plan 00657, #632).

A worktree whose branch is machine-proven merged and holds no tracked change loses
nothing a commit holds when its untracked and ignored leftovers go: reports, out files,
commit-message files, and scratch only once it is past its TTL on the sweep's clock
(Plan 00665 O10). They are deleted outright (never archived) and one event line records
the worktree, its size and file count and why.

Still refused: a nested git repository among the leftovers (a clone's unpushed commits
exist nowhere else, issue #679), a ``.scratch-keep`` marker inside the worktree, scratch inside its TTL (or with none given), a live process with its
working directory inside it (an unreadable process table counts as live), a locked
worktree, and a tracked change. The caller has already refused a worktree a running
work-queue agent owns.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused, delete_unarchived
from claude_code_hooks_daemon.core.scratch_clock import entry_age
from claude_code_hooks_daemon.core.scratch_deletion import append_event, tally
from claude_code_hooks_daemon.core.scratch_verdict_types import KEEP_MARKER
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget, list_entries, walk_entry
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import ScratchConfig

_LOG = logging.getLogger(__name__)

EVENT_NAME: Final[str] = "worktree-leftovers-delete"
EVENT_REASON: Final[str] = "merged-worktree"
#: The scratch root, relative to a worktree, and the key of its TTL in the scratch config.
#: This is the self-install layout (``<worktree>/untracked/scratch``); in a normal install
#: scratch lives elsewhere, so it is an untracked file outside this root, which only keeps.
_SCRATCH_RELATIVE: Final[str] = "untracked/scratch"
_SCRATCH_TTL_KEY: Final[str] = "scratch"
#: Seconds one scratch-age walk may take before the worktree is kept.
_SCRATCH_WALK_SECONDS: Final[float] = 60.0
#: How deep below a leftover a keep marker is looked for (scratch/<session>/<entry>/marker).
_MARKER_DEPTH: Final[int] = 5
#: Directory entries one leftover walk reads before it stops and keeps the worktree.
_REPO_WALK_BUDGET: Final[int] = 200_000
#: What a bare repository holds at its top (``git init --bare``).
_BARE_REPO_NAMES: Final[frozenset[str]] = frozenset({"HEAD", "objects", "refs"})


@dataclass(frozen=True)
class Disposal:
    """``deleted`` only when the leftovers are gone; ``lines`` are printed as given."""

    deleted: bool
    lines: tuple[str, ...]


def _marker_inside(path: Path, depth: int = _MARKER_DEPTH) -> bool:
    """True when ``path`` or a directory below it (to ``depth``) holds a keep marker."""
    pending = [(str(path), 0)]
    while pending:
        current, level = pending.pop()
        try:
            with os.scandir(current) as listing:
                for each in listing:
                    if each.name == KEEP_MARKER:
                        return True
                    if level < depth and each.is_dir(follow_symlinks=False):
                        pending.append((each.path, level + 1))
        except NotADirectoryError as exc:
            log_and_continue(
                _LOG, exc, reason=f"{current}: a file holds no keep marker", level=logging.DEBUG
            )
            continue
        except OSError as exc:
            _LOG.warning("%s: unreadable, treated as holding a keep marker: %s", current, exc)
            return True
    return False


def _marker_at(directory: Path) -> bool:
    """True when ``directory`` holds a keep marker; an unreadable one counts as holding it."""
    try:
        os.lstat(directory / KEEP_MARKER)
    except FileNotFoundError:
        return False
    except OSError as exc:
        _LOG.warning("%s: unreadable, treated as holding a keep marker: %s", directory, exc)
        return True
    return True


def _kept_leftover(worktree: Path, leftover: str) -> bool:
    """True when a keep marker holds ``leftover``, which git may list file by file.

    It is the marker itself, a directory from its parent up to the worktree root holds
    one (a marker keeps its whole subtree), or a directory below it holds one.
    """
    relative = Path(leftover.rstrip("/"))
    if relative.name == KEEP_MARKER:
        return True
    if any(_marker_at(worktree / parent) for parent in relative.parents):
        return True
    return _marker_inside(worktree / relative)


def _holds_repository(path: Path) -> bool:
    """True when ``path`` is or holds a git repository, or cannot be walked to the end.

    A ``.git`` file or directory, or a directory holding a bare repository's ``HEAD``,
    ``objects`` and ``refs``, at any depth. Deletion here is permanent, so an
    unreadable directory and a walk past :data:`_REPO_WALK_BUDGET` entries count as
    holding one. Symlinks are not followed.
    """
    if not path.is_dir() or path.is_symlink():
        return False
    pending = [str(path)]
    seen = 0
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except OSError as exc:
            _LOG.warning("%s: unreadable, treated as holding a git repository: %s", current, exc)
            return True
        seen += len(entries)
        if seen > _REPO_WALK_BUDGET:
            _LOG.warning("%s: too large to search, treated as holding a git repository", path)
            return True
        names = {each.name for each in entries}
        if ".git" in names or names >= _BARE_REPO_NAMES:
            return True
        pending.extend(each.path for each in entries if each.is_dir(follow_symlinks=False))
    return False


def _nested_repository(worktree: Path, leftovers: Sequence[str]) -> str | None:
    """The first leftover that holds a git repository, or None."""
    return next(
        (each for each in leftovers if _holds_repository(worktree / each.rstrip("/"))), None
    )


def _leftovers(worktree: Path, run_fn: Callable[..., Any]) -> tuple[str, ...] | None:
    """Ignored top paths of ``worktree``; None when git cannot list them.

    Untracked, non-ignored paths are not leftovers: they may be work never added, and
    :func:`_tracked_clean` refuses the worktree while one exists.
    """
    listing = run_fn(
        worktree, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"
    )
    if listing.returncode != 0:
        return None
    found = (each for each in listing.stdout.split("\0") if each)
    return tuple(dict.fromkeys(each for each in found if each.rstrip("/") != ".git"))


def _tracked_clean(worktree: Path, run_fn: Callable[..., Any]) -> bool:
    """True when git reads the tree, nothing tracked changed and no untracked file is source.

    An untracked, non-ignored file outside the scratch root may be source work never
    added, so it keeps the tree. One under the scratch root is judged by
    :func:`_scratch_expired` instead.
    """
    status = run_fn(worktree, "status", "--porcelain", "-z", "--untracked-files=all")
    if status.returncode != 0:
        return False
    prefix = f"{_SCRATCH_RELATIVE}/"
    return all(
        entry.startswith("?? ") and entry[3:].startswith(prefix)
        for entry in status.stdout.split("\0")
        if entry
    )


def project_scratch_config(repo: Path) -> ScratchConfig | None:
    """The running project's ``scratch`` config, or None when it cannot be read (scratch is kept).

    Read from the project checkout ``repo``, never from a worktree under judgement.
    """
    from pydantic import ValidationError

    from claude_code_hooks_daemon.config.models import Config

    try:
        return Config.load_or_default(Config.project_config_path(repo)).scratch
    except (OSError, ValueError, ValidationError) as exc:
        log_and_continue(
            _LOG,
            exc,
            reason=f"merged_worktree_disposal: the project config of {repo} is unreadable, so "
            "scratch is kept",
        )
        return None


def _now() -> float:
    """The wall clock, in seconds; the one place tests move time forward."""
    return time.time()


def _scratch_expired(worktree: Path, scratch: ScratchConfig | None, now: float | None) -> bool:
    """True when the scratch root is absent, or every entry in it is past the sweep's TTL.

    Age is the sweep's own clock (:func:`entry_age`): the newer of an entry's newest
    mtime and its root's ctime, so a copy that restored old mtimes is not expired. The
    TTL is the sweep's (``ttl_hours_for("scratch")``) from the running project's
    ``scratch`` config; without one the scratch is kept. A TTL of "never", a malformed
    TTL, an entry newer than the TTL, a keep marker anywhere inside, a symlinked root or
    an entry the walk could not finish means keep. This never raises.
    """
    root = worktree / _SCRATCH_RELATIVE
    if not os.path.lexists(root):
        return True
    if scratch is None:
        _LOG.warning("%s: no scratch config given, scratch kept", worktree)
        return False
    try:
        ttl_hours = scratch.ttl_hours_for(_SCRATCH_TTL_KEY)
    except ValueError as exc:
        log_and_continue(
            _LOG,
            exc,
            reason=f"merged_worktree_disposal: the scratch TTL of {worktree} is unusable, so "
            "scratch is kept",
        )
        return False
    if ttl_hours is None or root.is_symlink():
        return False
    moment = now if now is not None else _now()
    budget = WalkBudget(seconds=_SCRATCH_WALK_SECONDS, max_inodes=_REPO_WALK_BUDGET)
    names = list_entries(root)
    if not names.complete:
        return False
    for name in names.value:
        walk = walk_entry(root, name, now=moment, budget=budget)
        if not walk.complete or any(
            Path(node.path).name == KEEP_MARKER for node in walk.value.nodes
        ):
            return False
        age = entry_age(
            walk.value,
            now=moment,
            ttl_hours=ttl_hours,
            max_lifetime_hours=scratch.max_lifetime_hours,
        )
        if not age.due:
            return False
    return True


def _with_scratch(worktree: Path, leftovers: tuple[str, ...]) -> tuple[str, ...]:
    """``leftovers`` plus the scratch root when git lists it as untracked, not ignored."""
    root = f"{_SCRATCH_RELATIVE}/"
    if not os.path.lexists(worktree / _SCRATCH_RELATIVE):
        return leftovers
    covered = any(
        root.startswith(each) if each.endswith("/") else each == _SCRATCH_RELATIVE
        for each in leftovers
    )
    return leftovers if covered else (*leftovers, root)


def merged_leftovers_disposable(
    worktree: Path,
    blockers: Sequence[str],
    *,
    run_fn: Callable[..., Any] = run_git,
    scratch: ScratchConfig | None = None,
    now: float | None = None,
) -> bool:
    """True when every blocker is a leftover that may be deleted.

    No git check failure among the blockers, no tracked change, no untracked file
    outside the scratch root, scratch past its TTL (Plan 00665 O10), and no keep marker
    in the worktree. Liveness and the lock are read at the deletion itself.
    """
    if any(blocker.startswith("<") for blocker in blockers):
        return False
    if not _tracked_clean(worktree, run_fn):
        return False
    if not _scratch_expired(worktree, scratch, now):
        return False
    found = _leftovers(worktree, run_fn)
    if found is None:
        return False
    leftovers = _with_scratch(worktree, found)
    if _marker_at(worktree):
        return False
    if any(_kept_leftover(worktree, each) for each in leftovers):
        return False
    return _nested_repository(worktree, leftovers) is None


def live_refusal(
    worktree: Path, process_cwds: Callable[[], Mapping[int, Path]] | None
) -> str | None:
    """Why a live process may be in ``worktree``, or None; an unreadable table is live."""
    from claude_code_hooks_daemon.core.worktree_reaping import (
        default_process_cwds,
        live_pids_under,
    )

    cwds = (process_cwds or default_process_cwds)()
    if not cwds:
        return "liveness unknown: no process working directory could be read"
    pids = live_pids_under(worktree, cwds)
    if pids:
        return (
            f"a live process has its working directory inside it (pids {', '.join(map(str, pids))})"
        )
    return None


def _locked(worktree: Path, run_fn: Callable[..., Any]) -> bool:
    listing = run_fn(worktree, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return True
    return any(
        record.locked
        for record in parse_worktree_porcelain(listing.stdout)
        if record.path.resolve() == worktree.resolve()
    )


def _refusal(
    worktree: Path,
    process_cwds: Callable[[], Mapping[int, Path]] | None,
    run_fn: Callable[..., Any],
) -> str | None:
    if _locked(worktree, run_fn):
        return "the worktree is locked (or the worktree list could not be read)"
    live = live_refusal(worktree, process_cwds)
    if live is not None:
        return live
    if not _tracked_clean(worktree, run_fn):
        return (
            "a tracked path has a change, an untracked file exists outside scratch "
            "(or git could not read the tree)"
        )
    return None


def dispose_leftovers(
    worktree: Path,
    *,
    events_path: Path,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    run_fn: Callable[..., Any] = run_git,
    now: float | None = None,
    scratch: ScratchConfig | None = None,
) -> Disposal:
    """Delete ``worktree``'s leftovers and its expired scratch; one event line when it does."""
    name = worktree.name
    refusal = _refusal(worktree, process_cwds, run_fn)
    listed = _leftovers(worktree, run_fn)
    leftovers = None if listed is None else _with_scratch(worktree, listed)
    if refusal is None and leftovers is None:
        refusal = "git could not list the leftovers"
    if refusal is None and (
        _marker_at(worktree) or any(_kept_leftover(worktree, each) for each in leftovers or ())
    ):
        refusal = f"a {KEEP_MARKER} marker is inside it"
    if refusal is None and not _scratch_expired(worktree, scratch, now):
        refusal = "scratch is inside its time-to-live, or its TTL never expires"
    if refusal is None and leftovers is not None:
        nested = _nested_repository(worktree, leftovers)
        if nested is not None:
            refusal = (
                f"leftover {nested} holds a git repository, whose commits may exist nowhere "
                "else: move or push it first"
            )
    if refusal is not None or leftovers is None:
        return Disposal(False, (f"KEEP    {name}: leftovers not deleted: {refusal}",))
    root = worktree.resolve()
    total_bytes = total_files = 0
    for each in leftovers:
        target = worktree / each.rstrip("/")
        parent = target.parent.resolve()
        if not path_is_relative_to(parent, root) or not os.path.lexists(target):
            continue
        found = tally(target)
        fd = open_dir(parent)
        try:
            delete_unarchived(fd, target.name)
        except (RemoveRefused, OSError, ValueError) as exc:
            return Disposal(False, (f"KEEP    {name}: leftover {each} not deleted: {exc}",))
        finally:
            os.close(fd)
        total_bytes += found.bytes
        total_files += found.files
    append_event(
        events_path,
        {
            "event": EVENT_NAME,
            "path": str(worktree),
            "size_bytes": total_bytes,
            "files": total_files,
            "reason": EVENT_REASON,
            "at": now if now is not None else time.time(),
        },
    )
    return Disposal(
        True,
        (
            f"DELETED  {name}: {total_files} untracked leftover file(s), {total_bytes} bytes "
            "(permanent, merged worktree)",
        ),
    )
