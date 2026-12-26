"""Removing one expired clone in scratch, named by path, when nothing exists there alone (GitHub #1113).

The time-limit sweep keeps every entry that holds a repository. This is the way out for one full
clone: each check must prove at that moment that nothing would be lost, and whatever cannot be
read refuses with the reason named. It is never run by itself, and never over more than one clone.

The clone is not trusted. Its own config may name programs (a file monitor, a filter), so git
reads its status only once the config names none, and a remote is listed from the main checkout,
with the user's own setup, never from inside the clone. A remote counts when it is on another
host, or when it is the main checkout, whose branches ``delete-branch`` guards; any other folder
may go tomorrow.

Repositories that borrow the clone's objects are looked for in the main checkout and in scratch,
to two directory levels in an entry; one elsewhere is not seen.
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
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading, read_process_cwds
from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    collect_mount_points,
    linked_component,
    mount_within,
    session_of,
    stamp_of,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.remote_refs import RemoteRefs, list_remote_refs

logger = logging.getLogger(__name__)

#: How long nothing in the clone's git directory was written before it may go.
QUIET_HOURS: Final[int] = 6
_SECONDS_PER_HOUR: Final[int] = 3600
_LISTED: Final[int] = 5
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
    ("worktrees", "it has a linked worktree: remove that first with `worktree-reap`"),
    ("modules", "it has a submodule's repository, which is not judged"),
    ("lfs/objects", "it holds large file objects, which no remote listing shows"),
)
#: Settings of the clone itself that run a program, read another file, or hide a change.
_UNTRUSTED_SETTING: Final[re.Pattern[str]] = re.compile(
    r"filter\..*\.(?:clean|smudge|process)|core\.(?:fsmonitor|worktree|ignorestat)"
    r"|include\.path|includeif\..*|extensions\.(?:refstorage|worktreeconfig)"
    r"|status\.showuntrackedfiles",
    re.IGNORECASE,
)
_WRITTEN_BY_USE: Final[tuple[str, ...]] = ("HEAD", "index", "FETCH_HEAD", "logs/HEAD")
_SHA: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_FILE_SCHEME: Final[str] = "file://"
#: ``scheme://host`` or ``user@host:path``: an address on another host.
_OTHER_HOST: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9+.-]*://[^/]|[^/:-][^/:]*:(?!:)")
_ALTERNATES: Final[str] = "objects/info/alternates"


class NotAClonePathError(ValueError):
    """The path does not name a full clone in an expired scratch entry; the message says why."""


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


@dataclass(frozen=True)
class CloneVerdict:
    """Why the clone stays (every reason found), or what holds its commits."""

    clone: Path
    reasons: tuple[str, ...] = ()
    holders: tuple[str, ...] = ()

    @property
    def removable(self) -> bool:
        """True when nothing refused."""
        return not self.reasons


def judge_clone(clone: Path, *, main: Path, seams: CloneSeams) -> CloneVerdict:
    """The verdict on the clone at ``clone``, in the scratch of the checkout ``main``.

    Raises:
        NotAClonePathError: ``clone`` is not a full clone in an expired entry.
    """
    entry = _expired_entry(clone, main, seams.now_fn())
    return _judge(clone.absolute(), entry, main, seams, known_as=clone.absolute())


def remove_clone(clone: Path, *, main: Path, seams: CloneSeams) -> CloneVerdict:
    """Delete the clone when its verdict allows it; the verdict is returned either way.

    The clone is renamed first and judged again under that name, so a process that opened it by
    its path in between finds nothing, and work that arrived in between puts it back.
    """
    first = judge_clone(clone, main=main, seams=seams)
    if not first.removable:
        return first
    place = first.clone
    aside = place.with_name(f"{place.name}.removing-{os.getpid()}")
    place.rename(aside)
    second: CloneVerdict | None = None
    try:
        seams.before_recheck_fn(aside)
        entry = aside if _is_entry(place, main) else _entry_of(place, main)
        second = _judge(aside, entry, main, seams, known_as=place)
    finally:
        if second is None or not second.removable:
            aside.rename(place)
    if second.removable:
        shutil.rmtree(aside)
    return replace(second, clone=place)


# ---- which path -------------------------------------------------------------------------------


def _scratch(main: Path) -> Path:
    return main / ProjectPath.SCRATCH_DIR


def _entry_of(clone: Path, main: Path) -> Path:
    """The scratch entry ``clone`` is or lies in."""
    scratch = _scratch(main)
    if not path_is_relative_to(clone, scratch):
        raise NotAClonePathError(f"{clone} is not in {scratch}")
    parts = clone.relative_to(scratch).parts
    if len(parts) < 2 or ".." in parts or parts[0] not in TTL_FOLDERS:
        raise NotAClonePathError(f"{clone} is not an entry of a time-limit folder, nor in one")
    return scratch / parts[0] / parts[1]


def _is_entry(clone: Path, main: Path) -> bool:
    return _entry_of(clone, main) == clone


def _expired_entry(given: Path, main: Path, now: float) -> Path:
    clone = given.absolute()
    entry = _entry_of(clone, main)
    if linked_component(main) is not None:
        raise NotAClonePathError(f"{_scratch(main)} is behind a link")
    for place in (clone, *clone.parents):
        if place == _scratch(main):
            break
        if place.is_symlink():
            raise NotAClonePathError(f"{place} is a link")
    if (clone / ".git").is_file():
        raise NotAClonePathError(f"{clone} is a linked worktree: `worktree-reap` removes it")
    if not (clone / ".git").is_dir() or (clone / ".git").is_symlink():
        raise NotAClonePathError(f"{clone} is not a clone with a `.git` directory of its own")
    stamp = stamp_of(entry.name, now=now)
    if stamp is None or now - stamp <= TTL_FOLDERS[entry.parent.name]:
        raise NotAClonePathError(f"{entry} is not past its time limit")
    return entry


# ---- the verdict ------------------------------------------------------------------------------


def _judge(
    clone: Path, entry: Path, main: Path, seams: CloneSeams, *, known_as: Path
) -> CloneVerdict:
    """Every reason to keep ``clone``; ``known_as`` is its path before the rename."""
    reasons = [*_in_use(clone, entry, seams), *_borrowers(known_as, clone, main)]
    holders: tuple[str, ...] = ()
    untrusted = [*_own_state(clone / ".git"), *_own_settings(clone)]
    if untrusted:
        # With one of these git may run the clone's own programs or see too little.
        return CloneVerdict(clone, (*reasons, *untrusted))
    try:
        reasons += _files(clone)
        tips, holders, unread = _live_tips(clone, main, seams)
        reasons += unread
        if holders:
            reasons += _unheld(clone, main, tips)
    except _UnreadableError as exc:
        reasons.append(str(exc))
    return CloneVerdict(clone, tuple(reasons), holders)


def _git(place: Path, *args: str, stdin: str | None = None, lend: Path | None = None) -> str:
    env = None if lend is None else {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(lend)}
    result = run_git(
        place, *args, timeout=Timeout.GIT_WORKTREE_STATUS_RETRY, env=env, stdin_text=stdin
    )
    if result.returncode != 0:
        raise _UnreadableError(f"git {args[0]} failed, so it cannot be judged")
    return result.stdout


def _in_use(clone: Path, entry: Path, seams: CloneSeams) -> list[str]:
    reasons: list[str] = []
    reading = seams.processes_fn()
    for pid, cwd in reading.cwds.items():
        if any(path_is_relative_to(p, clone) for p in (cwd, *reading.open_paths.get(pid, ()))):
            reasons.append(f"process {pid} works in it or has a file of it open")
    reasons += [
        f"process {pid} ({reading.names.get(pid, '?')}) could not be read, so it may work in it"
        for pid in reading.unreadable
    ]
    if session_of(entry.name) in seams.live_sessions_fn():
        reasons.append("it is in the directory of a session that was seen lately")
    mount = mount_within(clone, seams.mounts_fn())
    if mount is not None:
        reasons.append(f"a mount lies in it: {mount}")
    newest = max(
        (_written(clone / ".git" / name) for name in _WRITTEN_BY_USE),
        default=0.0,
    )
    if seams.now_fn() - newest < QUIET_HOURS * _SECONDS_PER_HOUR:
        reasons.append(f"git wrote to it in the last {QUIET_HOURS} hours")
    return reasons


def _written(path: Path) -> float:
    return path.stat().st_mtime if path.exists() else 0.0


def _borrowers(known_as: Path, clone: Path, main: Path) -> list[str]:
    lent = {known_as / ".git" / "objects", clone / ".git" / "objects"}
    return [
        f"{place} borrows its objects"
        for place in _repositories(main)
        if place not in (known_as, clone) and not lent.isdisjoint(_alternates(place))
    ]


def _repositories(main: Path) -> Iterator[Path]:
    """The main checkout and every place in scratch that may be a repository."""
    yield main
    for folder in TTL_FOLDERS:
        level = _directories(_scratch(main) / folder)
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
    """The object directories the repository at ``place`` borrows from."""
    found: set[Path] = set()
    for git_dir in (place / ".git", place):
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
    return reasons


def _own_settings(clone: Path) -> list[str]:
    """Each setting of the clone that keeps git's answers from being trusted."""
    listed = run_git(clone, "config", "--local", "--no-includes", "--list", "--name-only", "-z")
    if listed.returncode != 0:
        return ["its git config could not be read"]
    named = sorted({key for key in listed.stdout.split("\0") if _UNTRUSTED_SETTING.fullmatch(key)})
    return [
        f"its own git config sets {key}, so git's answers there are not trusted" for key in named
    ]


def _files(clone: Path) -> list[str]:
    """Changed, untracked and ignored files a removal would lose, and marks that hide a change."""
    marked = [
        line for line in _git(clone, "ls-files", "-v").splitlines() if line[0] in "S" + _LOWER
    ]
    reasons = []
    if marked:
        reasons.append(f"{len(marked)} file(s) carry an index mark that has changes hidden")
    lost = removal_blockers(clone)
    if lost:
        more = f" and {len(lost) - _LISTED} more" if len(lost) > _LISTED else ""
        reasons.append(f"it would lose {', '.join(lost[:_LISTED])}{more}")
    return reasons


_LOWER: Final[str] = "abcdefghijklmnopqrstuvwxyz"


# ---- the commits ------------------------------------------------------------------------------


def _live_tips(
    clone: Path, main: Path, seams: CloneSeams
) -> tuple[frozenset[str], tuple[str, ...], list[str]]:
    """``(tips, who holds them, why a remote was not read)`` of the remotes that count."""
    tips: set[str] = set()
    holders: list[str] = []
    unread: list[str] = []
    for name in _git(clone, "remote").splitlines():
        url = _git(clone, "remote", "get-url", name).strip()
        if not url.startswith(_FILE_SCHEME) and _OTHER_HOST.match(url):
            listing = seams.listing_fn(main, url)
            if listing.failure is None:
                tips |= {sha for _ref, sha in listing.refs}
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
            holders.append(f"the main checkout {main}")
    if not holders and not unread:
        unread.append(
            "it has no remote on another host and none that is the main checkout, so nothing can "
            "be proven: whoever made it removes it"
        )
    return frozenset(tips), tuple(holders), [] if holders else unread


def _is_main(clone: Path, url: str, main: Path) -> bool:
    real = Path(os.path.realpath(clone / url.removeprefix(_FILE_SCHEME)))
    top = Path(os.path.realpath(main))
    return real in (top, top / ".git")


def _unheld(clone: Path, main: Path, tips: frozenset[str]) -> list[str]:
    """The commits and tags of the clone that no live ref holds."""
    reasons: list[str] = []
    starts = {_git(clone, "rev-parse", "HEAD").strip(), *_reflog_shas(clone / ".git" / "logs")}
    listed = _git(
        clone, "for-each-ref", "--format=%(refname) %(objectname) %(objecttype) %(*objecttype)"
    )
    for line in listed.splitlines():
        ref, sha, kind, *peeled = line.split()
        if ref.startswith("refs/remotes/"):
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


def _reflog_shas(logs: Path) -> set[str]:
    """Every commit the reflogs name, but for those of remote-tracking refs."""
    found: set[str] = set()
    for directory, below, names in os.walk(logs):
        here = Path(directory)
        if here == logs / "refs" and "remotes" in below:
            below.remove("remotes")
        for name in names:
            text = (here / name).read_text(encoding="utf-8", errors="replace")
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
