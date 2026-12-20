"""Dispose of a finished linked worktree's own scratch, so it can be removed (GitHub #596).

``hooks-daemon scratch retire --worktree <path>``. A linked worktree's ``untracked/scratch``
is judged NOW with the sweep's own verdicts (``scratch_sweep``, ``scratch_repos``,
``scratch_references``, ``scratch_liveness``): the TTL and the minimum age do not apply, because
the worktree is finished. Only an entry the sweep proves DISPOSABLE is deleted, through
``run_scratch_deletion`` and only inside that worktree's own scratch root; everything else is
kept and reported with its reason. Two things go beyond the sweep:

* A session directory left holding only the daemon's own bookkeeping files is removed.
* An entry whose names look like a credentials store is deleted whole WITHOUT being read: it is
  found by names alone (``scandir`` and ``lstat``, never ``open``), is never hashed by the
  sweep, and is only ever named by its top-level ``session/entry`` in the output.

What still blocks a plain ``git worktree remove`` is returned in ``remaining``.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import logging
import os
import stat
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    SCRATCH_SWEEP_DEFAULT_SECONDS,
    ScratchSources,
    delete_refusal,
    project_config,
    scratch_relative_root,
)
from claude_code_hooks_daemon.core.scratch_retire import (
    _Root,
    delete_entries,
    held_description,
    judge_scratch_root,
)
from claude_code_hooks_daemon.core.scratch_session import is_session_dir_name
from claude_code_hooks_daemon.core.scratch_sweep import (
    EntryRow,
    SweepReport,
    container_file,
    pending_verdict,
)
from claude_code_hooks_daemon.core.scratch_verdict import Verdict, keep_marker_present
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The ``reason`` the disposal event line carries.
DISPOSE_EVENT_REASON: Final[str] = "worktree-dispose"

#: Names, matched case-insensitively against each component, that mark a credentials store.
CREDENTIAL_NAME_GLOBS: Final[tuple[str, ...]] = (
    "credential*",
    ".aws",
    ".ssh",
    ".gnupg",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    ".env",
    ".env.*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*.token",
    "token",
    "tokens",
)
#: The most nodes one entry's name scan visits; past it the entry is left to the sweep's verdict.
CREDENTIAL_SCAN_MAX_NODES: Final[int] = 100_000
_PROBE_NAME: Final[str] = "an-ordinary-scratch-entry"


@dataclass(frozen=True)
class DisposeLine:
    """What happened to one entry; ``disposed`` is also True for a dry run's "would dispose"."""

    entry: str
    disposed: bool
    text: str


@dataclass(frozen=True)
class DisposeResult:
    """One line for each entry judged, and what still blocks a plain worktree removal."""

    lines: tuple[DisposeLine, ...]
    #: Paths ``branch_cleanup.removal_blockers`` still lists once the disposal is done.
    remaining: tuple[str, ...] = ()

    @property
    def refused(self) -> bool:
        """True when any entry was kept (or the worktree itself was refused)."""
        return any(not line.disposed for line in self.lines)


def _refused(entry: str, why: str) -> DisposeResult:
    return DisposeResult((DisposeLine(entry, False, f"refused: {why}"),))


def _worktree_problem(
    repo: Path, worktree: Path, git_runner: Callable[..., Any] | None
) -> tuple[str, Path]:
    """``("", main checkout)`` for a registered, live, linked worktree of ``repo``; else ``(why, repo)``."""
    from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git

    listing = (git_runner or run_git)(repo, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return f"git worktree list failed: {listing.stderr.strip()}", repo
    records = parse_worktree_porcelain(listing.stdout)
    if not records:
        return "git lists no worktrees", repo
    main = records[0].path
    target = worktree.resolve()
    if target == main.resolve():
        return f"{worktree} is the main checkout, not a linked worktree", main
    found = next((each for each in records[1:] if each.path.resolve() == target), None)
    if found is None:
        return f"{worktree} is not a registered linked worktree of {repo}", main
    if found.prunable:
        return f"{worktree} is marked prunable by git", main
    return "", main


@dataclass
class _NameScan:
    """What a names-only walk of one entry found."""

    credentials: bool = False
    git: bool = False
    complete: bool = True


def _scan_names(path: Path, patterns: tuple[str, ...]) -> _NameScan:
    """Walk ``path`` by names alone: ``scandir`` and ``lstat``, no file is ever opened or read."""
    from claude_code_hooks_daemon.utils.secret_file_matching import protected_among

    found = _NameScan()
    pending = [str(path)]
    visited = 0
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                children = [
                    (each.name, each.path, each.is_dir(follow_symlinks=False)) for each in listing
                ]
        except OSError:
            found.complete = False
            continue
        names = {name for name, _path, _is_dir in children}
        found.git = found.git or ".git" in names or {"HEAD", "objects"} <= names
        if not found.credentials:
            found.credentials = any(
                fnmatch.fnmatchcase(name.lower(), glob)
                for name in names
                for glob in CREDENTIAL_NAME_GLOBS
            ) or bool(patterns and protected_among([child for _n, child, _d in children], patterns))
        visited += len(children)
        if visited > CREDENTIAL_SCAN_MAX_NODES:
            found.complete = False
            return found
        pending.extend(child for _name, child, is_dir in children if is_dir)
    return found


def _protected_patterns(scratch_root: Path) -> tuple[str, ...]:
    """The secret guards' own patterns, unless they would match every path under this root."""
    from claude_code_hooks_daemon.utils.secret_file_matching import (
        protected_among,
        resolve_configured_patterns,
    )

    patterns = resolve_configured_patterns()
    if protected_among([str(scratch_root / _PROBE_NAME)], patterns):
        return ()
    return patterns


def _listing(directory: Path) -> list[tuple[str, bool]]:
    """``(name, is a real directory)`` of each child of ``directory``; empty when unreadable."""
    try:
        with os.scandir(directory) as listing:
            return [(each.name, each.is_dir(follow_symlinks=False)) for each in listing]
    except OSError as exc:
        # Nothing is deleted on the strength of an empty answer: ``rmdir`` and the sweep's own
        # listing both refuse a directory that holds anything.
        log_and_continue(logger, exc, reason=f"{directory.name}: not listed, treated as empty")
        return []


def _containers(root: Path) -> list[Path]:
    """The real session directories directly under ``root``."""
    return [
        root / name
        for name, is_dir in sorted(_listing(root))
        if is_dir and is_session_dir_name(name)
    ]


def _label(root: Path, directory: Path, name: str) -> str:
    return name if directory == root else f"{directory.name}/{name}"


def _holding_reason(sources: ScratchSources, directory: Path, name: str, root: Path) -> str:
    """Why ``name`` of ``directory`` is held now (a keep marker, a process); "" when nothing holds it."""
    from claude_code_hooks_daemon.core.scratch_archive_facts import entry_in_use

    if keep_marker_present(directory / name, root):
        return "keep marker"
    resolved, relative = scratch_relative_root(sources, _Root(directory))
    sources.discard_shared_reading()
    in_use = entry_in_use(
        name,
        root=resolved,
        relative_root=relative,
        reading=sources.cwds(),
        background=sources.background(),
    )
    return "in use" if in_use else ""


def _credentials_pass(
    sources: ScratchSources, root: Path, *, dry_run: bool
) -> tuple[list[DisposeLine], frozenset[str]]:
    """Dispose of credentials-looking entries by name alone; returns lines and the paths to hide.

    An entry that is a link, holds a repository marker anywhere, or whose scan could not finish
    is left to the sweep's verdicts. Nothing inside an entry is ever printed.
    """
    patterns = _protected_patterns(root)
    lines: list[DisposeLine] = []
    hidden: set[str] = set()
    places = [root, *_containers(root)]
    for directory in places:
        for name, is_dir in sorted(_listing(directory)):
            if container_file(name) or (directory == root and is_session_dir_name(name) and is_dir):
                continue
            path = directory / name
            if path.is_symlink():
                continue
            scan = _scan_names(path, patterns) if is_dir else _file_scan(name, patterns, path)
            if not scan.credentials or scan.git or not scan.complete:
                continue
            hidden.add(str(path))
            label = _label(root, directory, name)
            lines.append(_credentials_line(sources, root, directory, name, label, dry_run))
    return lines, frozenset(hidden)


def _file_scan(name: str, patterns: tuple[str, ...], path: Path) -> _NameScan:
    from claude_code_hooks_daemon.utils.secret_file_matching import protected_among

    by_name = any(fnmatch.fnmatchcase(name.lower(), glob) for glob in CREDENTIAL_NAME_GLOBS)
    return _NameScan(
        credentials=by_name or bool(patterns and protected_among([str(path)], patterns))
    )


def _credentials_line(
    sources: ScratchSources, root: Path, directory: Path, name: str, label: str, dry_run: bool
) -> DisposeLine:
    held = _holding_reason(sources, directory, name, root)
    if held:
        return DisposeLine(label, False, f"kept, credentials-looking but {held}")
    if dry_run:
        return DisposeLine(label, True, "would dispose (credentials-looking, not read)")
    why = delete_entries(sources, directory, [name], {}, reason=DISPOSE_EVENT_REASON)[name]
    if why:
        return DisposeLine(label, False, f"kept, credentials-looking but {why}")
    return DisposeLine(label, True, "disposed (credentials-looking, deleted unread, permanent)")


def _hiding_scandir(real: Callable[[str], Any], hidden: frozenset[str]) -> Callable[[str], Any]:
    """``real`` with the ``hidden`` paths left out of every listing, so the sweep never reads them."""
    if not hidden:
        return real

    @contextmanager
    def listing(path: str) -> Iterator[list[Any]]:
        with real(path) as entries:
            yield [each for each in entries if str(Path(path) / each.name) not in hidden]

    return listing


#: Said of a held entry whose repository's object store no proof covered.
_OWN_COMMITS = (
    "a nested repository's objects are unproved, most likely commits of its own that "
    "no project history holds (or more tips than can be proved)"
)


def _held_text(row: EntryRow) -> str:
    """Why a row is kept; names the repository's own commits when its objects were held back.

    This route releases the object store of a repository whose every tip the project holds,
    so an UNCERTAIN entry holding a repository most likely has something the project lacks.
    A TTL-held row does not carry the underlying judgement's reasons, so this is a likelihood.
    """
    text = held_description(row)
    if row.git_markers and pending_verdict(row) is Verdict.UNCERTAIN:
        return f"{text}; {_OWN_COMMITS}"
    return text


def _dispose_rows(
    sources: ScratchSources,
    root: Path,
    directory: Path,
    rows: Sequence[EntryRow],
    *,
    dry_run: bool,
) -> list[DisposeLine]:
    """Judge ``rows`` of ``directory``; delete the DISPOSABLE ones, keep (and explain) the rest."""
    lines: list[DisposeLine] = []
    deletable: list[str] = []
    holders = {row.name: row.releasable_worktrees for row in rows if row.releasable_worktrees}
    for row in rows:
        label = _label(root, directory, row.name)
        if not row.walk_complete or pending_verdict(row) is not Verdict.DISPOSABLE:
            lines.append(DisposeLine(label, False, f"kept, {_held_text(row)}"))
        elif dry_run:
            lines.append(DisposeLine(label, True, f"would dispose {label}"))
        else:
            deletable.append(row.name)
    if deletable:
        outcome = delete_entries(
            sources, directory, deletable, holders, reason=DISPOSE_EVENT_REASON
        )
        for name, why in outcome.items():
            label = _label(root, directory, name)
            if why:
                lines.append(DisposeLine(label, False, f"kept, {why}"))
            else:
                lines.append(DisposeLine(label, True, f"disposed {label} (deleted, permanent)"))
    return lines


def _session_lines(
    sources: ScratchSources, root: Path, gone: frozenset[str], *, dry_run: bool
) -> list[DisposeLine]:
    """Remove each session directory left with only its own bookkeeping; say why another stays."""
    from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
    from claude_code_hooks_daemon.core.scratch_session import remove_empty_session_dir

    resolved, relative = scratch_relative_root(sources, _Root(root))
    lines: list[DisposeLine] = []
    for session in _containers(root):
        leftover = [
            name
            for name, _is_dir in _listing(session)
            if not container_file(name) and f"{session.name}/{name}" not in gone
        ]
        if leftover:
            continue
        sources.discard_shared_reading()
        if keep_marker_present(session, root):
            lines.append(
                DisposeLine(session.name, False, "kept, session directory has a keep marker")
            )
        elif sources.container_live(resolved, relative, session.name):
            lines.append(DisposeLine(session.name, False, "kept, session directory is in use"))
        elif dry_run:
            lines.append(
                DisposeLine(session.name, True, "would remove the empty session directory")
            )
        else:
            lines.append(
                _remove_session(sources, root, session, open_dir, remove_empty_session_dir)
            )
    return lines


def _remove_session(
    sources: ScratchSources,
    root: Path,
    session: Path,
    open_dir: Callable[[Path], int],
    remove: Callable[..., str],
) -> DisposeLine:
    resolved, relative = scratch_relative_root(sources, _Root(root))
    fd = open_dir(root)
    try:
        if _listing(session) == []:
            # Nothing at all (the entries went and there never was a manifest): ``rmdir`` alone
            # refuses a directory that gained anything since.
            os.rmdir(session.name, dir_fd=fd)
            return DisposeLine(session.name, True, "removed the empty session directory")
        why = remove(
            fd,
            session.name,
            born_before=sources.wall_clock() + 86_400.0,
            held=lambda: sources.container_live(resolved, relative, session.name),
        )
    except OSError as exc:
        return DisposeLine(
            session.name, False, f"kept, session directory: removal failed: {type(exc).__name__}"
        )
    finally:
        os.close(fd)
    if why:
        return DisposeLine(session.name, False, f"kept, session directory: {why}")
    return DisposeLine(session.name, True, "removed the empty session directory")


def _sections(report: SweepReport, root: Path) -> list[tuple[Path, Sequence[EntryRow]]]:
    """``(directory, rows)`` for the root's own entries and for each session directory's."""
    subs = {Path(sub.root).name: sub for sub in report.sessions}
    own = tuple(row for row in report.rows if row.name not in subs)
    return [(root, own), *((root / name, sub.rows) for name, sub in sorted(subs.items()))]


def dispose_worktree_scratch(
    repo: Path,
    worktree: Path,
    *,
    dry_run: bool = False,
    store_checkout: Path | None = None,
    budget_seconds: float = SCRATCH_SWEEP_DEFAULT_SECONDS,
    max_inodes: int = SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    scandir: Callable[[str], Any] = os.scandir,
    wall_clock: Callable[[], float] = time.time,
    budget_clock: Callable[[], float] = time.monotonic,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    git_runner: Callable[..., Any] | None = None,
    proc_root: Path | None = None,
    own_pid: int | None = None,
) -> DisposeResult:
    """Dispose of everything in ``worktree``'s own scratch that is proven to hold no value.

    Args:
        repo: The project root (any checkout of it); the worktree must be registered there.
        worktree: The finished linked worktree.
        dry_run: Judge and report; delete nothing and write no event.
        store_checkout: Where the disposal events go; the main checkout when None.
        budget_seconds: The classification walk's time budget.
        max_inodes: The classification walk's inode budget.
        scandir: The directory lister (tests).
        wall_clock: Wall clock, seconds (tests).
        budget_clock: Monotonic clock for the walk budget (tests).
        process_cwds: Replaces the process-table read (tests).
        git_runner: Replaces the git runner (tests).
        proc_root: Replaces ``/proc`` (tests).
        own_pid: Replaces this process's pid (tests).

    Returns:
        One line per entry judged (or one refusal line) and what still blocks a plain removal.
    """
    from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
    from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir

    problem, main = _worktree_problem(repo, worktree, git_runner)
    if problem:
        return _refused(str(worktree), problem)
    scratch = worktree / "untracked" / "scratch"
    try:
        info = os.lstat(scratch)
    except FileNotFoundError:
        return DisposeResult(())
    except OSError as exc:
        return _refused(str(worktree), f"untracked/scratch could not be read: {type(exc).__name__}")
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return _refused(
            str(worktree), "untracked/scratch is a link or not a directory: never followed"
        )
    try:
        config = project_config(repo)
    except (OSError, ValueError) as exc:
        return _refused(str(worktree), f"the project's config could not be read: {exc}")
    sweep_root = resolve_sweep_root(
        scratch,
        project_root=worktree,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    refusal = delete_refusal(sweep_root)
    if refusal:
        return _refused(str(worktree), refusal)
    root = Path(sweep_root.path)
    sources = ScratchSources(
        repo=worktree,
        config=config,
        budget_seconds=budget_seconds,
        max_inodes=max_inodes,
        scandir=scandir,
        wall_clock=wall_clock,
        budget_clock=budget_clock,
        process_cwds=process_cwds,
        git_runner=git_runner,
        store_checkout=store_checkout or main,
        extra_background=(get_untracked_dir(main) / "background-processes.jsonl",),
        classify_young_repos=True,
        retiring=True,
        proc_root=proc_root,
        own_pid=own_pid,
        release_landed_objects=True,
    ).with_shared_reading()
    lines, hidden = _credentials_pass(sources, root, dry_run=dry_run)
    judging = dataclasses.replace(sources, scandir=_hiding_scandir(scandir, hidden))
    report, why = judge_scratch_root(judging)
    if report is None:
        lines.append(DisposeLine(str(worktree), False, f"refused: {why}"))
        return DisposeResult(tuple(lines), _remaining(worktree, removal_blockers, dry_run))
    for directory, rows in _sections(report, root):
        lines.extend(_dispose_rows(sources, root, directory, rows, dry_run=dry_run))
    gone = frozenset(line.entry for line in lines if line.disposed)
    lines.extend(_session_lines(sources, root, gone, dry_run=dry_run))
    return DisposeResult(tuple(lines), _remaining(worktree, removal_blockers, dry_run))


def _remaining(
    worktree: Path, blockers: Callable[[Path], tuple[str, ...]], dry_run: bool
) -> tuple[str, ...]:
    """What still blocks a plain removal; a dry run changed nothing, so it reports none."""
    return () if dry_run else blockers(worktree)
