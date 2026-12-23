"""Dispose of a finished linked worktree's own scratch, so it can be removed (GitHub #596).

``hooks-daemon scratch retire --worktree <path>``. A linked worktree's ``untracked/scratch``
is judged NOW with the sweep's own verdicts (``scratch_sweep``, ``scratch_repos``,
``scratch_references``, ``scratch_liveness``): the TTL and the minimum age do not apply, because
the worktree is finished. Only an entry the sweep proves DISPOSABLE is deleted, through
``run_scratch_deletion`` and only inside that worktree's own scratch root; everything else is
kept and reported with its reason. Two things go beyond the sweep:

* A session directory left holding only the daemon's own bookkeeping files is removed.
* A credentials-looking PATH is taken as disposable without being read: a file or folder the
  secret guards protect (shipped patterns plus the project's own ``protected_paths``), or a
  folder named like a credentials store (:data:`CREDENTIAL_STORE_DIRS`).
  It is found by names alone (``scandir`` and ``lstat``, never ``open``) and is hidden from the
  sweep, so nothing opens or hashes it. The REST of its entry must still be proved DISPOSABLE
  by the sweep's usual proofs; when it is not, the whole entry is kept and named by its
  top-level ``session/entry`` only. A path that holds a repository marker or a keep marker is
  not taken this way: the sweep judges it as it would any other.

A session directory that is the caller's own, has a keep marker, or is live is never touched,
and a process working inside the worktree (outside its scratch entries) means it is not
finished: the disposal is refused. What still blocks a plain ``git worktree remove`` is
returned in ``remaining``.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import stat
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    SCRATCH_SWEEP_DEFAULT_SECONDS,
    ScratchSources,
    delete_refusal,
    project_config,
    registered_worktrees,
    scratch_relative_root,
)
from claude_code_hooks_daemon.core.scratch_liveness import PROC_ROOT
from claude_code_hooks_daemon.core.scratch_own_plain import newest_change_seconds
from claude_code_hooks_daemon.core.scratch_retire import (
    _delete_plain,
    _Root,
    _young_refusal,
    delete_entries,
    held_description,
    judge_scratch_root,
)
from claude_code_hooks_daemon.core.scratch_session import MANIFEST_NAME, is_session_dir_name
from claude_code_hooks_daemon.core.scratch_sweep import (
    EntryRow,
    SweepReport,
    container_file,
    pending_verdict,
)
from claude_code_hooks_daemon.core.scratch_verdict import Verdict, keep_marker_present
from claude_code_hooks_daemon.core.scratch_verdict_types import KEEP_MARKER
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)

#: The ``reason`` the disposal event line carries.
DISPOSE_EVENT_REASON: Final[str] = "worktree-dispose"

#: FOLDER names (matched case-insensitively) that clearly mean a credentials store. Anything
#: else is a credentials-looking path only when the secret guards' own patterns protect it:
#: a source file called ``credentials.py``, a ``credentials`` package or a folder of ``tokens``
#: is ordinary work, so its entry goes through the sweep's proofs like any other.
CREDENTIAL_STORE_DIRS: Final[frozenset[str]] = frozenset({".aws", ".ssh", ".gnupg"})
#: The most nodes one entry's name scan visits; past it the entry is left to the sweep's verdict.
CREDENTIAL_SCAN_MAX_NODES: Final[int] = 100_000
_PROBE_NAME: Final[str] = "an-ordinary-scratch-entry"
#: Why the caller's own session directory is held; a named entry inside it may still go.
_OWN_SESSION_TEXT: Final[str] = "is the calling session's own"
#: What a named plain removal's event line says about who chose it.
NAMED_BY_CALLER: Final[str] = "named by caller"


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
    records, failure = registered_worktrees(repo, git_runner)
    if failure:
        return failure, repo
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

    #: The credentials-looking paths found (not descended into), as absolute strings.
    hits: list[str] = field(default_factory=list)
    #: True when any hit is protected only by the project's own patterns.
    pinned: bool = False
    git: bool = False
    keep: bool = False
    complete: bool = True

    @property
    def clean(self) -> bool:
        """True when the walk finished and met no repository marker and no keep marker."""
        return self.complete and not self.git and not self.keep


@dataclass(frozen=True)
class _Patterns:
    """The two sources of protected names, which license different things.

    ``shipped`` (the secret guards' built-in patterns) and :data:`CREDENTIAL_STORE_DIRS` say
    what a credentials store looks like, so a path they match may be deleted unread.
    ``project`` (the project's own ``protected_paths``, less the shipped ones) says only what
    must not be read: such a path is hidden from the sweep and its entry is kept.
    """

    shipped: tuple[str, ...] = ()
    project: tuple[str, ...] = ()


def _credentials_looking(
    children: Sequence[_Child], patterns: _Patterns
) -> tuple[set[str], set[str]]:
    """``(store-looking paths, project-only protected paths)`` among ``children``, by name alone."""
    from claude_code_hooks_daemon.utils.secret_file_matching import protected_among

    paths = [child.path for child in children]
    store = {
        child.path
        for child in children
        if child.is_dir and child.name.lower() in CREDENTIAL_STORE_DIRS
    }
    store |= set(protected_among(paths, patterns.shipped))
    project = set(protected_among(paths, patterns.project)) - store if patterns.project else set()
    return store, project


def _scan_names(path: Path, patterns: _Patterns, *, look: bool = True) -> _NameScan:
    """Walk ``path`` by names alone: ``scandir`` and ``lstat``, no file is ever opened or read.

    With ``look``, a credentials-looking child is recorded in ``hits`` and not descended into;
    without it the walk only checks for markers.
    """
    found = _NameScan()
    pending = [str(path)]
    visited = 0
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                children = [
                    _Child(each.name, each.path, each.is_dir(follow_symlinks=False))
                    for each in listing
                ]
        except OSError:
            found.complete = False
            continue
        names = {child.name for child in children}
        found.git = found.git or ".git" in names or {"HEAD", "objects"} <= names
        found.keep = found.keep or KEEP_MARKER in names
        store, project = _credentials_looking(children, patterns) if look else (set(), set())
        hits = store | project
        found.pinned = found.pinned or bool(project)
        found.hits.extend(sorted(hits))
        visited += len(children)
        if visited > CREDENTIAL_SCAN_MAX_NODES:
            found.complete = False
            return found
        pending.extend(child.path for child in children if child.is_dir and child.path not in hits)
    return found


@dataclass(frozen=True)
class _Child:
    """One name in a directory listing, and whether it is a real (not linked) directory."""

    name: str
    path: str
    is_dir: bool


def _protected_patterns(scratch_root: Path, config: Any) -> _Patterns:
    """The shipped secret patterns, and the project's own ones beside them.

    The command runs without an initialised project context, so the guard's ``mode`` and
    ``protected_paths`` options are read from ``config`` (the project's, as the guard reads
    them). The shipped set is empty when it would match an ordinary name under this root.
    Whatever the project's list holds, even ``*``, it only ever keeps entries.
    """
    from claude_code_hooks_daemon.config.models import handler_options
    from claude_code_hooks_daemon.utils.secret_file_matching import (
        DEFAULT_PROTECTED_PATTERNS,
        protected_among,
        resolve_protected_patterns,
    )

    shipped = DEFAULT_PROTECTED_PATTERNS
    if protected_among([str(scratch_root / _PROBE_NAME)], shipped):
        shipped = ()
    options = handler_options(config.handlers.pre_tool_use.get("secret_file_guard"))
    configured = resolve_protected_patterns(options.get("mode"), options.get("protected_paths"))
    project = tuple(each for each in configured if each not in shipped)
    return _Patterns(shipped, project)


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


@dataclass(frozen=True)
class _Credentials:
    """What the names-only pass found: lines for entries taken whole, paths to hide, entries cut."""

    lines: tuple[DisposeLine, ...] = ()
    hidden: frozenset[str] = frozenset()
    #: Labels of entries judged with a credentials-looking part hidden (the rest still proved).
    masked: frozenset[str] = frozenset()
    #: Labels of entries holding a path only the project's own patterns protect: always kept.
    pinned: frozenset[str] = frozenset()


def _hideable(path: Path) -> bool:
    """True when ``path`` may be hidden unread: a link or file, or a folder with no marker inside."""
    return (
        path.is_symlink() or not path.is_dir() or _scan_names(path, _Patterns(), look=False).clean
    )


def _credentials_pass(
    sources: ScratchSources,
    root: Path,
    skip: frozenset[str],
    *,
    dry_run: bool,
    only: Mapping[str, frozenset[str]] | None = None,
) -> _Credentials:
    """Find credentials-looking paths by name alone, so the sweep never reads them.

    A top-level entry that is itself such a path is deleted whole, unread. Inside any other
    entry only the credentials-looking paths are hidden: the entry is still judged by the
    sweep's proofs on the rest, and deleted whole only when those prove it DISPOSABLE. An entry
    that is a link, holds a repository marker or a keep marker anywhere, or whose scan could
    not finish is left to the sweep entirely. Session directories in ``skip`` are not looked
    into. A session directory in ``only`` is looked into for the named entries alone (the
    caller's own session directory, where only what the caller names may go). Nothing inside an
    entry is ever printed.
    """
    patterns = _protected_patterns(root, sources.config)
    narrowed = only or {}
    lines: list[DisposeLine] = []
    hidden: set[str] = set()
    masked: set[str] = set()
    pinned: set[str] = set()
    places = [root, *(each for each in _containers(root) if each.name not in skip)]
    for directory in places:
        for name, is_dir in sorted(_listing(directory)):
            if container_file(name) or (directory == root and is_session_dir_name(name) and is_dir):
                continue
            if directory != root and directory.name in narrowed:
                if name not in narrowed[directory.name]:
                    continue
            path = directory / name
            if path.is_symlink():
                continue
            label = _label(root, directory, name)
            store, project = _credentials_looking([_Child(name, str(path), is_dir)], patterns)
            if project:
                # Kept whatever happens next, even when it holds a marker and cannot be hidden.
                pinned.add(label)
            if (store or project) and _hideable(path):
                hidden.add(str(path))
                if store:
                    lines.append(_credentials_line(sources, root, directory, name, label, dry_run))
                else:
                    lines.append(DisposeLine(label, False, _PINNED_TEXT))
                continue
            if not is_dir:
                continue
            scan = _scan_names(path, patterns)
            if scan.pinned:
                pinned.add(label)
            inside = {hit for hit in scan.hits if _hideable(Path(hit))}
            if scan.clean and inside:
                hidden.update(inside)
                masked.add(label)
    return _Credentials(tuple(lines), frozenset(hidden), frozenset(masked), frozenset(pinned))


#: Why an entry holding a path only the project's own secret patterns protect is kept.
_PINNED_TEXT: Final[str] = "kept, holds a path the project's secret patterns protect (not read)"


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
    "no project history holds, unreachable objects (an orphaned commit, a dropped stash), "
    "or more tips than can be proved"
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


@dataclass(frozen=True)
class _Named:
    """What the caller named on this run, and what a named removal needs."""

    #: Labels (``entry`` or ``session/entry``) the caller named and that passed validation.
    labels: frozenset[str]
    worktree: Path
    allow_young: bool = False
    #: Why the session directory of a named entry now holds it (read at the last moment).
    guard: Callable[[], str] | None = None


def _named_text(row: EntryRow) -> str:
    """Why a named entry is refused: the verdict's reason, and why it is not plain content."""
    text = f"refused, {_held_text(row)}"
    if row.plain_why and pending_verdict(row) is Verdict.UNCERTAIN:
        text += f"; not plain content: {row.plain_why}"
    return text


def _newest_change(nodes: Sequence[Any]) -> str:
    """The newest change of ``nodes`` as a UTC time, for the caller's value call."""
    stamp = datetime.fromtimestamp(newest_change_seconds(tuple(nodes)), tz=UTC)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def _named_plain_line(
    sources: ScratchSources,
    row: EntryRow,
    label: str,
    named: _Named,
    found: _Credentials,
    *,
    dry_run: bool,
) -> tuple[DisposeLine | None, bool]:
    """``(line, remove)`` for a named entry the verdict holds; ``remove`` when it may go now.

    Naming overrides "covered by no proof" and nothing else: only an UNCERTAIN entry whose
    content is all plain, with no credentials-looking part hidden, and not too young.
    """
    if (
        not row.walk_complete
        or pending_verdict(row) is not Verdict.UNCERTAIN
        or not row.plain_nodes
    ):
        return DisposeLine(label, False, _named_text(row)), False
    if label in found.masked:
        why = "refused, credentials-looking parts: not eligible for named plain removal"
        return DisposeLine(label, False, why), False
    young = _young_refusal(row, sources.wall_clock(), named.allow_young)
    if young:
        return DisposeLine(label, False, f"refused: {young}"), False
    if dry_run:
        text = (
            f"would retire {label} ({NAMED_BY_CALLER}, named plain content, "
            f"{len(row.plain_nodes)} path(s), newest change {_newest_change(row.plain_nodes)})"
        )
        return DisposeLine(label, True, text), False
    return None, True


def _remove_named_plain(
    sources: ScratchSources, root: Path, directory: Path, row: EntryRow, named: _Named
) -> DisposeLine:
    """Remove the judged inventory of a named plain entry; the event line says who named it."""
    label = _label(root, directory, row.name)
    line = _delete_plain(
        sources,
        directory,
        row.name,
        row.plain_nodes,
        label=label,
        described=f"{NAMED_BY_CALLER}, named plain content",
        event_extra={
            "worktree": str(named.worktree),
            "label": label,
            "note": NAMED_BY_CALLER,
        },
        guard=named.guard if directory != root else None,
    )
    return DisposeLine(label, line.retired, line.text)


def _dispose_rows(
    sources: ScratchSources,
    root: Path,
    directory: Path,
    rows: Sequence[EntryRow],
    found: _Credentials,
    *,
    dry_run: bool,
    named: _Named | None = None,
) -> list[DisposeLine]:
    """Judge ``rows`` of ``directory``; delete the DISPOSABLE ones, keep (and explain) the rest.

    An entry in ``found.masked`` was judged with its credentials-looking parts hidden and
    unread; it goes whole only because everything else in it was proved. An entry in
    ``found.pinned`` is kept whatever the verdict. A row the caller named, whose verdict holds
    it only because no proof covers it, goes when it is all plain (:func:`_named_plain_line`).
    """
    masked = found.masked
    lines: list[DisposeLine] = []
    deletable: list[str] = []
    plain: list[EntryRow] = []
    holders = {row.name: row.releasable_worktrees for row in rows if row.releasable_worktrees}

    def unread(label: str) -> str:
        return ", credentials-looking parts deleted unread" if label in masked else ""

    for row in rows:
        label = _label(root, directory, row.name)
        if label in found.pinned:
            lines.append(DisposeLine(label, False, _PINNED_TEXT))
        elif not row.walk_complete or pending_verdict(row) is not Verdict.DISPOSABLE:
            if named is None or label not in named.labels:
                lines.append(DisposeLine(label, False, f"kept, {_held_text(row)}"))
                continue
            line, remove = _named_plain_line(sources, row, label, named, found, dry_run=dry_run)
            if remove:
                plain.append(row)
            elif line is not None:
                lines.append(line)
        elif dry_run:
            lines.append(DisposeLine(label, True, f"would dispose {label}{unread(label)}"))
        else:
            deletable.append(row.name)
    if named is not None:
        lines.extend(_remove_named_plain(sources, root, directory, row, named) for row in plain)
    if deletable:
        outcome = delete_entries(
            sources, directory, deletable, holders, reason=DISPOSE_EVENT_REASON
        )
        for name, why in outcome.items():
            label = _label(root, directory, name)
            if why:
                lines.append(DisposeLine(label, False, f"kept, {why}"))
            else:
                text = f"disposed {label} (deleted, permanent{unread(label)})"
                lines.append(DisposeLine(label, True, text))
    return lines


def _held_sessions(sources: ScratchSources, root: Path, own_session: str | None) -> dict[str, str]:
    """``{session directory: why it is left alone}``: the caller's own, kept, or live ones."""
    from claude_code_hooks_daemon.core.scratch_session import is_session_dir_of

    resolved, relative = scratch_relative_root(sources, _Root(root))
    held: dict[str, str] = {}
    for session in _containers(root):
        sources.discard_shared_reading()
        if own_session and is_session_dir_of(session.name, own_session):
            held[session.name] = _OWN_SESSION_TEXT
        elif keep_marker_present(session, root):
            held[session.name] = "has a keep marker"
        elif sources.container_live(resolved, relative, session.name) or _worked_in(
            sources.cwds(), session
        ):
            held[session.name] = "is in use"
    return held


def _worked_in(reading: Any, directory: Path) -> bool:
    """True when a process has its working directory in ``directory`` or anywhere below it."""
    real = directory.resolve()
    return any(path_is_relative_to(Path(cwd), real) for cwd in reading.cwds.values())


def _process_name(pid: int, proc_root: Path) -> str:
    """``pid (command)`` from ``<proc_root>/<pid>/comm``; ``pid`` alone when it cannot be read."""
    try:
        name = (proc_root / str(pid) / "comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError as exc:
        log_and_continue(
            logger, exc, reason=f"process {pid}: command unreadable", level=logging.DEBUG
        )
        name = ""
    return f"pid {pid}, {name}" if name else f"pid {pid}"


def _worktree_in_use(reading: Any, worktree: Path, root: Path, proc_root: Path = PROC_ROOT) -> str:
    """Why ``worktree`` is still being worked in, naming the process; "" when nothing is.

    A process in ``untracked/scratch/ttl-24h/<session>/...`` holds that session (and entry) only;
    one anywhere else in the worktree, or in the scratch root itself, means the worktree is
    still being worked in. A process whose working directory could not be read
    (``reading.unreadable``) may be in the worktree too: the sweep's own convention is that
    such a process may be in any entry, so each entry counts as in use.
    """
    target = worktree.resolve()
    scratch = root.resolve()
    for pid, cwd in sorted(reading.cwds.items()):
        place = Path(cwd)
        inside = path_is_relative_to(place, target)
        within_entry = place != scratch and path_is_relative_to(place, scratch)
        if inside and not within_entry:
            return (
                f"a process ({_process_name(pid, proc_root)}) has its working directory inside "
                "the worktree, so it is not finished. Running this from inside the worktree "
                "triggers it: run it from outside the worktree"
            )
    for pid in reading.unreadable:
        return (
            f"a process ({_process_name(pid, proc_root)}) could not be inspected and may be "
            "working inside the worktree, so it is not finished"
        )
    return ""


def _session_lines(
    sources: ScratchSources,
    root: Path,
    gone: frozenset[str],
    held: Mapping[str, str],
    *,
    dry_run: bool,
) -> list[DisposeLine]:
    """Remove each session directory left with only its own bookkeeping; say why another stays."""
    from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
    from claude_code_hooks_daemon.core.scratch_session import remove_empty_session_dir

    lines: list[DisposeLine] = [
        DisposeLine(name, False, f"kept, session directory {why}") for name, why in held.items()
    ]
    for session in _containers(root):
        leftover = [
            name
            for name, _is_dir in _listing(session)
            if not container_file(name) and f"{session.name}/{name}" not in gone
        ]
        if leftover or session.name in held:
            continue
        sources.discard_shared_reading()
        if dry_run:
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


def _name_shape(name: str) -> tuple[str, str, str]:
    """``(session, entry, "")`` for a name of one label or ``<session>/<entry>``; else ``("", "", why)``.

    ``session`` is "" for a top-level name. Nothing is read from disk here.
    """
    if not name or "\0" in name:
        return "", "", "not a usable entry name"
    if name.startswith("/"):
        return "", "", "an absolute path is never followed"
    parts = name.split("/")
    if "" in parts:
        return "", "", "an empty part in the name"
    if any(part in {".", ".."} for part in parts):
        return "", "", "a '.' or '..' part is never followed"
    if len(parts) > 2:
        return "", "", "name one entry, or <session>/<entry>: nothing deeper"
    session, entry = ("", parts[0]) if len(parts) == 1 else (parts[0], parts[1])
    if container_file(entry):
        return "", "", "session record"
    if session and not is_session_dir_name(session):
        return "", "", f"{session} is not a session directory"
    if not session and is_session_dir_name(entry):
        return "", "", "a session directory, see #1073"
    return session, entry, ""


def _on_disk_problem(root: Path, session: str, entry: str) -> str:
    """Why the named target cannot be taken from what ``lstat`` shows; "" when nothing says so."""
    directory = root / session if session else root
    for place, kind in ((directory, "session directory"), (directory / entry, "entry")):
        try:
            info = os.lstat(place)
        except FileNotFoundError as exc:
            log_and_continue(logger, exc, reason=f"{kind} not found", level=logging.DEBUG)
            return "not found"
        except OSError as exc:
            log_and_continue(logger, exc, reason=f"{kind} unreadable", level=logging.DEBUG)
            return f"unreadable: {type(exc).__name__}"
        if stat.S_ISLNK(info.st_mode):
            return f"the {kind} is a link: never followed or removed"
        if kind == "session directory" and not stat.S_ISDIR(info.st_mode):
            return "not a session directory"
        if kind == "entry" and stat.S_ISDIR(info.st_mode) and _holds_record(place):
            # A session record makes it a session directory, whatever its name: never whole.
            return "a session directory, see #1073"
    if not path_is_relative_to((directory / entry).resolve(), root.resolve()):
        return "resolves outside this worktree's scratch"
    return ""


def _holds_record(directory: Path) -> bool:
    """True when ``directory`` holds a session record (any kind of entry by that name)."""
    try:
        os.lstat(directory / MANIFEST_NAME)
    except FileNotFoundError as exc:
        log_and_continue(logger, exc, reason="no session record", level=logging.DEBUG)
        return False
    except OSError as exc:
        # Unreadable is not proof of absence: treat it as holding one, so it is kept.
        log_and_continue(logger, exc, reason="session record unreadable, kept")
        return True
    return True


def _named_targets(
    root: Path,
    names: Sequence[str],
    held: Mapping[str, str],
) -> tuple[dict[str, tuple[str, str]], list[DisposeLine]]:
    """``({label: (session, entry)}, refusals)`` for the names the caller gave.

    A refused name is one line with its reason and goes no further. A name inside a session
    directory that is held is refused unless it is the calling session's own (and not
    keep-marked), the same evidence ``_held_sessions`` reads.
    """
    targets: dict[str, tuple[str, str]] = {}
    refusals: list[DisposeLine] = []
    for name in dict.fromkeys(names):
        session, entry, why = _name_shape(name)
        why = why or _on_disk_problem(root, session, entry)
        if not why and session:
            hold = held.get(session, "")
            if hold == _OWN_SESSION_TEXT:
                why = "session directory has a keep marker" if _marked(root, session) else ""
            elif hold:
                why = f"session directory {hold}"
        if why:
            refusals.append(DisposeLine(name, False, f"refused: {why}"))
        else:
            targets[name] = (session, entry)
    return targets, refusals


def _marked(root: Path, session: str) -> bool:
    return keep_marker_present(root / session, root)


def _session_guard(
    sources: ScratchSources, root: Path, session: Path, *, own: bool
) -> Callable[[], str]:
    """The last-moment read of ``session``: a keep marker, and for another session, a live one."""

    def hold() -> str:
        if _marked(root, session.name):
            return "session directory has a keep marker"
        sources.discard_shared_reading()
        resolved, relative = scratch_relative_root(sources, _Root(root))
        if not own and (
            sources.container_live(resolved, relative, session.name)
            or _worked_in(sources.cwds(), session)
        ):
            return "session directory is in use"
        return ""

    return hold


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
    own_session: str | None = None,
    named: Sequence[str] = (),
    allow_young: bool = False,
) -> DisposeResult:
    """Dispose of everything in ``worktree``'s own scratch that is proven to hold no value.

    Plain content is kept unless the caller names it. A named entry (``entry`` or
    ``<session>/<entry>``) that the verdict holds only because no proof covers it, and whose
    content is all plain, is removed too; naming overrides that and nothing else.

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
        own_session: The calling session's id; its session directory in the worktree is kept,
            apart from entries the caller names inside it.
        named: Entries the caller names, each a value call that plain content may go.
        allow_young: Also remove named plain content changed in the last five minutes.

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
    process = _worktree_in_use(sources.cwds(), worktree, root, proc_root or PROC_ROOT)
    if process:
        return _refused(str(worktree), process)
    held = _held_sessions(sources, root, own_session)
    targets, refusals = _named_targets(root, named, held)
    # The calling session's own directory is held, but an entry named inside it may go.
    own_named: dict[str, frozenset[str]] = {}
    for session, entry in targets.values():
        if held.get(session) == _OWN_SESSION_TEXT:
            own_named[session] = own_named.get(session, frozenset()) | {entry}
    found = _credentials_pass(
        sources, root, frozenset(held) - frozenset(own_named), dry_run=dry_run, only=own_named
    )
    lines = [*refusals, *found.lines]
    judging = dataclasses.replace(sources, scandir=_hiding_scandir(scandir, found.hidden))
    report, why = judge_scratch_root(judging)
    if report is None:
        lines.append(DisposeLine(str(worktree), False, f"refused: {why}"))
        return DisposeResult(tuple(lines), _remaining(worktree, removal_blockers, dry_run))
    labels = frozenset(targets)
    for directory, rows in _sections(report, root):
        if directory != root and directory.name in held:
            if directory.name not in own_named:
                continue
            rows = [row for row in rows if row.name in own_named[directory.name]]
        context = _Named(
            labels,
            worktree,
            allow_young,
            (
                None
                if directory == root
                else _session_guard(sources, root, directory, own=directory.name in own_named)
            ),
        )
        lines.extend(
            _dispose_rows(sources, root, directory, rows, found, dry_run=dry_run, named=context)
        )
    judged = {line.entry for line in lines}
    lines.extend(
        DisposeLine(label, False, "refused: not judged: the walk did not list it")
        for label in targets
        if label not in judged
    )
    gone = frozenset(line.entry for line in lines if line.disposed)
    lines.extend(_session_lines(sources, root, gone, held, dry_run=dry_run))
    return DisposeResult(tuple(lines), _remaining(worktree, removal_blockers, dry_run))


def _remaining(
    worktree: Path, blockers: Callable[[Path], tuple[str, ...]], dry_run: bool
) -> tuple[str, ...]:
    """What still blocks a plain removal; a dry run changed nothing, so it reports none."""
    return () if dry_run else blockers(worktree)
