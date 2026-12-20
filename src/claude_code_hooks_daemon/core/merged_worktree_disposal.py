"""Delete a proven-merged worktree's regenerable output and expired scratch (Plan 00665 O10).

Only known regenerable output (virtual environments, caches, build directories) and
scratch past its TTL on the sweep's clock go with a merged worktree. Any other ignored
or untracked path, and any modified tracked file, keeps the worktree and is reported.
The merge is proved again here, immediately before deleting: the worktree's HEAD must
be an ancestor of the live remote default branch or of the live remote copy of a declared
integration line, and a worktree on the default or an integration line is never disposed. Deletion is outright
(never archived) and one event line records the worktree, its size and file count.

Still refused: a nested git repository among the leftovers (a clone's unpushed commits
exist nowhere else, issue #679), a ``.scratch-keep`` marker inside the worktree, scratch inside its TTL (or with none given), a live process with its
working directory inside it (an unreadable process table counts as live), a locked
worktree, and a tracked change. The caller has already refused a worktree a running
work-queue agent owns.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused, delete_unarchived
from claude_code_hooks_daemon.core.scratch_clock import entry_age
from claude_code_hooks_daemon.core.scratch_deletion import append_event
from claude_code_hooks_daemon.core.scratch_session import MANIFEST_NAME
from claude_code_hooks_daemon.core.scratch_verdict_types import KEEP_MARKER
from claude_code_hooks_daemon.core.scratch_walk import (
    Node,
    NodeKind,
    WalkBudget,
    list_entries,
    walk_entry,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.regenerable_paths import composer_directories

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import BranchesConfig, ScratchConfig

_LOG = logging.getLogger(__name__)

EVENT_NAME: Final[str] = "worktree-leftovers-delete"
EVENT_REASON: Final[str] = "merged-worktree"
#: A dry run's line for a worktree the delete would act on (#962: one verdict for both).
_OFFER_LINE: Final[str] = (
    "OFFER   {name}: --reap deletes its untracked leftovers (permanent, never archived) "
    "and removes it"
)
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
#: ``git symbolic-ref --quiet`` exits 1 when HEAD is not a symbolic ref (a detached HEAD).
_NOT_A_SYMBOLIC_REF: Final[int] = 1


#: Directory names that are regenerable output wherever they sit.
_CACHE_NAMES: Final[frozenset[str]] = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules"}
)
_EGG_INFO_SUFFIX: Final[str] = ".egg-info"
#: Regenerable directories that count only at this path, relative to the worktree
#: (never ``src/build``).
_ANCHORED_DIRS: Final[frozenset[str]] = frozenset(
    {".venv", "venv", "build", "dist", ".claude/hooks-daemon"}
)
_UNTRACKED_DIR: Final[str] = "untracked"
#: A run log directly under ``untracked/`` is disposable output (#696).
_RUN_LOG_SUFFIX: Final[str] = ".log"
#: Directories ``untracked/<name>`` the daemon's own environment bootstrap names this way.
_VENV_STORE_PREFIX: Final[str] = "venv-"
#: A directory holding this file is a virtual environment, by its own marker.
_VENV_MARKER: Final[str] = "pyvenv.cfg"
#: The top-level entries a virtual environment holds; anything else beside them is work.
_VENV_LAYOUT: Final[frozenset[str]] = frozenset(
    {_VENV_MARKER, "bin", "lib", "lib64", "include", "share", "Scripts"}
)
#: PHPUnit's result cache, written into whichever directory it is run from.
_PHPUNIT_RESULT_CACHE: Final[str] = ".phpunit.result.cache"
_COMPOSER_LOCK_SECTIONS: Final[tuple[str, ...]] = ("packages", "packages-dev")


def _composer_bin_names(lock_text: str) -> frozenset[str]:
    """The basenames of every executable the lock's packages publish into the bin-dir."""
    try:
        document = json.loads(lock_text)
    except ValueError as exc:
        log_and_continue(
            _LOG,
            exc,
            reason="a malformed composer.lock names no bin-dir proxies, so none is judged",
        )
        return frozenset()
    names: set[str] = set()
    if isinstance(document, dict):
        for section in _COMPOSER_LOCK_SECTIONS:
            packages = document.get(section)
            for package in packages if isinstance(packages, list) else ():
                bins = package.get("bin") if isinstance(package, dict) else None
                names.update(
                    Path(each).name for each in (bins if isinstance(bins, list) else ()) if each
                )
    return frozenset(names)


def _is_composer_output(worktree: Path, relative: str, is_dir: bool) -> bool:
    """True for Composer's vendor-dir, an unoccupied bin-dir, or a proxy the lock names.

    Read from the worktree's ``composer.json`` and ``composer.lock``. An OCCUPIED bin-dir
    (git lists its ignored files one by one) loses only an entry whose name is a ``bin``
    basename of the lock's packages, or PHPUnit's result cache; a committed file there is
    tracked, so a removal cannot lose it.
    """
    target = worktree / relative
    manifest, lock = worktree / "composer.json", worktree / "composer.lock"
    if not (manifest.is_file() and lock.is_file()):
        return False
    try:
        vendor, bin_dir = composer_directories(manifest.read_text(encoding="utf-8"))
        proxies = _composer_bin_names(lock.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(
            _LOG, exc, reason=f"{worktree}: the Composer files are unreadable, so none is judged"
        )
        return False
    if is_dir and relative in (vendor, bin_dir):
        return True
    parent, _, name = relative.rpartition("/")
    # A proxy may be a file or a symlink, judged by its name and never followed.
    holds_files = target.is_symlink() or not target.is_dir()
    return parent == bin_dir and holds_files and (name in proxies or name == _PHPUNIT_RESULT_CACHE)


def builtin_regenerable(worktree: Path, entry: str) -> bool:
    """True when ``entry`` (git's ``ls-files --directory`` form) loses nothing when removed.

    Cache directories and ``*.egg-info`` at any depth; a virtual environment, build output
    and the deployed daemon copy at their own paths; Composer's output (see
    :func:`_is_composer_output`); a run log directly under ``untracked/``; and any symlink
    (#696). A symlink goes as the link alone: :func:`_scan_regenerable` records it to be
    unlinked and never follows it, so what it points at is never read or touched, and the
    verdict on it does not depend on what else the worktree holds. A match is only a
    candidate: every one still goes through :func:`_scan_regenerable`, which refuses a
    nested git repository.
    """
    relative = entry.rstrip("/")
    if not relative:
        return False
    target = worktree / relative
    if target.is_symlink():
        return True
    if _is_untracked_log(target, relative):
        return True
    is_dir = entry.endswith("/")
    if _is_composer_output(worktree, relative, is_dir):
        return True
    if not is_dir:
        return False
    parts = relative.split("/")
    name = parts[-1]
    if name in _CACHE_NAMES or name.endswith(_EGG_INFO_SUFFIX) or relative in _ANCHORED_DIRS:
        return True
    return (
        len(parts) == 2
        and parts[0] == _UNTRACKED_DIR
        and (name.startswith(_VENV_STORE_PREFIX) or _is_pure_venv(target))
    )


def _is_untracked_log(target: Path, relative: str) -> bool:
    """True for a regular file ``untracked/<name>.log``: a tool's run log, rebuilt by a rerun.

    Only directly under ``untracked/``: a log deeper down sits in a directory that may hold
    reports or other work, and is judged with it.
    """
    parent, _, name = relative.rpartition("/")
    return (
        parent == _UNTRACKED_DIR
        and name.endswith(_RUN_LOG_SUFFIX)
        and target.is_file()
        and not target.is_symlink()
    )


def _is_pure_venv(directory: Path) -> bool:
    """True when ``directory`` holds ``pyvenv.cfg`` and nothing but virtual-environment layout.

    A venv made in place beside real files is not a venv store: those files are work.
    """
    if directory.is_symlink() or not (directory / _VENV_MARKER).is_file():
        return False
    try:
        return all(each.name in _VENV_LAYOUT for each in directory.iterdir())
    except OSError as exc:
        log_and_continue(
            _LOG, exc, reason=f"{directory}: unreadable, so it is not judged a virtual environment"
        )
        return False


def _regenerable_entries(worktree: Path, entry: str) -> list[str]:
    """The regenerable entries of ``entry``, opening a directory git listed collapsed.

    Git lists a directory holding nothing but ignored paths as one entry, so ``src/`` can
    stand for ``src/pkg/__pycache__/``. The scratch root and a symlink are not opened.
    """
    if builtin_regenerable(worktree, entry):
        return [entry]
    relative = entry.rstrip("/")
    target = worktree / relative
    if relative == _SCRATCH_RELATIVE or target.is_symlink() or not target.is_dir():
        return []
    try:
        children = sorted(each.name for each in target.iterdir())
    except OSError as exc:
        log_and_continue(
            _LOG, exc, reason=f"{target}: unreadable, so it is left to the stray check"
        )
        return []
    found: list[str] = []
    for child in children:
        path = target / child
        suffix = "/" if path.is_dir() and not path.is_symlink() else ""
        found.extend(_regenerable_entries(worktree, f"{relative}/{child}{suffix}"))
    return found


@dataclass(frozen=True)
class _Regenerable:
    """One top-level regenerable directory as scanned: its inode and every path inside it.

    ``links`` are the symlinks inside it (or the directory itself when it is one): they are
    unlinked and never followed.
    """

    name: str
    dev: int
    ino: int
    dirs: tuple[str, ...]
    files: tuple[tuple[str, int], ...]
    links: tuple[str, ...] = ()


def _scan_regenerable(worktree: Path, name: str) -> _Regenerable | str:
    """Scan ``worktree/name`` for deletion; the reason it must be kept when it is not safe.

    Everything is read with ``lstat``; a symlink is recorded to be unlinked and never
    followed, so what it points at is neither scanned nor touched. When ``name`` is itself
    a symlink only that link goes. Unsafe: a special file anywhere inside, a nested git
    repository (a ``.git`` file or directory), a mount point, an unreadable directory, or
    more entries than :data:`_REPO_WALK_BUDGET`.
    """
    top = worktree / name
    try:
        info = os.lstat(top)
    except OSError as exc:
        return f"{name} cannot be read: {exc}"
    if stat.S_ISLNK(info.st_mode):
        return _Regenerable(name, info.st_dev, info.st_ino, (), (), (name,))
    if stat.S_ISREG(info.st_mode):
        return _Regenerable(name, info.st_dev, info.st_ino, (), ((name, info.st_size),))
    if not stat.S_ISDIR(info.st_mode):
        return f"{name} is not a plain directory"
    if os.path.ismount(top):
        return f"{name} is a mount point"
    dirs: list[str] = [name]
    files: list[tuple[str, int]] = []
    links: list[str] = []
    pending = [name]
    seen = 0
    while pending:
        current = pending.pop()
        try:
            with os.scandir(worktree / current) as listing:
                entries = list(listing)
        except OSError as exc:
            return f"{current} cannot be read: {exc}"
        seen += len(entries)
        if seen > _REPO_WALK_BUDGET:
            return f"{name} is too large to search"
        for each in entries:
            relative = f"{current}/{each.name}"
            if each.name == ".git":
                return f"{relative} is a nested git repository"
            entry_info = each.stat(follow_symlinks=False)
            if stat.S_ISLNK(entry_info.st_mode):
                links.append(relative)
            elif stat.S_ISDIR(entry_info.st_mode):
                if entry_info.st_dev != info.st_dev or os.path.ismount(each.path):
                    return f"{relative} is a mount point"
                dirs.append(relative)
                pending.append(relative)
            elif stat.S_ISREG(entry_info.st_mode):
                files.append((relative, entry_info.st_size))
            else:
                return f"{relative} is a special file"
    return _Regenerable(
        name,
        info.st_dev,
        info.st_ino,
        tuple(sorted(dirs)),
        tuple(sorted(files)),
        tuple(sorted(links)),
    )


def _regenerable_plans(worktree: Path, leftovers: Sequence[str]) -> tuple[_Regenerable, ...] | str:
    """The scans of every regenerable leftover, or the first reason to keep.

    A leftover git lists collapsed (``src/``) is opened to find the regenerable entries in it.
    """
    entries = dict.fromkeys(
        entry.rstrip("/") for each in leftovers for entry in _regenerable_entries(worktree, each)
    )
    plans: list[_Regenerable] = []
    for name in entries:
        scanned = _scan_regenerable(worktree, name)
        if isinstance(scanned, str):
            return scanned
        plans.append(scanned)
    return tuple(plans)


def _delete_regenerable(
    worktree: Path, plans: Sequence[_Regenerable]
) -> tuple[int, int, tuple[str, ...]]:
    """Delete exactly the scanned top-level directories: ``(bytes, files, kept names)``.

    Each is scanned again just before its delete and must match the plan (same inode, same
    paths); anything else keeps it untouched. Files go first, then directories deepest first.

    The O10 gate (``removal_blockers``) is read again here: a blocker that is not one of the
    planned directories (a tracked change, a leftover that is not regenerable, a git failure)
    keeps every plan untouched. A regenerable entry that appeared since the verdict is not
    planned, so it is left unscanned and undeleted.
    """
    from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers

    planned = {plan.name for plan in plans}
    stale = [
        each
        for each in removal_blockers(worktree)
        if each.rstrip("/") not in planned
        and (_is_scratch(each) or _stray(worktree, each) is not None)
    ]
    total_bytes = total_files = 0
    kept: list[str] = []
    for plan in plans:
        again = _scan_regenerable(worktree, plan.name)
        if stale or isinstance(again, str) or again != plan:
            kept.append(plan.name)
            continue
        try:
            for relative, size in plan.files:
                (worktree / relative).unlink()
                total_bytes += size
                total_files += 1
            for relative in plan.links:
                (worktree / relative).unlink()
                total_files += 1
            for relative in sorted(plan.dirs, key=lambda each: each.count("/"), reverse=True):
                (worktree / relative).rmdir()
        except OSError as exc:
            _LOG.warning("%s: not fully deleted: %s", plan.name, exc)
            kept.append(plan.name)
    return total_bytes, total_files, tuple(kept)


@dataclass(frozen=True)
class Disposal:
    """``deleted`` only when the leftovers are gone; ``lines`` are printed as given.

    ``offered`` is a dry run's pass: every refusal the delete reads was read and none
    applied, so the same call without ``dry_run`` would delete.
    """

    deleted: bool
    lines: tuple[str, ...]
    offered: bool = False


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


@dataclass(frozen=True)
class _Planned:
    """One scratch inode the TTL verdict listed: what it was, to be checked again at its delete."""

    path: str
    is_dir: bool
    mtime_ns: int
    size: int


def _scratch_expired(
    worktree: Path,
    scratch: ScratchConfig | None,
    now: float | None,
    run_fn: Callable[..., Any] = run_git,
) -> bool:
    """True when the scratch root is absent, or every entry in it is past the TTL and DISPOSABLE."""
    return _expired_scratch(worktree, scratch, now, run_fn=run_fn) is not None


def scratch_keeper(
    worktree: Path,
    scratch: ScratchConfig | None,
    now: float | None = None,
    *,
    run_fn: Callable[..., Any] = run_git,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
) -> str | None:
    """The words saying scratch keeps ``worktree``, or None when scratch keeps nothing.

    The same verdict :func:`dispose_leftovers` gives (``_expired_scratch``), so a report
    can name the keeper the disposal would name, ahead of the leftovers it would delete.
    An entry past its TTL that the scratch sweep does not judge DISPOSABLE is named with
    its verdict and first reason.
    """
    planned = _ttl_expired_scratch(worktree, scratch, now)
    if planned is not None:
        hold = _verdict_hold(worktree, scratch, now, planned, run_fn, process_cwds)
        return None if hold is None else f"{_SCRATCH_RELATIVE}/ is kept: {hold}"
    ttl = None
    if scratch is not None:
        try:
            ttl = scratch.ttl_hours_for(_SCRATCH_TTL_KEY)
        except ValueError as exc:
            log_and_continue(
                _LOG, exc, reason=f"{worktree}: the scratch TTL is unusable, so it is not named"
            )
    if ttl is None:
        return f"{_SCRATCH_RELATIVE}/ is kept: its TTL never expires, or it holds a symlink"
    return f"{_SCRATCH_RELATIVE}/ is inside its {ttl:g}h TTL (or holds a symlink or keep marker)"


def _marker_only_session(name: str, nodes: Sequence[Node]) -> bool:
    """True for a session directory ``s-*`` holding nothing but its own manifest.

    The hooks write the manifest themselves, so a session that never produced anything
    else is not work, whatever its age. Any other file in it keeps the TTL rule.
    """
    return name.startswith("s-") and {node.path for node in nodes} == {
        name,
        f"{name}/{MANIFEST_NAME}",
    }


def _top_level_groups(planned: Sequence[_Planned]) -> dict[str, set[str]]:
    """The planned paths grouped by the top-level scratch entry they sit in."""
    groups: dict[str, set[str]] = {}
    for item in planned:
        groups.setdefault(item.path.split("/", 1)[0], set()).add(item.path)
    return groups


def _entry_hold(
    name: str, paths: set[str], rows: Mapping[str, Any], sessions: Mapping[str, Any]
) -> str | None:
    """Why entry ``name`` is not DISPOSABLE by the sweep's verdict, or None when it is."""
    from claude_code_hooks_daemon.core.scratch_session import is_session_dir_name
    from claude_code_hooks_daemon.core.scratch_verdict import Verdict

    if is_session_dir_name(name):
        if paths == {name, f"{name}/{MANIFEST_NAME}"}:
            return None
        sub = sessions.get(name)
        if sub is None:
            return f"{name} has no verdict from the scratch sweep"
        judged = [(f"{name}/{row.name}", row) for row in sub.rows]
    else:
        judged = [(name, rows[name])] if name in rows else []
    if not judged:
        return f"{name} has no verdict from the scratch sweep"
    for label, row in judged:
        if row.verdict != Verdict.DISPOSABLE:
            reason = f" ({row.reasons[0]})" if row.reasons else ""
            return f"{label} is {row.verdict.value}{reason}"
    return None


def _verdict_hold(
    worktree: Path,
    scratch: ScratchConfig | None,
    now: float | None,
    planned: Sequence[_Planned],
    run_fn: Callable[..., Any],
    process_cwds: Callable[[], Mapping[int, Path]] | None,
) -> str | None:
    """Why the scratch sweep's verdict keeps the planned entries, or None when all are DISPOSABLE.

    The worktree's own scratch root is classified through the sweep pipeline
    (:meth:`ScratchSources.classify`) as an evacuation: young repositories are judged,
    an unreadable git pointer is a note, and the main checkout's background record is
    read too. A classification that cannot run or does not finish keeps everything,
    because removal is permanent.
    """
    if not planned or scratch is None:
        return None
    from claude_code_hooks_daemon.core import scratch_sweep
    from claude_code_hooks_daemon.core.scratch_apply import (
        ScratchSources,
        delete_refusal,
        project_config,
    )
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
    from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
    from claude_code_hooks_daemon.utils.git_repo import GitRepo

    found = GitRepo.resolve_for(worktree)
    if found is None:
        return "git could not name the main checkout, so no scratch verdict was read"
    main = found.main_worktree_root()
    try:
        config = project_config(main)
    except (OSError, ValueError) as exc:
        log_and_continue(
            _LOG,
            exc,
            reason=f"merged_worktree_disposal: the project config of {main} is unreadable, so "
            "scratch is kept",
        )
        return "the project config could not be read, so no scratch verdict was read"
    config = config.model_copy(update={"scratch": scratch})
    moment = now if now is not None else _now()
    # Liveness is judged by the disposal itself at the delete (:func:`live_refusal`), from
    # the readable process map. The verdict is read from that same map, so an own-uid
    # process a non-root host cannot read does not turn every due entry STUCK.
    from claude_code_hooks_daemon.core.worktree_reaping import default_process_cwds

    sources = ScratchSources(
        repo=worktree,
        config=config,
        budget_seconds=_SCRATCH_WALK_SECONDS,
        max_inodes=_REPO_WALK_BUDGET,
        scandir=os.scandir,
        wall_clock=lambda: moment,
        budget_clock=time.monotonic,
        process_cwds=process_cwds or default_process_cwds,
        git_runner=run_fn,
        store_checkout=main,
        extra_background=(get_untracked_dir(main) / "background-processes.jsonl",),
        classify_young_repos=True,
        evacuating=True,
    )
    sweep_root = resolve_sweep_root(
        worktree / _SCRATCH_RELATIVE,
        project_root=worktree,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    refusal = delete_refusal(sweep_root)
    if refusal:
        return f"the scratch sweep refuses the root: {refusal}"
    try:
        report = sources.classify(sweep_root)
    except Exception as exc:  # A failed classification keeps this worktree only.
        log_and_continue(
            _LOG,
            exc,
            reason=f"merged_worktree_disposal: the scratch classification of {worktree} failed, "
            "so scratch is kept",
        )
        return f"the scratch classification failed ({type(exc).__name__}), so scratch is kept"
    blocking = scratch_sweep.blocking_reasons(report)
    if blocking:
        return "the scratch classification is incomplete: " + "; ".join(blocking)
    rows = {row.name: row for row in report.rows}
    sessions = {Path(sub.root).name: sub for sub in report.sessions}
    for name, paths in _top_level_groups(planned).items():
        hold = _entry_hold(name, paths, rows, sessions)
        if hold is not None:
            return hold
    return None


def _expired_scratch(
    worktree: Path,
    scratch: ScratchConfig | None,
    now: float | None,
    *,
    run_fn: Callable[..., Any] = run_git,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
) -> tuple[_Planned, ...] | None:
    """The scratch inodes to delete: past the TTL and DISPOSABLE by the sweep, else None.

    :func:`_ttl_expired_scratch` lists what the TTL allows; each entry among them must
    also be judged DISPOSABLE by the scratch sweep (:func:`_verdict_hold`), or all is kept.
    """
    planned = _ttl_expired_scratch(worktree, scratch, now)
    if planned is None:
        return None
    hold = _verdict_hold(worktree, scratch, now, planned, run_fn, process_cwds)
    if hold is not None:
        _LOG.info("%s: scratch kept: %s", worktree, hold)
        return None
    return planned


def _ttl_expired_scratch(
    worktree: Path, scratch: ScratchConfig | None, now: float | None
) -> tuple[_Planned, ...] | None:
    """The exact scratch inodes past the TTL (empty when there is none), or None to keep all.

    Age is the sweep's own clock (:func:`entry_age`): the newer of an entry's newest
    mtime and its root's ctime, so a copy that restored old mtimes is not expired. The
    TTL is the sweep's (``ttl_hours_for("scratch")``) from the running project's
    ``scratch`` config; without one the scratch is kept. A TTL of "never", a malformed
    TTL, an entry newer than the TTL, a keep marker anywhere inside, a symlinked root, a
    symlink or special file anywhere inside, a nested git marker or an entry the walk
    could not finish means keep. This never raises.
    """
    root = worktree / _SCRATCH_RELATIVE
    if not os.path.lexists(root):
        return ()
    if scratch is None:
        _LOG.warning("%s: no scratch config given, scratch kept", worktree)
        return None
    try:
        ttl_hours = scratch.ttl_hours_for(_SCRATCH_TTL_KEY)
    except ValueError as exc:
        log_and_continue(
            _LOG,
            exc,
            reason=f"merged_worktree_disposal: the scratch TTL of {worktree} is unusable, so "
            "scratch is kept",
        )
        return None
    if ttl_hours is None or root.is_symlink():
        return None
    moment = now if now is not None else _now()
    budget = WalkBudget(seconds=_SCRATCH_WALK_SECONDS, max_inodes=_REPO_WALK_BUDGET)
    names = list_entries(root)
    if not names.complete:
        return None
    planned: list[_Planned] = []
    for name in names.value:
        walk = walk_entry(root, name, now=moment, budget=budget)
        stats = walk.value
        if (
            not walk.complete
            or stats.special_files
            or any(Path(node.path).name == KEEP_MARKER for node in stats.nodes)
            or any(node.kind not in (NodeKind.FILE, NodeKind.DIRECTORY) for node in stats.nodes)
        ):
            return None
        if not _marker_only_session(name, stats.nodes):
            age = entry_age(
                stats,
                now=moment,
                ttl_hours=ttl_hours,
                max_lifetime_hours=scratch.max_lifetime_hours,
            )
            if not age.due:
                return None
        for node in stats.nodes:
            try:
                info = os.lstat(root / node.path)
            except OSError as exc:
                log_and_continue(
                    _LOG,
                    exc,
                    reason=f"merged_worktree_disposal: {root / node.path} could not be read, so "
                    "scratch is kept",
                )
                return None
            planned.append(
                _Planned(node.path, node.kind == NodeKind.DIRECTORY, info.st_mtime_ns, info.st_size)
            )
    return tuple(planned)


def _delete_planned(
    worktree: Path, planned: Sequence[_Planned]
) -> tuple[int, int, tuple[str, ...]]:
    """Delete exactly the listed scratch inodes: ``(bytes, files, kept paths)``.

    Each is read again just before its delete: it must still be a file (or directory) of
    the listed kind, not a symlink, with the mtime the verdict saw, and nothing named
    ``.git``. A directory goes only once empty, so a note written inside it afterwards
    keeps it. A directory is never listed afresh to delete what is new in it.
    """
    root = worktree / _SCRATCH_RELATIVE
    resolved = root.resolve()
    total_bytes = total_files = 0
    kept: list[str] = []
    for item in sorted(planned, key=lambda each: each.path.count("/"), reverse=True):
        target = root / item.path
        parent = target.parent.resolve()
        try:
            info = os.lstat(target)
        except FileNotFoundError as exc:
            log_and_continue(
                _LOG,
                exc,
                reason=f"merged_worktree_disposal: {target} is already gone, so there is "
                "nothing to delete",
                level=logging.DEBUG,
            )
            continue
        except OSError:
            kept.append(item.path)
            continue
        same = (
            not stat.S_ISLNK(info.st_mode)
            and stat.S_ISDIR(info.st_mode) == item.is_dir
            and (item.is_dir or info.st_mtime_ns == item.mtime_ns)
            and ".git" not in Path(item.path).parts
            and path_is_relative_to(parent, resolved)
        )
        if not same:
            kept.append(item.path)
            continue
        fd = open_dir(parent)
        try:
            if item.is_dir:
                os.rmdir(target.name, dir_fd=fd)
            else:
                delete_unarchived(fd, target.name)
                total_bytes += item.size
                total_files += 1
        except OSError as exc:
            if not item.is_dir or exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                _LOG.warning("%s: not deleted: %s", target, exc)
            kept.append(item.path)
        except (RemoveRefused, ValueError) as exc:
            _LOG.warning("%s: not deleted: %s", target, exc)
            kept.append(item.path)
        finally:
            os.close(fd)
    return total_bytes, total_files, tuple(kept)


def _remove_empty_parents(worktree: Path) -> None:
    """Remove ``untracked/scratch`` and then ``untracked`` when each is empty; never otherwise."""
    for relative in (_SCRATCH_RELATIVE, str(Path(_SCRATCH_RELATIVE).parent)):
        try:
            (worktree / relative).rmdir()
        except OSError as exc:
            log_and_continue(
                _LOG,
                exc,
                reason=f"merged_worktree_disposal: {relative} is not an empty directory, so it "
                "and its parent stay",
                level=logging.DEBUG,
            )
            break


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


def _is_scratch(entry: str) -> bool:
    """True when ``entry`` is the scratch root or lies under it."""
    relative = entry.rstrip("/")
    return relative == _SCRATCH_RELATIVE or relative.startswith(f"{_SCRATCH_RELATIVE}/")


def non_scratch_blocker(worktree: Path, blockers: Sequence[str]) -> str | None:
    """The first blocker that is neither scratch nor regenerable output, or None.

    ``blockers`` are what :func:`worktree_blockers` reports: modified tracked paths,
    untracked paths and ignored paths outside the regenerable globs. Only scratch
    (judged by its TTL) and :func:`builtin_regenerable` output may go with a merged
    worktree; any other one is kept. A collapsed directory (``src/``) is judged by what
    it holds.

    ``untracked/`` itself is the collapsed form git status gives an untracked directory
    that holds scratch; whatever else it holds is refused by :func:`_tracked_clean`,
    and an ignored ``untracked/`` is always listed by its children.
    """
    parent = f"{_SCRATCH_RELATIVE.split('/')[0]}/"
    return next(
        (
            each
            for each in blockers
            if each not in (parent, f"{_SCRATCH_RELATIVE}/") and _stray(worktree, each) is not None
        ),
        None,
    )


def default_merged_commit_proof(
    config: BranchesConfig,
    default: str,
    *,
    run_fn: Callable[..., Any] = run_git,
    live_fn: Callable[[Path, str], Mapping[str, str] | None] | None = None,
) -> Callable[[Path, str], str | None]:
    """A proof, read at the moment of use, that a commit is finished work.

    The returned callable takes a repository path and a commit and gives the reason the
    commit is NOT proven, or None. The commit must be an ancestor of ``refs/remotes/<remote>/<default>``, or of the remote
    copy of a declared integration line (owner ruling Q33: a merge into a declared line
    is finished work), and the ref that holds it must equal the live tip of that branch
    (one ``ls-remote``; unread means unproven). An undeclared line proves nothing.
    """
    from claude_code_hooks_daemon.core.branch_delete_decision import live_heads
    from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob

    if live_fn is None:
        live_fn = live_heads
    prefix = f"refs/remotes/{config.remote}/"
    target = f"{prefix}{default}"

    def line_targets(worktree: Path) -> list[str]:
        """The remote copies of the declared integration lines, by branch name."""
        if not config.integration_lines:
            return []
        listed = run_fn(worktree, "for-each-ref", "--format=%(refname)", prefix)
        if listed.returncode != 0:
            return []
        names = (line.strip()[len(prefix) :] for line in listed.stdout.splitlines())
        return [
            name
            for name in names
            if name and name != default and matches_any_glob(name, config.integration_lines)
        ]

    def holding_line(worktree: Path, sha: str) -> str | None:
        """The declared line whose live remote copy holds ``sha``; None when none does."""
        holders = [
            name
            for name in line_targets(worktree)
            if run_fn(worktree, "merge-base", "--is-ancestor", sha, f"{prefix}{name}").returncode
            == 0
        ]
        if not holders:
            return None
        live = live_fn(worktree, config.remote)
        if live is None:
            return None
        for name in holders:
            copy = run_fn(worktree, "rev-parse", "--verify", "--quiet", f"{prefix}{name}")
            if copy.returncode == 0 and live.get(name) == copy.stdout.strip():
                return name
        return None

    def prove_commit(worktree: Path, sha: str) -> str | None:
        ancestor = run_fn(worktree, "merge-base", "--is-ancestor", sha, target)
        if ancestor.returncode == 1:
            if holding_line(worktree, sha) is not None:
                return None
            return (
                f"its HEAD is not merged into {target} nor into the live remote copy "
                "of a declared integration line"
            )
        if ancestor.returncode != 0:
            return f"git could not compare its HEAD with {target}"
        target_tip = run_fn(worktree, "rev-parse", "--verify", "--quiet", target)
        if target_tip.returncode != 0 or not target_tip.stdout.strip():
            return f"{target} could not be read"
        live = live_fn(worktree, config.remote)
        if live is None:
            return "the remote could not be read live, so the live default is unknown"
        if live.get(default) != target_tip.stdout.strip():
            return f"{target} is not the live {default}; fetch before merged work is disposed of"
        return None

    return prove_commit


def default_merged_proof(
    config: BranchesConfig,
    default: str,
    *,
    run_fn: Callable[..., Any] = run_git,
    live_fn: Callable[[Path, str], Mapping[str, str] | None] | None = None,
    ledger_fn: Callable[[Path, str], str | None] | None = None,
) -> Callable[[Path], str | None]:
    """A proof, read at the moment of deletion, that a worktree's HEAD is finished work.

    The returned callable gives the reason a worktree is NOT proven, or None: its HEAD
    must pass :func:`default_merged_commit_proof`, or be covered by a recorded no-value
    removal (#696, :mod:`conceded_removals`: HEAD equal to or an ancestor of the judged
    tip; a branch worktree counts only a removal of its own branch). A worktree on the
    default is never proven.

    A worktree on an integration line (#962) is proven only when its HEAD is merged into
    the live default itself, never by a line's own copy, AND ``ledger_fn`` (the
    active-wip ledger, :func:`~claude_code_hooks_daemon.core.active_wip.ledger_refusal`)
    does not hold the branch. A line cut a moment ago already has the default's tip, so
    the ledger is what keeps an open line; Step 13 of a release clears it.
    """
    from claude_code_hooks_daemon.core.conceded_removals import conceded_removal_fn
    from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob

    if ledger_fn is None:
        from claude_code_hooks_daemon.core.active_wip import ledger_refusal

        def active_wip_ledger(worktree: Path, branch: str) -> str | None:
            return ledger_refusal(worktree, branch, remote=config.remote)

        ledger_fn = active_wip_ledger

    prove_commit = default_merged_commit_proof(config, default, run_fn=run_fn, live_fn=live_fn)
    prove_on_default = default_merged_commit_proof(
        config.model_copy(update={"integration_lines": []}),
        default,
        run_fn=run_fn,
        live_fn=live_fn,
    )

    def prove(worktree: Path) -> str | None:
        head = run_fn(worktree, "symbolic-ref", "--quiet", "--short", "HEAD")
        # Exit 1 alone says HEAD is not a symbolic ref (detached); an error or a timeout
        # says nothing about the branch, so it cannot skip the default/line refusal.
        if head.returncode not in (0, _NOT_A_SYMBOLIC_REF):
            return "git could not say which branch its HEAD is on"
        branch = head.stdout.strip() if head.returncode == 0 else None
        if branch is not None and branch == default:
            return f"its branch {branch} is the default"
        tip = run_fn(worktree, "rev-parse", "--verify", "--quiet", "HEAD")
        if tip.returncode != 0 or not tip.stdout.strip():
            return "its HEAD could not be read"
        if branch is not None and matches_any_glob(branch, config.integration_lines):
            on_default = prove_on_default(worktree, tip.stdout.strip())
            if on_default is not None:
                return f"its branch {branch} is an integration line and {on_default}"
            held = ledger_fn(worktree, branch)
            if held is not None:
                return f"its branch {branch} is an integration line held open: {held}"
            return None
        unproven = prove_commit(worktree, tip.stdout.strip())
        if unproven is None:
            return None
        conceded = conceded_removal_fn(worktree, config, run_fn=run_fn)(tip.stdout.strip(), branch)
        return None if conceded is not None else unproven

    return prove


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
    if non_scratch_blocker(worktree, blockers) is not None:
        return False
    if not _tracked_clean(worktree, run_fn):
        return False
    if not _scratch_expired(worktree, scratch, now, run_fn):
        return False
    found = _leftovers(worktree, run_fn)
    if found is None:
        return False
    leftovers = _with_scratch(worktree, found)
    if _marker_at(worktree):
        return False
    if any(_kept_leftover(worktree, each) for each in leftovers):
        return False
    if _nested_repository(worktree, leftovers) is not None:
        return False
    return not isinstance(_regenerable_plans(worktree, leftovers), str)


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


def _stray(worktree: Path, entry: str) -> str | None:
    """The first path under ``entry`` that is not scratch.

    Git lists an ignored directory as one entry, so one that is not scratch is opened
    and each child judged; an unreadable directory counts as a stray.
    """
    relative = entry.rstrip("/")
    if _is_scratch(entry) or builtin_regenerable(worktree, entry):
        return None
    target = worktree / relative
    if not entry.endswith("/") or target.is_symlink() or not target.is_dir():
        return entry
    try:
        children = sorted(each.name for each in target.iterdir())
    except OSError as exc:
        _LOG.warning("%s: unreadable, kept: %s", target, exc)
        return entry
    for child in children:
        suffix = "/" if (target / child).is_dir() and not (target / child).is_symlink() else ""
        found = _stray(worktree, f"{relative}/{child}{suffix}")
        if found is not None:
            return found
    return None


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
    prove_merged: Callable[[Path], str | None],
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    run_fn: Callable[..., Any] = run_git,
    now: float | None = None,
    scratch: ScratchConfig | None = None,
    dry_run: bool = False,
) -> Disposal:
    """Delete ``worktree``'s disposable output and expired scratch; one event line when it does.

    ``prove_merged`` is read here, immediately before the first delete and after every
    read of the tree, so a plan gone stale cannot delete anything: it gives the reason
    the worktree is not merged into the default (see :func:`default_merged_proof`), or
    None. Any ignored or untracked path that is not scratch
    keeps the worktree.

    ``dry_run`` reads every refusal, the merge proof included, and stops before the
    first delete, so a dry run and a delete give one verdict (#962).
    """
    name = worktree.name
    refusal = _refusal(worktree, process_cwds, run_fn)
    listed = _leftovers(worktree, run_fn)
    leftovers = None if listed is None else _with_scratch(worktree, listed)
    if refusal is None and leftovers is None:
        refusal = "git could not list the leftovers"
    if refusal is None:
        stray = next(
            (odd for each in leftovers or () if (odd := _stray(worktree, each)) is not None),
            None,
        )
        if stray is not None:
            refusal = f"{stray} is neither disposable output nor scratch"
    if refusal is None and (
        _marker_at(worktree) or any(_kept_leftover(worktree, each) for each in leftovers or ())
    ):
        refusal = f"a {KEEP_MARKER} marker is inside it"
    if refusal is None and leftovers is not None:
        nested = _nested_repository(worktree, leftovers)
        if nested is not None:
            refusal = (
                f"leftover {nested} holds a git repository, whose commits may exist nowhere "
                "else: move or push it first"
            )
    planned = (
        _expired_scratch(worktree, scratch, now, run_fn=run_fn, process_cwds=process_cwds)
        if refusal is None
        else None
    )
    if refusal is None and planned is None:
        refusal = (
            "scratch is inside its time-to-live, its TTL never expires, it holds a symlink, "
            "or the scratch sweep does not judge every entry DISPOSABLE"
        )
    regenerable: tuple[_Regenerable, ...] = ()
    if refusal is None and leftovers is not None:
        scanned = _regenerable_plans(worktree, leftovers)
        if isinstance(scanned, str):
            refusal = f"regenerable output is not safe to delete: {scanned}"
        else:
            regenerable = scanned
    if refusal is None:
        # Last: the merge is proved after every read of the tree, so nothing that follows
        # the proof but the deletes themselves can go stale.
        unproven = prove_merged(worktree)
        if unproven is not None:
            refusal = f"it is not proven merged into the default: {unproven}"
    if refusal is not None or leftovers is None:
        return Disposal(False, (f"KEEP    {name}: leftovers not deleted: {refusal}",))
    if dry_run:
        return Disposal(False, (_OFFER_LINE.format(name=name),), offered=True)
    total_bytes, total_files, kept = _delete_planned(worktree, planned or ())
    regen_bytes, regen_files, regen_kept = _delete_regenerable(worktree, regenerable)
    total_bytes += regen_bytes
    total_files += regen_files
    kept = (*kept, *regen_kept)
    _remove_empty_parents(worktree)
    if kept:
        if total_files:
            _append_deleted_event(events_path, worktree, total_bytes, total_files, now)
        return Disposal(
            False,
            (
                f"KEEP    {name}: {len(kept)} leftover path(s) changed or gained content after "
                f"the verdict, first {kept[0]}",
            ),
        )
    _append_deleted_event(events_path, worktree, total_bytes, total_files, now)
    return Disposal(
        True,
        (
            f"DELETED  {name}: {total_files} untracked leftover file(s), {total_bytes} bytes "
            "(permanent, merged worktree)",
        ),
    )


def _append_deleted_event(
    events_path: Path, worktree: Path, total_bytes: int, total_files: int, now: float | None
) -> None:
    """One event line for the scratch a disposal deleted."""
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
