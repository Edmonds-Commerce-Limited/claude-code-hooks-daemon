"""Which files git tracks, and which an ignore rule matches (Plan 00459).

``secret_file_hygiene_checker`` and ``gitignore_safety_checker`` both judge
protected files by these states, so they read them from ONE scan here rather
than each running its own ``git ls-files`` variants.

Git-native, not a filesystem walk (Plan 00272 code review): a capped walk can
exhaust its cap in an unrelated subtree and then report the tree clean, while
``git ls-files`` answers each state directly from the index and the exclude
rules. Git also evaluates negations (``!path``) and rule order exactly as it
will when the file is added, which a hand-rolled gitignore matcher would not.
"""

import contextvars
import logging
import os
import re
import stat
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git, run_git_records
from claude_code_hooks_daemon.utils.protected_pathspecs import PATHSPEC_MAGIC, git_pathspecs
from claude_code_hooks_daemon.utils.secret_file_matching import protected_among

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GitFileStates:
    """Repository-relative paths, one set per state git reports.

    ``ignored_tracked`` holds TRACKED files an ignore rule matches: git keeps
    tracking them, but the rule would stop them being added again after a
    rename or an untrack, so for a file that must stay tracked it is a
    problem too. ``--others`` never lists these.
    """

    tracked: frozenset[str]
    ignored_untracked: frozenset[str]
    ignored_tracked: frozenset[str]
    visible: frozenset[str]
    # Verdicts already reached, keyed by project root and pattern set (N289b).
    _protected: dict[tuple[str, tuple[str, ...]], list[str]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def is_ignored(self, relpath: str) -> bool:
        """True when an ignore rule matches ``relpath``, tracked or not."""
        return relpath in self.ignored_untracked or relpath in self.ignored_tracked

    def protected_relpaths(self, project_root: Path, patterns: tuple[str, ...]) -> list[str]:
        """The sorted relative paths here that a protected glob covers.

        Judging every path is the expensive part of a sweep, and the two
        SessionStart sweeps each need the same answer for the same scan, so the
        verdict is kept on the scan and computed once per pattern set.
        """
        key = (str(project_root), patterns)
        cached = self._protected.get(key)
        if cached is None:
            # The three states never share a path (git lists a file once per
            # listing and ``--others`` excludes tracked ones), so no set is needed.
            relpaths = sorted(chain(self.tracked, self.visible, self.ignored_untracked))
            absolutes = [str(project_root / relpath) for relpath in relpaths]
            hits = set(protected_among(absolutes, patterns))
            cached = [r for r, a in zip(relpaths, absolutes, strict=True) if a in hits]
            self._protected[key] = cached
        return list(cached)


@dataclass(frozen=True)
class WholeListings:
    """The listings of one repository that are the same for every pattern set."""

    tracked: frozenset[str]
    visible: frozenset[str]
    ignored_tracked: frozenset[str]
    ignored_symlinks: frozenset[str]


#: How long whole listings are handed on, from the moment their reading began. Well under
#: the interval of the index refreshes, so rounds that overlap still read them anew.
SHARE_MAX_AGE_SECONDS: Final[float] = 300.0


@dataclass
class ListingShare:
    """Hands the whole listings of one narrowed scan on to the scans that follow it."""

    whole: WholeListings | None = None
    read_at: float = 0.0

    def keep(self, whole: WholeListings, read_at: float) -> None:
        """Hand ``whole`` on; its reading began at ``read_at``."""
        self.whole, self.read_at = whole, read_at

    def current(self) -> WholeListings | None:
        """The listings, or None when there are none yet or they are too old to hand on."""
        too_old = time.monotonic() - self.read_at > SHARE_MAX_AGE_SECONDS
        return None if too_old else self.whole


def scan_git_file_states(
    project_root: Path,
    timeout: float = Timeout.GIT_CONTEXT,
    pathspecs: tuple[str, ...] | None = None,
    share: ListingShare | None = None,
) -> GitFileStates | None:
    """The file states of the repository at ``project_root``, or ``None``.

    ``None`` means git could not answer (not a repository, git missing, or a
    listing that outran ``timeout``, which applies to each of the four listings).
    Callers must treat that as "unknown", never as "nothing is ignored". The
    reason is logged, so a scan that never answers is not silent.

    ``pathspecs`` narrows ONE listing, the untracked-and-ignored one: in a working
    copy that keeps virtualenvs and worktrees in an ignored directory it is
    orders of magnitude larger than the other three (N355). The result then lacks
    the ignored files no pathspec selects, so it is for callers that only judge
    protected files (the index build and the SessionStart event scan), with
    ``pathspecs`` from
    :func:`~claude_code_hooks_daemon.utils.protected_pathspecs.git_pathspecs`.
    The marker that makes a directory a virtualenv is added to it so the
    foreign-tree rule below still sees its trees. The other three listings stay
    whole: what git tracks or shows is the project's own and bounded.

    A pathspec matches a link by its own name, but a protected-file verdict
    follows the link to its target, so a second, streamed pass keeps every
    ignored untracked symlink whatever its name (review of PR 429).

    ``share`` is for scans of one repository that follow each other with another
    pattern set: a narrowed scan leaves its other listings there, and the next one
    runs only its own narrowed listing (GitHub #1201).
    """
    if pathspecs is None:
        return _scan(project_root, timeout, None, None)
    whole = None if share is None else share.current()
    if whole is not None:
        ignored = _ignored_untracked(project_root, timeout, pathspecs)
        return None if ignored is None else _states(whole, ignored)
    # The link pass is a second, streamed read of the ignored listing; it runs
    # beside the other listings (each is its own git process) so it costs their
    # slowest, not their sum.
    # The worker runs in a copy of this context so a caller's ``git_deadline``
    # bounds it too, and ``stop`` makes an early exit (an unanswered listing, an
    # exception) kill the link stream instead of waiting for it to finish.
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        links = pool.submit(
            contextvars.copy_context().run,
            _ignored_untracked_symlinks,
            project_root,
            timeout,
            stop,
        )
        try:
            return _scan(project_root, timeout, pathspecs, links, share)
        finally:
            stop.set()


def _scan(
    project_root: Path,
    timeout: float,
    pathspecs: tuple[str, ...] | None,
    links: Future[frozenset[str] | None] | None,
    share: ListingShare | None = None,
) -> GitFileStates | None:
    """The four listings of :func:`scan_git_file_states`, plus the ``links`` pass if narrowed."""
    started = time.monotonic()
    tracked = _git_paths(project_root, timeout, "--cached")
    if tracked is None:
        return None
    visible = _git_paths(project_root, timeout, "--others", "--exclude-standard")
    if visible is None:
        return None
    ignored_untracked = _ignored_untracked(project_root, timeout, pathspecs)
    if ignored_untracked is None:
        return None
    ignored_tracked = _git_paths(
        project_root, timeout, "--cached", "--ignored", "--exclude-standard"
    )
    if ignored_tracked is None:
        return None
    symlinks = frozenset[str]() if links is None else links.result()
    if symlinks is None:
        return None
    whole = WholeListings(
        tracked=tracked,
        visible=visible,
        ignored_tracked=ignored_tracked,
        ignored_symlinks=symlinks,
    )
    if share is not None:
        share.keep(whole, started)
    return _states(whole, ignored_untracked)


def _states(whole: WholeListings, ignored_untracked: frozenset[str]) -> GitFileStates:
    """The states of the whole listings with one listing of ignored files."""
    return GitFileStates(
        tracked=whole.tracked,
        # Merged before the foreign-tree rule so a link inside a virtualenv is
        # dropped by the marker the narrowed listing carries.
        ignored_untracked=_without_foreign_trees(ignored_untracked | whole.ignored_symlinks),
        ignored_tracked=whole.ignored_tracked,
        visible=whole.visible,
    )


def _ignored_untracked(
    project_root: Path, timeout: float, pathspecs: tuple[str, ...] | None
) -> frozenset[str] | None:
    """The untracked files an ignore rule matches, only those of ``pathspecs`` if given."""
    return _git_paths(
        project_root,
        timeout,
        "--others",
        "--ignored",
        "--exclude-standard",
        pathspecs=None if pathspecs is None else (*pathspecs, _VENV_MARKER_PATHSPEC),
    )


_event_scan: tuple[object, tuple[str, tuple[str, ...] | None], GitFileStates | None] | None = None
_event_scan_lock = threading.Lock()


def scan_git_file_states_for_event(
    project_root: Path, event: object, patterns: tuple[str, ...] | None = None
) -> GitFileStates | None:
    """:func:`scan_git_file_states`, shared by every handler of ONE event dispatch.

    The chain hands the same ``event`` object to each handler it runs, so two
    handlers asking with that object get one scan between them instead of
    scanning the repository twice (N289b). A different ``event`` -- the next
    dispatch -- another ``project_root`` or another ``patterns`` always
    rescans, so a result is never older than the dispatch that asked for it.
    Only the most recent scan is kept.

    ``patterns`` are the protected globs the caller will judge. The scan is
    then narrowed as the index build's is (see :func:`scan_git_file_states`),
    so the retained scan no longer holds every ignored file of the working
    copy (Plan 00648). ``None`` lists everything.
    """
    global _event_scan
    key = (str(project_root), patterns)
    with _event_scan_lock:
        held = _event_scan
        if held is not None and held[0] is event and held[1] == key:
            return held[2]
    pathspecs = None if patterns is None else git_pathspecs(patterns, project_root)
    scan = scan_git_file_states(project_root, pathspecs=pathspecs)
    with _event_scan_lock:
        _event_scan = (event, key, scan)
    return scan


#: A file whose presence marks its directory as a virtualenv.
_VENV_MARKER_FILE: Final[str] = "pyvenv.cfg"
#: A path component that is a package manager's install tree.
_PACKAGE_TREE_COMPONENT: Final[str] = "node_modules"
#: Selects the virtualenv marker at any depth, for a narrowed listing.
_VENV_MARKER_PATHSPEC: Final[str] = f"{PATHSPEC_MAGIC}**/{_VENV_MARKER_FILE}"


def _without_foreign_trees(ignored_untracked: frozenset[str]) -> frozenset[str]:
    """``ignored_untracked`` minus the files of trees that are not this project's.

    A gitignored virtualenv (a directory holding ``pyvenv.cfg``), a package
    manager's ``node_modules`` are other people's files, and in a working copy
    that keeps several of them they outnumber the project's own by orders of
    magnitude -- judging each one is what made the SessionStart sweeps overrun
    their budget (N289b). Recognised by structure, so a client project's own
    layout is covered. A nested git checkout needs no rule here: git itself
    reports it as ONE directory entry and never lists its files. Only UNTRACKED
    ignored files are dropped: a file git tracks is the project's own whatever
    directory it sits in, and an ignored directory with none of these markers is
    still judged in full.
    """
    foreign_roots = _foreign_roots(ignored_untracked)
    if not foreign_roots:
        return ignored_untracked
    return frozenset(path for path in ignored_untracked if not _under_any(path, foreign_roots))


def _foreign_roots(paths: frozenset[str]) -> set[str]:
    """The directories among ``paths`` that are a virtualenv or a package manager's tree."""
    foreign_roots: set[str] = set()
    for path in paths:
        directory, _, name = path.rpartition("/")
        if name == _VENV_MARKER_FILE and directory:
            foreign_roots.add(directory)
        parts = path.split("/")
        for depth, component in enumerate(parts[:-1]):
            if component == _PACKAGE_TREE_COMPONENT:
                foreign_roots.add("/".join(parts[: depth + 1]))
                break
    return foreign_roots


def _under_any(path: str, roots: set[str]) -> bool:
    """Whether ``path`` is one of ``roots`` or inside one."""
    candidate = path
    while candidate:
        if candidate in roots:
            return True
        candidate = candidate.rpartition("/")[0]
    return False


#: Characters gitignore reads as pattern syntax inside a name.
_GITIGNORE_SPECIAL_RE: Final[re.Pattern[str]] = re.compile(r"([\\*?\[])")

_UNIGNORE_ADVICE: Final[str] = (
    "remove the .gitignore rule that matches it, or add `{negation}` after that "
    "rule (`git check-ignore -v {relpath}` names it; git cannot re-include a file "
    "whose parent DIRECTORY is ignored, so narrow such a rule instead)"
)


def gitignore_negation(relpath: str) -> str:
    """A root ``.gitignore`` line that re-includes exactly ``relpath``.

    Anchored with a leading ``/`` so it cannot also re-include a same-named
    file elsewhere in the tree, and with pattern characters escaped so the
    name is matched literally.
    """
    escaped = _GITIGNORE_SPECIAL_RE.sub(r"\\\1", relpath)
    stripped = escaped.rstrip(" ")
    escaped = stripped + "\\ " * (len(escaped) - len(stripped))
    return f"!/{escaped}"


def unignore_advice(relpath: str) -> str:
    """The one wording both handlers use to take ``relpath`` out of ignore rules."""
    return _UNIGNORE_ADVICE.format(negation=gitignore_negation(relpath), relpath=relpath)


def _ignored_untracked_symlinks(
    project_root: Path, timeout: float, stop: threading.Event
) -> frozenset[str] | None:
    """The ignored untracked paths that are symlinks, or ``None`` when git could not say.

    Setting ``stop`` abandons the listing (the result is then ``None``).

    The whole listing is streamed and only links are kept, so memory stays with
    the (few) links rather than every ignored file of the working copy.
    """
    root = os.fsencode(project_root) + b"/"
    found: set[str] = set()

    def keep_if_link(record: bytes) -> None:
        # One lstat on bytes: a Path per record made this pass several times slower.
        with suppress(OSError):  # gone since git listed it: not a link to keep
            if stat.S_ISLNK(os.lstat(root + record).st_mode):
                found.add(record.decode("utf-8", errors="replace"))

    status = run_git_records(
        project_root,
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
        on_record=keep_if_link,
        timeout=timeout,
        cancel=stop,
    )
    if status != 0:
        logger.warning(
            "git ls-files (ignored symlinks) failed with exit %d (124 = timed out after %gs)",
            status,
            timeout,
        )
        return None
    return frozenset(found)


def _git_paths(
    project_root: Path,
    timeout: float,
    *flags: str,
    pathspecs: tuple[str, ...] | None = None,
) -> frozenset[str] | None:
    # ``--`` ends the flags, so a pathspec can never be read as one.
    pathspec_args = () if pathspecs is None else ("--", *pathspecs)
    # ``-z``: without it git C-quotes a non-ASCII name ("caf\303\251"), which then
    # matches no protected glob and names no file on disk.
    result = run_git(project_root, "ls-files", "-z", *flags, *pathspec_args, timeout=timeout)
    if result.returncode != 0:
        # Exit 124 is run_git's "ran out of time"; 127 is "git could not run".
        logger.warning(
            "git ls-files %s failed with exit %d (124 = timed out after %gs)",
            " ".join(flags),
            result.returncode,
            timeout,
        )
        return None
    return frozenset(record for record in result.stdout.split("\0") if record)
