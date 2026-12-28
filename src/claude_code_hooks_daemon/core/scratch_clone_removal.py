"""Removing one finished clone, named by path, when nothing exists there alone (GitHub #1113).

The time-limit sweep keeps every entry that holds a repository. This is the way out for one full
clone: each check must prove at that moment that nothing would be lost, and whatever cannot be
read refuses with the reason named. It is never run by itself, and never over more than one clone.

The clone is not trusted. Its own config may name programs (a file monitor, a filter), so git
reads its status only once the config names none, and a remote is listed from the main checkout,
with the user's own setup, never from inside the clone. A remote counts when it is on another
host, or when it is the main checkout, whose branches ``delete-branch`` guards; any other folder
may go tomorrow.

An entry directly in scratch, from before the time-limit folders, has no time in its name. It
counts as expired once nothing in the clone was written for the quiet time. So does a clone
elsewhere in the project (GitHub #1135), but for the installed daemon and what the project tracks.

The clone's linked worktrees and submodules go with it: each is judged like the clone, one that
has to stay keeps everything. A submodule in a linked worktree is not judged, so it stays.

Repositories that borrow the clone's objects are looked for in the main checkout, beside the
clone, and in scratch, to two directory levels in an entry; one elsewhere is not seen.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers
from claude_code_hooks_daemon.core.clone_submodules import (
    Submodule,
    repositories_below,
    submodules,
)
from claude_code_hooks_daemon.core.clone_worktrees import LinkedTree, holds_only, linked_trees
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading, read_process_cwds
from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    collect_mount_points,
    is_dir_of_live_session,
    last_git_write,
    linked_component,
    mount_within,
    session_of,
    stamp_of,
)
from claude_code_hooks_daemon.pre_push_guard import is_daemon_hook
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.remote_refs import RemoteRefs, list_remote_refs

logger = logging.getLogger(__name__)

#: How long nothing in the clone's git directory was written before it may go, and nothing in
#: the whole clone when its entry has no time in its name.
QUIET_HOURS: Final[int] = 6
_SECONDS_PER_HOUR: Final[int] = 3600
_LISTED: Final[int] = 5
#: The status of `git ls-files --error-unmatch` when git tracks nothing by that name.
_GIT_MATCHES_NOTHING: Final[int] = 1
_SHORT: Final[int] = 12
#: Files and directories of a git operation somebody has not finished.
_UNFINISHED: Final[tuple[str, ...]] = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)
#: Directories in ``.git`` that hold more than the commits this judges, and what to say of each.
_HOLDS_MORE: Final[tuple[tuple[str, str], ...]] = (
    ("lfs/objects", "it holds large file objects, which no remote listing shows"),
)
#: Where a submodule's repository names its folder, which `Submodule.problem` judges.
_OWN_FOLDER: Final[str] = "core.worktree"
#: Settings of the clone itself that run a program, read another file, or hide a change.
_UNTRUSTED_SETTING: Final[re.Pattern[str]] = re.compile(
    r"filter\..*\.(?:clean|smudge|process)|core\.(?:fsmonitor|worktree|ignorestat)"
    r"|include\.path|includeif\..*|extensions\.(?:refstorage|worktreeconfig)"
    r"|status\.showuntrackedfiles",
    re.IGNORECASE,
)
_SHA: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_FILE_SCHEME: Final[str] = "file://"
#: ``scheme://host`` or ``user@host:path``: an address on another host.
_OTHER_HOST: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9+.-]*://[^/]|[^/:-][^/:]*:(?!:)")
_ALTERNATES: Final[str] = "objects/info/alternates"
#: Folders of the project whose repositories are the daemon's or git's own business.
_NOT_JUDGED: Final[frozenset[str]] = frozenset({".claude", ".git"})


class NotAClonePathError(ValueError):
    """The path does not name a full clone that is finished with; the message says why."""


class _UnreadableError(Exception):
    """Git could not answer, so the clone cannot be judged further."""


def _nothing(_clone: Path) -> None:
    """The default between the rename and the second check: nothing."""


@dataclass(frozen=True)
class CloneSeams:
    """What a run reads from outside: the clock, the processes, the remotes, the mounts."""

    now_fn: Callable[[], float] = time.time
    processes_fn: Callable[[], ProcessCwdReading] = read_process_cwds
    listing_fn: Callable[[Path, str], RemoteRefs] = list_remote_refs
    mounts_fn: Callable[[], tuple[Path, ...]] = collect_mount_points
    #: The sessions seen lately; an entry of one of them is in use.
    live_sessions_fn: Callable[[], frozenset[str]] = frozenset
    before_recheck_fn: Callable[[Path], None] = _nothing
    #: Runs for each linked worktree once all are renamed, before they are judged again.
    before_worktree_fn: Callable[[Path], None] = _nothing


@dataclass(frozen=True)
class CloneVerdict:
    """Why the clone stays (every reason found), or what holds its commits."""

    clone: Path
    reasons: tuple[str, ...] = ()
    holders: tuple[str, ...] = ()
    #: Its linked worktrees, which go or stay with it.
    worktrees: tuple[Path, ...] = ()

    @property
    def removable(self) -> bool:
        """True when nothing refused."""
        return not self.reasons


def judge_clone(clone: Path, *, main: Path, seams: CloneSeams) -> CloneVerdict:
    """The verdict on the clone at ``clone``, in the checkout ``main``.

    Raises:
        NotAClonePathError: ``clone`` is not a full clone that is past its time.
    """
    entry = _expired_entry(clone, main, seams.now_fn())
    return _judge(clone.absolute(), entry, main, seams)


def remove_clone(clone: Path, *, main: Path, seams: CloneSeams) -> CloneVerdict:
    """Delete the clone when its verdict allows it; the verdict is returned either way.

    The linked worktrees and then the clone are renamed and judged again under those names, so
    a process that opened one by its path in between finds nothing, and work that arrived in
    between puts everything back. Only then is anything deleted. A folder whose old path was
    taken meanwhile stays under its new name, and the reasons say where.

    Raises:
        NotAClonePathError: ``clone`` is not a full clone that is past its time.
        OSError: Something could not be read, renamed or deleted.
    """
    first = judge_clone(clone, main=main, seams=seams)
    if not first.removable:
        return first
    place = first.clone
    entry = _entry_of(place, main)
    trees = linked_trees(place / ".git")
    # Git may write a worktree's new place into its record while it is renamed.
    records = {t.place: (t.admin / "gitdir", (t.admin / "gitdir").read_bytes()) for t in trees}
    moved: list[tuple[Path, Path]] = []
    try:
        apart = tuple(replace(tree, place=_set_aside(tree.place, moved)) for tree in trees)
        for tree in apart:
            seams.before_worktree_fn(tree.place)
        verdict = _judge(place, entry, main, seams, trees=apart)
        if verdict.removable:
            aside = _set_aside(place, moved)
            seams.before_recheck_fn(aside)
            verdict = _judge(
                *(aside, aside if entry == place else entry, main, seams),
                trees=tuple(tree.after_move(place, aside) for tree in apart),
                known_as=place,
            )
    except BaseException as exc:
        if strays := _put_back(moved, records):
            raise OSError("; ".join((str(exc), *strays))) from exc
        raise
    verdict = replace(verdict, clone=place, worktrees=first.worktrees)
    if not verdict.removable:
        return replace(verdict, reasons=(*verdict.reasons, *_put_back(moved, records)))
    for _was, now in moved:
        if now.exists():  # one inside the clone has moved on with it
            shutil.rmtree(now)
    return verdict


def _set_aside(place: Path, moved: list[tuple[Path, Path]]) -> Path:
    aside = place.with_name(f"{place.name}.removing-{os.getpid()}")
    place.rename(aside)
    moved.append((place, aside))
    return aside


def _put_back(moved: list[tuple[Path, Path]], records: dict[Path, tuple[Path, bytes]]) -> list[str]:
    """Undo the renames, last first, each by itself; a line on every folder that stays moved.

    ``records`` holds git's record of each worktree's place, with its text before the renames. A
    worktree that stays moved is recorded where it lies, so that git goes on knowing it.
    """
    stayed: dict[Path, Path] = {}
    strays: list[str] = []

    def here(path: Path) -> Path:
        for old, new in stayed.items():
            if path_is_relative_to(path, old):
                return new / path_relative_to(path, old)
        return path

    for was, now in reversed(moved):
        try:
            here(now).rename(here(was))
        except OSError as exc:
            log_and_continue(logger, exc, reason="the folder stays under its new name, reported")
            stayed[was] = here(now)
            line = f"{was} could not be put back and now lies at {stayed[was]}"
            is_tree = was in records
            strays.append(line if is_tree else f"{line}: run `git worktree repair` in it")
    for place, (record, text) in records.items():
        lies = stayed.get(place, here(place))
        wanted = text if lies == place else os.fsencode(lies / ".git") + b"\n"
        try:
            if here(record).read_bytes() != wanted:
                here(record).write_bytes(wanted)
        except OSError as exc:
            log_and_continue(logger, exc, reason="the worktree's record stays as it is, reported")
            strays.append(f"git's record of its worktree {lies} could not be written back")
    return strays


# ---- which path -------------------------------------------------------------------------------


def _scratch(main: Path) -> Path:
    return main / ProjectPath.SCRATCH_DIR


def _entry_of(clone: Path, main: Path) -> Path | None:
    """The scratch entry ``clone`` is or lies in; None when it lies elsewhere in the project."""
    scratch = _scratch(main)
    if ".." in clone.parts or clone == main or not path_is_relative_to(clone, main):
        raise NotAClonePathError(f"{clone} is not in the project {main}")
    if not path_is_relative_to(clone, scratch):
        if not _NOT_JUDGED.isdisjoint(path_relative_to(clone, main).parts):
            raise NotAClonePathError(f"{clone} is not judged: git or the daemon needs it")
        return None
    parts = path_relative_to(clone, scratch).parts
    depth = 2 if parts[:1] and parts[0] in TTL_FOLDERS else 1
    if len(parts) < depth:
        raise NotAClonePathError(f"{clone} is not an entry of scratch, nor in one")
    return scratch.joinpath(*parts[:depth])


def _expired_entry(given: Path, main: Path, now: float) -> Path | None:
    clone = given.absolute()
    entry = _entry_of(clone, main)
    if entry is not None and linked_component(main) is not None:
        raise NotAClonePathError(f"{_scratch(main)} is behind a link")
    for place in (clone, *clone.parents):
        if place == (main if entry is None else _scratch(main)):
            break
        if place.is_symlink():
            raise NotAClonePathError(f"{place} is a link")
    if (clone / ".git").is_file():
        raise NotAClonePathError(f"{clone} is a linked worktree: `worktree-reap` removes it")
    if (clone / "HEAD").is_file() and (clone / "objects").is_dir():
        raise NotAClonePathError(f"{clone} is a bare repository, which is not judged")
    if not (clone / ".git").is_dir() or (clone / ".git").is_symlink():
        inner = next(iter(sorted(git.parent for git in clone.glob("*/.git") if git.is_dir())), None)
        named = f"; {inner} in it is one" if inner else ""
        raise NotAClonePathError(
            f"{clone} is not a clone with a `.git` directory of its own{named}"
        )
    if entry is None and _tracked(clone, main):
        raise NotAClonePathError(f"{clone} is tracked by the project {main}")
    if entry is None or entry.parent == _scratch(main):
        if now - _newest_write(clone) < QUIET_HOURS * _SECONDS_PER_HOUR:
            raise NotAClonePathError(f"{clone} was written to in the last {QUIET_HOURS} hours")
        return entry
    stamp = stamp_of(entry.name, now=now)
    if stamp is None or now - stamp <= TTL_FOLDERS[entry.parent.name]:
        raise NotAClonePathError(f"{entry} is not past its time limit")
    return entry


def _tracked(clone: Path, main: Path) -> bool:
    """Whether git tracks ``clone`` or a file in it; so it counts when git cannot tell."""
    asked = run_git(main, "ls-files", "--error-unmatch", "--", str(path_relative_to(clone, main)))
    return asked.returncode != _GIT_MATCHES_NOTHING


def _newest_write(clone: Path) -> float:
    """When something in ``clone`` was last written, by the newest time in it; no link is followed."""

    def refuse(exc: OSError) -> None:
        raise exc

    newest = clone.lstat().st_mtime
    for directory, folders, files in os.walk(clone, onerror=refuse):
        for name in (*folders, *files):
            newest = max(newest, (Path(directory) / name).lstat().st_mtime)
    return newest


# ---- the verdict ------------------------------------------------------------------------------


def _judge(
    clone: Path,
    entry: Path | None,
    main: Path,
    seams: CloneSeams,
    *,
    trees: tuple[LinkedTree, ...] | None = None,
    known_as: Path | None = None,
) -> CloneVerdict:
    """Every reason to keep ``clone``.

    ``trees`` are its linked worktrees where they were renamed to, and ``known_as`` its own path
    before its rename. After that one git answers in none of the worktrees any more, so what
    changed in them since is told by the time of the change: a file moved in with an old time
    between the last two checks is not seen.
    """
    git_dir = clone / ".git"
    inner, strays = submodules(git_dir, clone)
    reasons = [*_in_use(clone, entry, seams), *_borrowers(known_as or clone, clone, main)]
    reasons += _git_wrote_lately(git_dir, seams)
    holders: tuple[str, ...] = ()
    untrusted = [
        *_own_state(git_dir),
        *_own_settings(clone, git_dir),
        *(f"{stray} is no submodule's repository, so it is not judged" for stray in strays),
        *(reason for one in inner for reason in _submodule_state(one, clone, seams)),
    ]
    if untrusted:
        # With one of these git may run the clone's own programs or see too little.
        return CloneVerdict(clone, (*reasons, *untrusted))
    listed = linked_trees(clone / ".git")
    trees = listed if trees is None else trees
    places = tuple(tree.place for tree in trees)
    if {tree.admin for tree in listed} != {tree.admin for tree in trees}:
        reasons.append("its linked worktrees changed")
    try:
        in_trees = [
            f"its linked worktree {tree.place}{reason}"
            for tree in trees
            for reason in _tree_reasons(tree, main, seams, git_answers=known_as is None)
        ]
        reasons += in_trees
        folders = frozenset(one.place for one in inner)
        reasons += _files(clone, places, folders)
        live = _live_remotes(clone, main, seams)
        holders = live.holders
        reasons += live.unread
        if holders and not in_trees:
            reasons += _unheld(clone, git_dir, trees, main, live)
        for one in inner:
            of_it = f"its submodule {one.name}"
            reasons += [f"{of_it}: {reason}" for reason in _files(one.place, (), folders)]
            live = _live_remotes(one.place, main, seams)
            holders += tuple(f"{holder} of {of_it}" for holder in live.holders)
            left = _unheld(one.place, one.git_dir, (), main, live) if live.holders else live.unread
            reasons += [f"{of_it}: {reason}" for reason in left]
    except _UnreadableError as exc:
        reasons.append(str(exc))
    return CloneVerdict(clone, tuple(reasons), holders, places)


def _submodule_state(one: Submodule, clone: Path, seams: CloneSeams) -> list[str]:
    """Every reason to keep ``one`` that is found without asking git in it for its files."""
    problem = one.problem(clone)
    if problem is not None:
        return [f"its submodule {one.name} {problem}"]
    reasons = [
        *_git_wrote_lately(one.git_dir, seams),
        *_own_state(one.git_dir),
        *_own_settings(one.place, one.git_dir, allowed=_OWN_FOLDER),
    ]
    if (one.git_dir / "index.lock").exists():
        reasons.append("its index is locked")
    if linked_trees(one.git_dir):
        reasons.append("it has linked worktrees, which are not judged")
    return [f"its submodule {one.name}: {reason}" for reason in reasons]


def _git_wrote_lately(git_dir: Path, seams: CloneSeams) -> list[str]:
    if seams.now_fn() - last_git_write(git_dir) < QUIET_HOURS * _SECONDS_PER_HOUR:
        return [f"git wrote to it in the last {QUIET_HOURS} hours"]
    return []


def _tree_reasons(
    tree: LinkedTree, main: Path, seams: CloneSeams, *, git_answers: bool
) -> list[str]:
    """Every reason to keep the linked worktree ``tree``, its commits aside."""
    problem = tree.problem(main) if git_answers else None
    if problem is not None:
        return [f" {problem}"]
    scratch = _scratch(main)
    in_scratch = path_is_relative_to(tree.place, scratch) and tree.place != scratch
    reasons = _in_use(tree.place, _entry_of(tree.place, main) if in_scratch else None, seams)
    if seams.now_fn() - _newest_write(tree.place) < QUIET_HOURS * _SECONDS_PER_HOUR:
        reasons.append(f"it was written to in the last {QUIET_HOURS} hours")
    reasons += _git_wrote_lately(tree.admin, seams)
    if any(names for _directory, _below, names in os.walk(tree.admin / "refs")):
        reasons.append("it has refs of its own, which are not judged")
    if any(repositories_below(tree.admin)):
        reasons.append("it has a submodule's repository, which is not judged")
    reasons += _own_state(tree.admin)
    if git_answers:
        reasons += _files(tree.place)
    return [f": {reason}" for reason in reasons]


def _git(place: Path, *args: str, stdin: str | None = None, lend: Path | None = None) -> str:
    env = None if lend is None else {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(lend)}
    result = run_git(
        place, *args, timeout=Timeout.GIT_WORKTREE_STATUS_RETRY, env=env, stdin_text=stdin
    )
    if result.returncode != 0:
        raise _UnreadableError(f"git {args[0]} failed, so it cannot be judged")
    return result.stdout


def _in_use(clone: Path, entry: Path | None, seams: CloneSeams) -> list[str]:
    reasons: list[str] = []
    reading = seams.processes_fn()
    for pid, cwd in reading.cwds.items():
        if any(path_is_relative_to(p, clone) for p in (cwd, *reading.open_paths.get(pid, ()))):
            reasons.append(f"process {pid} works in it or has a file of it open")
    reasons += [
        f"process {pid} ({reading.names.get(pid, '?')}) could not be read, so it may work in it"
        for pid in reading.unreadable
    ]
    live = seams.live_sessions_fn()
    if entry is not None and (
        session_of(entry.name) in live or is_dir_of_live_session(entry.name, live)
    ):
        reasons.append("it is in the directory of a session that was seen lately")
    mount = mount_within(clone, seams.mounts_fn())
    if mount is not None:
        reasons.append(f"a mount lies in it: {mount}")
    return reasons


def _borrowers(known_as: Path, clone: Path, main: Path) -> list[str]:
    git_dir = clone / ".git"
    lenders = [path_relative_to(own, clone) for own in (git_dir, *repositories_below(git_dir)[0])]
    lent = {top / own / "objects" for top in (known_as, clone) for own in lenders}
    return [
        f"{place} borrows its objects"
        for place in dict.fromkeys((*_repositories(main), *_directories(known_as.parent)))
        if place not in (known_as, clone) and not lent.isdisjoint(_alternates(place))
    ]


def _repositories(main: Path) -> Iterator[Path]:
    """The main checkout and every place in scratch that may be a repository."""
    yield main
    scratch = _scratch(main)
    unsorted = [place for place in _directories(scratch) if place.name not in TTL_FOLDERS]
    for entries in (unsorted, *(_directories(scratch / folder) for folder in TTL_FOLDERS)):
        level = entries
        for _depth in range(3):
            yield from level
            level = [
                child
                for place in level
                if not (place / ".git").exists()
                for child in _directories(place)
            ]


def _directories(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    try:
        with os.scandir(directory) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError as exc:
        log_and_continue(logger, exc, reason="an unreadable scratch directory lends nothing")
        return []


def _alternates(place: Path) -> set[Path]:
    """The object directories the repository at ``place`` borrows from, or a submodule there.

    A submodule of a linked worktree keeps its repository below the record of that worktree.
    """
    found: set[Path] = set()
    own = [top for top in (place / ".git", place) if (top / "HEAD").is_file()]
    holders = [*own, *(record for top in own for record in _directories(top / "worktrees"))]
    below = [inner for holder in holders for inner in repositories_below(holder)[0]]
    for git_dir in (place / ".git", place, *below):
        listed = git_dir / _ALTERNATES
        if listed.is_file():
            text = listed.read_text(encoding="utf-8", errors="surrogateescape")
            found |= {
                Path(os.path.realpath(git_dir / "objects" / line)) for line in text.splitlines()
            }
    return found


def _own_state(git_dir: Path) -> list[str]:
    """What the clone's git directory holds that the commit check does not cover."""
    reasons = [
        f"a git operation is in progress ({name})"
        for name in _UNFINISHED
        if (git_dir / name).exists()
    ]
    for name, reason in _HOLDS_MORE:
        store = git_dir / name
        if store.is_dir() and any(store.iterdir()):
            reasons.append(reason)
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        reasons += [
            f"it has a hook of its own, {hook.name}, which no commit holds"
            for hook in sorted(hooks.iterdir())
            if hook.suffix != ".sample" and not _is_our_hook(hook)
        ]
    return reasons


def _is_our_hook(hook: Path) -> bool:
    """True for the hook the daemon writes into every clone it runs in, and rewrites itself."""
    return hook.is_file() and is_daemon_hook(hook.read_text(encoding="utf-8", errors="replace"))


def _own_settings(clone: Path, git_dir: Path, *, allowed: str = "") -> list[str]:
    """Each setting of the clone that keeps git's answers from being trusted, but ``allowed``."""
    listed = run_git(clone, "config", "--local", "--no-includes", "--list", "--name-only", "-z")
    if listed.returncode != 0:
        return ["its git config could not be read"]
    keys = set(listed.stdout.split("\0")) - {allowed}
    named = sorted(key for key in keys if _UNTRUSTED_SETTING.fullmatch(key))
    reasons = [
        f"its own git config sets {key}, so git's answers there are not trusted" for key in named
    ]
    folder = run_git(clone, "config", "--local", "--type=path", "--get", "core.hooksPath")
    if folder.returncode == 0:
        real = Path(os.path.realpath(git_dir))
        hooks = Path(os.path.realpath(clone / folder.stdout.rstrip("\n")))
        if hooks != real / "hooks" and path_is_relative_to(hooks, real):
            reasons.append("core.hooksPath names a folder in .git, which no commit holds")
    return reasons


def _files(
    clone: Path, trees: tuple[Path, ...] = (), judged: frozenset[Path] = frozenset()
) -> list[str]:
    """Changed, untracked and ignored files a removal would lose, and marks that hide a change.

    A folder that holds only linked worktrees (``trees``) is none: each is judged itself, as is
    a submodule in one of the folders ``judged``.
    """
    marked = [
        line for line in _git(clone, "ls-files", "-v").splitlines() if line[0] in "S" + _LOWER
    ]
    reasons = []
    if marked:
        reasons.append(f"{len(marked)} file(s) carry an index mark that has changes hidden")
    for line in _git(clone, "ls-files", "--stage", "-z").split("\0"):
        entry, _tab, name = line.partition("\t")
        inner = clone / name
        # Status is silent on it while its HEAD is the recorded commit, held or not.
        if not entry.startswith(_REPOSITORY_MODE) or inner in judged:
            continue
        if inner.is_dir() and any(inner.iterdir()):
            reasons.append(f"it holds the repository {name}, which is not judged")
    if judged:
        reasons += _moved_submodules(clone)
    lost = [name for name in removal_blockers(clone) if not holds_only(clone / name, trees)]
    if lost:
        more = f" and {len(lost) - _LISTED} more" if len(lost) > _LISTED else ""
        reasons.append(f"it would lose {', '.join(lost[:_LISTED])}{more}")
    return reasons


def _moved_submodules(clone: Path) -> list[str]:
    """Each submodule at another commit than ``HEAD`` records, whatever a setting says to hide."""
    asked = ("diff-index", "--raw", "-z", "--no-renames", "--ignore-submodules=dirty", "HEAD")
    fields = _git(clone, *asked).split("\0")
    return [
        f"its submodule {name} is at another commit than the one recorded"
        for change, name in zip(fields[::2], fields[1::2], strict=False)
        if _REPOSITORY_MODE in change
    ]


_LOWER: Final[str] = "abcdefghijklmnopqrstuvwxyz"
#: The index mode of a commit of another repository.
_REPOSITORY_MODE: Final[str] = "160000 "


# ---- the commits ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _LiveRemotes:
    """The remotes that count and were read just now."""

    names: tuple[str, ...]
    tips: frozenset[str]
    holders: tuple[str, ...]
    #: Why none was read; empty when one was.
    unread: tuple[str, ...]

    def tracks(self, ref: str) -> bool:
        """True for the clone's copy of a ref of one of them."""
        return any(ref.startswith(f"refs/remotes/{name}/") for name in self.names)


def _live_remotes(clone: Path, main: Path, seams: CloneSeams) -> _LiveRemotes:
    names: list[str] = []
    tips: set[str] = set()
    holders: list[str] = []
    unread: list[str] = []
    for name in _git(clone, "remote").splitlines():
        url = _git(clone, "remote", "get-url", name).strip()
        if not url.startswith(_FILE_SCHEME) and _OTHER_HOST.match(url):
            listing = seams.listing_fn(main, url)
            if listing.failure is None:
                tips |= {sha for _ref, sha in listing.refs}
                names.append(name)
                holders.append(f"the remote {name}")
            else:
                # An address can carry a credential, and git repeats it.
                said = listing.failure.replace(url, name)
                unread.append(f"the remote {name} could not be read: {said}")
        elif _is_main(clone, url, main):
            tips |= set(
                _git(
                    main, "for-each-ref", "--format=%(objectname)", "refs/heads", "refs/tags"
                ).split()
            )
            names.append(name)
            holders.append(f"the main checkout {main}")
    if not holders and not unread:
        unread.append(
            "it has no remote on another host and none that is the main checkout, so nothing can "
            "be proven: whoever made it removes it"
        )
    return _LiveRemotes(
        tuple(names), frozenset(tips), tuple(holders), () if holders else tuple(unread)
    )


def _is_main(clone: Path, url: str, main: Path) -> bool:
    real = Path(os.path.realpath(clone / url.removeprefix(_FILE_SCHEME)))
    top = Path(os.path.realpath(main))
    return real in (top, top / ".git")


def _unheld(
    clone: Path, git_dir: Path, trees: tuple[LinkedTree, ...], main: Path, live: _LiveRemotes
) -> list[str]:
    """The commits and tags of the clone and its linked worktrees that no live ref holds."""
    reasons: list[str] = []
    tips = live.tips
    starts = {_git(clone, "rev-parse", "HEAD").strip(), *_reflog_shas(git_dir / "logs", live)}
    for tree in trees:
        starts |= _reflog_shas(tree.admin / "logs", live)
        head = (tree.admin / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):  # a branch is among the refs of the clone
            starts.add(head)
    listed = _git(
        clone, "for-each-ref", "--format=%(refname) %(objectname) %(objecttype) %(*objecttype)"
    )
    for line in listed.splitlines():
        ref, sha, kind, *peeled = line.split()
        if live.tracks(ref):
            continue
        if kind == "tag" and sha not in tips:
            reasons.append(f"the tag {ref.removeprefix('refs/tags/')} is only there")
        if (peeled or [kind])[-1] != "commit":
            reasons.append(f"{ref} names no commit, so it is not judged")
            continue
        starts.add(sha)
    objects = _git(main, "rev-parse", "--path-format=absolute", "--git-path", "objects").strip()
    asked = "\n".join([*sorted(starts), "--not", *sorted(tips)]) + "\n"
    left = _git(
        clone, "rev-list", "--ignore-missing", "--stdin", stdin=asked, lend=Path(objects)
    ).split()
    if left:
        named = ", ".join(sha[:_SHORT] for sha in left[:_LISTED])
        more = f" and {len(left) - _LISTED} more" if len(left) > _LISTED else ""
        reasons.append(f"no live branch or tag holds {len(left)} commit(s): {named}{more}")
    return reasons


def _reflog_shas(logs: Path, live: _LiveRemotes) -> set[str]:
    """Every commit the reflogs name, but for those of the copies of a live remote's refs."""
    found: set[str] = set()
    for directory, _below, names in os.walk(logs):
        for name in names:
            log = Path(directory) / name
            if live.tracks(path_relative_to(log, logs).as_posix()):
                continue
            text = log.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                found.update(
                    sha for sha in line.split()[:2] if _SHA.fullmatch(sha) and int(sha, 16)
                )
    return found


__all__ = [
    "CloneSeams",
    "CloneVerdict",
    "NotAClonePathError",
    "judge_clone",
    "remove_clone",
]
