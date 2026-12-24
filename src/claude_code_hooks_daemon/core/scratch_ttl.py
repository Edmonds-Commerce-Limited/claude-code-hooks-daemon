"""Scratch by declared time limit: four folders and a plain sweep (Plan 00665 DESIGN-scratch-ttl.md).

An entry's age is the unix stamp in its name (``<unix seconds>-<name>``, set by ``scratch new``); an
unstamped stray ages from its ctime. Skeleton only: the folder table, the report shape and the seams
are fixed here so the tests fail on their own assertions. The sweep is built against those tests.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)

#: Each folder and its limit in seconds; there are no other limits (design section 1).
TTL_FOLDERS: Final[Mapping[str, float]] = MappingProxyType(
    {"ttl-1m": 60.0, "ttl-5m": 300.0, "ttl-60m": 3600.0, "ttl-24h": 86400.0}
)


@dataclass(frozen=True)
class SweepReport:
    """What one sweep did.

    ``events`` holds one ``(path, outcome, age seconds)`` per entry it acted on or left;
    ``incomplete`` is True when the run stopped at its budget and the next run resumes.
    """

    removed: tuple[Path, ...] = ()
    events: tuple[tuple[Path, str, float], ...] = ()
    left_for_the_worktree_rule: tuple[Path, ...] = ()
    failed: tuple[Path, ...] = ()
    incomplete: bool = False


#: The limit a stray outside the four folders is given (design section 4).
STRAY_LIMIT_SECONDS: Final[float] = TTL_FOLDERS["ttl-24h"]
#: The earliest value a real stamp can have (2023-11): anything lower is not a stamp.
EARLIEST_STAMP: Final[int] = 1_700_000_000
#: How far ahead of the clock a stamp may be and still be clock skew (design 8.01).
SKEW_SECONDS: Final[int] = 300
#: Names in the root that are not entries.
_NOT_ENTRIES: Final[frozenset[str]] = frozenset({".gitignore"})
#: Exactly ten ASCII digits, a dash, then a name: the only shape read as a stamp.
_STAMPED: Final[re.Pattern[str]] = re.compile(r"([0-9]{10})-(.+)", re.ASCII | re.DOTALL)

OUTCOME_REMOVED: Final[str] = "removed"
OUTCOME_LEFT: Final[str] = "left-for-worktree-rule"
OUTCOME_FAILED: Final[str] = "failed"


#: The folder a session's day directory lives in, and that directory's name shape (group 1 = id).
_SESSION_FOLDER: Final[str] = "ttl-24h"
_DAY_SESSION_DIR: Final[re.Pattern[str]] = re.compile(
    r"[0-9]{10}-s-[0-9]{8}-([A-Za-z0-9][A-Za-z0-9_-]{0,127})", re.ASCII
)


class _BudgetSpent(Exception):
    """The run's budget ran out part-way; the next run resumes."""


def stamp_of(name: str, *, now: float) -> int | None:
    """The creation stamp in ``name``, or None when the name carries no valid one.

    Strict on purpose, since the stamp decides what is deleted: exactly ten ASCII digits and a
    dash, with a value from :data:`EARLIEST_STAMP` to ``now`` plus :data:`SKEW_SECONDS`.
    """
    match = _STAMPED.fullmatch(name)
    if match is None:
        return None
    value = int(match.group(1))
    if value < EARLIEST_STAMP or value > now + SKEW_SECONDS:
        return None
    return value


def _real_ctime(path: Path) -> float:
    return os.lstat(path).st_ctime


def _real_device(path: Path) -> int:
    return os.lstat(path).st_dev


def _walk_bottom_up(entry: Path, check_budget: Callable[[], None]) -> list[tuple[Path, bool]]:
    """Every path under a directory ``entry``, children before parents; links are never followed.

    ``check_budget`` runs before each directory below ``entry`` is listed (the entry itself was
    checked just before its judgement), so a deep tree's walk alone cannot overrun the run's
    budget; it raises, and nothing of the entry has been removed yet.
    """
    found: list[tuple[Path, bool]] = []
    pending = [entry]
    ordered_dirs: list[Path] = []
    while pending:
        current = pending.pop()
        if current != entry:
            check_budget()
        try:
            with os.scandir(current) as listing:
                for child in listing:
                    path = Path(child.path)
                    if child.is_dir(follow_symlinks=False):
                        pending.append(path)
                    else:
                        found.append((path, False))
        except FileNotFoundError:
            if current == entry:
                raise
            # A child that went between being found and being listed (its owner tidying, or a
            # second runner) is already gone, with all it held; the rest of the entry goes on.
            continue
        ordered_dirs.append(current)
    found.extend((directory, True) for directory in reversed(ordered_dirs))
    return found


def _holds_a_git(paths: list[tuple[Path, bool]]) -> bool:
    return any(path.name == ".git" for path, _is_dir in paths)


class _Sweep:
    """One run: the clock, the budget and the seams, and what it has done so far."""

    def __init__(
        self,
        root: Path,
        now: float,
        ctime_of: Callable[[Path], float],
        device_of: Callable[[Path], int],
        remove_tree: Callable[[Path], None] | None,
        clock: Callable[[], float],
        budget_seconds: float | None,
        strays: bool = True,
        live_session_ids: frozenset[str] = frozenset(),
    ) -> None:
        self.root = root
        self.strays = strays
        self.live_session_ids = live_session_ids
        self.now = now
        self.ctime_of = ctime_of
        self.device_of = device_of
        self.remove_tree = remove_tree
        self.clock = clock
        self.deadline = None if budget_seconds is None else clock() + budget_seconds
        self.root_device = device_of(root)
        self.removed: list[Path] = []
        self.left: list[Path] = []
        self.failed: list[Path] = []
        self.events: list[tuple[Path, str, float]] = []

    def check_budget(self) -> None:
        if self.deadline is not None and self.clock() > self.deadline:
            raise _BudgetSpent

    def _is_live_session_dir(self, entry: Path) -> bool:
        """A ``<unix>-s-<YYYYMMDD>-<sid>`` directory whose session is in the sightings record."""
        match = _DAY_SESSION_DIR.fullmatch(entry.name)
        return match is not None and match.group(1) in self.live_session_ids

    def age_of(self, entry: Path) -> float:
        stamp = stamp_of(entry.name, now=self.now)
        if stamp is not None:
            return self.now - stamp
        return self.now - self.ctime_of(entry)

    def judge(self, entry: Path, limit: float) -> None:
        """Remove ``entry`` when it is past ``limit``; leave a ``.git`` holder; record the outcome."""
        age: float | None = None
        is_dir = entry.is_dir() and not entry.is_symlink()
        try:
            age = self.age_of(entry)
        except FileNotFoundError as exc:
            log_and_continue(
                logger, exc, reason="the entry went before it was judged", level=logging.DEBUG
            )
        if age is None or age <= limit:
            return
        self.check_budget()
        try:
            if is_dir:
                self._remove_directory(entry, age)
            else:
                entry.unlink(missing_ok=True)
                self._removed(entry, age)
        except FileNotFoundError as exc:
            log_and_continue(
                logger, exc, reason="something else removed part of the entry", level=logging.DEBUG
            )
            self._removed_if_gone(entry, age)
        except OSError as exc:
            log_and_continue(
                logger, exc, reason="the entry is reported as failed", level=logging.INFO
            )
            self._fail(entry, age)

    def _remove_directory(self, entry: Path, age: float) -> None:
        """Remove a directory entry; an ``OSError`` on the way is the caller's to judge."""
        paths = _walk_bottom_up(entry, self.check_budget)
        if _holds_a_git(paths):
            self.left.append(entry)
            self.events.append((entry, OUTCOME_LEFT, age))
            return
        if any(self.device_of(path) != self.root_device for path, _is_dir in paths):
            self._fail(entry, age)
            return
        if self.remove_tree is not None:
            self.remove_tree(entry)
        else:
            self._remove_paths(paths)
        self._removed(entry, age)

    def _remove_paths(self, paths: list[tuple[Path, bool]]) -> None:
        for path, is_dir in paths:
            if is_dir:
                try:
                    path.rmdir()
                except FileNotFoundError as exc:
                    log_and_continue(
                        logger, exc, reason="the directory is already gone", level=logging.DEBUG
                    )
            else:
                self.check_budget()
                path.unlink(missing_ok=True)

    def _removed_if_gone(self, entry: Path, age: float) -> None:
        """ENOENT is success only when the entry itself is gone (by lstat); else the next run."""
        if not os.path.lexists(entry):
            self._removed(entry, age)

    def _removed(self, entry: Path, age: float) -> None:
        self.removed.append(entry)
        self.events.append((entry, OUTCOME_REMOVED, age))

    def _fail(self, entry: Path, age: float) -> None:
        self.failed.append(entry)
        self.events.append((entry, OUTCOME_FAILED, age))

    def run(self) -> bool:
        """Judge every entry; True when the budget stopped the run before the end."""
        try:
            children = sorted(self.root.iterdir())
        except FileNotFoundError:
            return False
        except OSError:
            # An unlistable root is reported, never raised to the prompt-time runner.
            self._fail(self.root, 0.0)
            return False
        try:
            for child in children:
                if child.name in _NOT_ENTRIES:
                    continue
                limit = TTL_FOLDERS.get(child.name)
                if limit is None:
                    if self.strays:
                        self.judge(child, STRAY_LIMIT_SECONDS)
                    continue
                if child.is_symlink() or not child.is_dir():
                    self._fail(child, 0.0)
                    continue
                try:
                    entries = sorted(child.iterdir())
                except OSError:
                    # A folder that cannot be listed fails alone; the other folders still run.
                    self._fail(child, 0.0)
                    continue
                for entry in entries:
                    if child.name == _SESSION_FOLDER and self._is_live_session_dir(entry):
                        continue
                    self.judge(entry, limit)
        except _BudgetSpent:
            return True
        return False

    def report(self, incomplete: bool) -> SweepReport:
        return SweepReport(
            removed=tuple(self.removed),
            events=tuple(self.events),
            left_for_the_worktree_rule=tuple(self.left),
            failed=tuple(self.failed),
            incomplete=incomplete,
        )


def sweep_scratch(
    root: Path,
    *,
    now: float,
    ctime_of: Callable[[Path], float] | None = None,
    device_of: Callable[[Path], int] | None = None,
    remove_tree: Callable[[Path], None] | None = None,
    clock: Callable[[], float] | None = None,
    budget_seconds: float | None = None,
    strays: bool = True,
    live_session_ids: frozenset[str] = frozenset(),
) -> SweepReport:
    """Remove every entry under ``root`` past its folder's limit. ``None`` seams mean the real ones.

    No verdicts and no state: an entry goes when its stamp (or, unstamped, its ctime) plus its
    folder's limit is before ``now``. An entry holding a ``.git`` anywhere is left for the worktree
    rule; one with a mount below it fails with nothing removed; a link is removed as a link. A
    symlinked root or folder is refused. A run past ``budget_seconds`` stops and the next resumes.
    ``strays=False`` walks the four folders only: the prompt-time runner stamps a root stray into
    ``ttl-24h`` instead, so ctime never decides a removal there. A ``ttl-24h`` entry shaped
    ``<unix>-s-<YYYYMMDD>-<session id>`` is spared while its id is in ``live_session_ids``.
    """
    if root.is_symlink():
        return SweepReport(failed=(root,))
    if not root.is_dir():
        return SweepReport()
    sweep = _Sweep(
        root,
        now,
        ctime_of if ctime_of is not None else _real_ctime,
        device_of if device_of is not None else _real_device,
        remove_tree,
        clock if clock is not None else time.monotonic,
        budget_seconds,
        strays,
        live_session_ids,
    )
    return sweep.report(sweep.run())


LIMITS: Final[tuple[str, ...]] = tuple(folder.removeprefix("ttl-") for folder in TTL_FOLDERS)

MAX_NAME_BYTES: Final[int] = 200
"""UTF-8 bytes: room under the 255-byte file-name limit for the stamp, its dash and a clash suffix."""

_LINE_BREAKING: Final[frozenset[str]] = frozenset({"Zl", "Zp"})
"""U+2028 and U+2029: not controls by category, but some readers split lines on them."""

_MAX_CLASH_SUFFIX: Final[int] = 1000

_SESSION_ID: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", re.ASCII)

_SHORT_ID_LENGTH: Final[int] = 8
_STRICT_SESSION_ID: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9]{8}[A-Za-z0-9_-]{0,120}")


class SessionError(Exception):
    """A session directory or entry could not be made or read; the message says why."""


def check_session_id(session_id: str) -> str:
    """The id's first 8 characters; raises SessionError for an id outside the strict charset."""
    if _STRICT_SESSION_ID.fullmatch(session_id) is None:
        raise SessionError("the session id is missing or holds characters outside [A-Za-z0-9_-]")
    return session_id[:_SHORT_ID_LENGTH]


def _plain_segment(name: str) -> bool:
    if not name or len(name.encode("utf-8")) > MAX_NAME_BYTES or name[0] in ".-" or "/" in name:
        return False
    # Every Unicode control, format, surrogate, private or unassigned character (category C*),
    # C1 controls such as NEL included, and the line and paragraph separators: none can forge
    # an event line or a path a reader splits.
    return not any(
        unicodedata.category(char)[0] == "C" or unicodedata.category(char) in _LINE_BREAKING
        for char in name
    )


def _ttl_folder(root: Path, folder: str) -> Path:
    """``root/folder``, absolute and made if missing; a symlinked root or folder is refused."""
    root = root.absolute()
    if root.is_symlink():
        raise ValueError(f"the scratch root is a symlink, and is never written through: {root}")
    root.mkdir(parents=True, exist_ok=True)
    path = root / folder
    if path.is_symlink():
        raise ValueError(f"the scratch folder is a symlink, and is never written through: {path}")
    path.mkdir(exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"the scratch folder is not a plain directory: {path}")
    return path


def new_entry(root: Path, name: str, limit: str, *, now: float) -> Path:
    """Make ``root/ttl-<limit>/<unix>-<name>`` and return it; refuse any other limit or an unsafe name.

    The stamp is the whole seconds of ``now``. A name already taken in that second gets ``-2``,
    ``-3`` and so on; the directory is made exclusively, so two makers never share one.
    """
    if limit not in LIMITS:
        raise ValueError(f"the time limit must be one of {', '.join(LIMITS)}; got {limit!r}")
    if not _plain_segment(name):
        raise ValueError(
            f"the name must be one plain path segment of at most {MAX_NAME_BYTES} UTF-8 bytes, "
            "not starting with '.' or '-', with no '/', no control or format characters and no "
            f"line or paragraph separators; got {name!r}"
        )
    folder = _ttl_folder(root, f"ttl-{limit}")
    base = f"{int(now)}-{name}"
    for n in range(1, _MAX_CLASH_SUFFIX + 1):
        candidate = folder / (base if n == 1 else f"{base}-{n}")
        try:
            candidate.mkdir()
        except FileExistsError as exc:
            log_and_continue(
                logger, exc, reason="the name is taken; the next one is tried", level=logging.DEBUG
            )
            continue
        return candidate
    raise ValueError(f"{_MAX_CLASH_SUFFIX} entries named {base!r} already exist in {folder}")


@dataclass(frozen=True)
class MigrationReport:
    """The one-off migration: each ``(from, to)`` it renamed, and each ``(entry, reason)`` it left."""

    moved: tuple[tuple[Path, Path], ...] = ()
    skipped: tuple[tuple[Path, str], ...] = ()


def migrate_scratch(
    main_scratch: Path,
    worktree_scratches: tuple[Path, ...],
    *,
    now: float,
    process_cwds: tuple[Path, ...],
    device_of: Callable[[Path], int] | None = None,
    rename: Callable[[Path, Path], None] | None = None,
    live_session_ids: tuple[str, ...] = (),
) -> MigrationReport:
    """Rename every existing entry into ``main_scratch/ttl-24h/<now>-<name>``; skip and name the rest.

    The sources are ``main_scratch`` then each of ``worktree_scratches``; an entry already in a TTL
    folder is left as it is, so a second run moves nothing. Nothing is ever deleted: an entry holding
    a ``.git`` (anywhere, links not followed), one with a process cwd inside, one on another
    filesystem, or one whose rename fails is left in place and named. A session directory whose
    session is in ``live_session_ids`` is left until that session ends.
    """
    device = device_of or _real_device
    do_rename = rename or _real_rename
    moved: list[tuple[Path, Path]] = []
    skipped: list[tuple[Path, str]] = []
    for source in (main_scratch, *worktree_scratches):
        try:
            children = sorted(source.iterdir()) if source.is_dir() else []
        except OSError as exc:
            skipped.append((source, f"could not be listed: {type(exc).__name__}"))
            continue
        for entry in children:
            if entry.name in TTL_FOLDERS or entry.name in _NOT_ENTRIES:
                continue
            reason = _why_not_migrated(entry, main_scratch, process_cwds, device, live_session_ids)
            if reason is not None:
                skipped.append((entry, reason))
                continue
            try:
                target = stamp_into_ttl_24h(main_scratch, entry, now=now, rename=do_rename)
            except OSError as exc:
                skipped.append((entry, f"could not be renamed: {type(exc).__name__}"))
                continue
            moved.append((entry, target))
    return MigrationReport(moved=tuple(moved), skipped=tuple(skipped))


def stamp_into_ttl_24h(
    main_scratch: Path,
    entry: Path,
    *,
    now: float,
    rename: Callable[[Path, Path], None] | None = None,
) -> Path:
    """Rename ``entry`` to ``main_scratch/ttl-24h/<now>-<name>`` (a clash gets a suffix, never a merge).

    Never copies: a rename that fails (another filesystem, a permission) leaves ``entry`` in place
    and raises its ``OSError``, with nothing left behind in the folder.
    """
    do_rename = rename or _real_rename
    target = _claim(_ttl_folder(main_scratch, "ttl-24h"), f"{int(now)}-{entry.name}", entry)
    try:
        do_rename(entry, target)
    except OSError:
        _release(target)
        raise
    return target


_OLD_SESSION_DIR: Final[re.Pattern[str]] = re.compile(
    r"s-[0-9]{8}T[0-9]{6}Z-([A-Za-z0-9_-]+)", re.ASCII
)


def _real_rename(source: Path, target: Path) -> None:
    source.rename(target)


def _why_not_migrated(
    entry: Path,
    main_scratch: Path,
    process_cwds: tuple[Path, ...],
    device: Callable[[Path], int],
    live_session_ids: tuple[str, ...],
) -> str | None:
    """Why ``entry`` stays where it is, or None when it moves."""
    session = _OLD_SESSION_DIR.fullmatch(entry.name)
    if session and any(live.startswith(session.group(1)) for live in live_session_ids):
        return "its session is still live: moved once it ends"
    try:
        is_dir = entry.is_dir() and not entry.is_symlink()
        if is_dir and _holds_a_git(_walk_bottom_up(entry, _no_budget)):
            return "holds a .git: left for the worktree rule"
        if device(entry) != device(main_scratch if main_scratch.exists() else main_scratch.parent):
            return "on another filesystem"
    except OSError as exc:
        return f"could not be read: {type(exc).__name__}"
    # A process cwd is a real path (the kernel's /proc/<pid>/cwd) while the entry may be reached
    # through a linked component of the configured root, so both sides are compared real. Only the
    # entry's parent is resolved: a link entry moves as a link, so its target is never its inside.
    real_entry = Path(os.path.realpath(entry.parent)) / entry.name
    for cwd in process_cwds:
        real_cwd = Path(os.path.realpath(cwd))
        if path_is_relative_to(real_cwd, real_entry):
            return "a process has its working directory inside"
    return None


def _no_budget() -> None:
    """The migration runs once, to the end; it has no budget."""


def _claim(folder: Path, base: str, entry: Path) -> Path:
    """Exclusively make a placeholder of ``entry``'s kind for the first free ``base[-n]`` name.

    A rename onto an EMPTY directory (for a directory) or onto a file (for anything else) replaces
    it atomically, so a claimed name is never shared and nothing already there is ever replaced.
    """
    as_dir = entry.is_dir() and not entry.is_symlink()
    for n in range(1, _MAX_CLASH_SUFFIX + 1):
        candidate = folder / (base if n == 1 else f"{base}-{n}")
        try:
            if as_dir:
                candidate.mkdir()
            else:
                os.close(os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError as exc:
            log_and_continue(
                logger, exc, reason="the name is taken; the next one is tried", level=logging.DEBUG
            )
            continue
        return candidate
    raise FileExistsError(f"{_MAX_CLASH_SUFFIX} names {base!r} are taken in {folder}")


def _release(placeholder: Path) -> None:
    """Remove a claimed placeholder the rename never filled."""
    try:
        if placeholder.is_dir() and not placeholder.is_symlink():
            placeholder.rmdir()
        else:
            placeholder.unlink(missing_ok=True)
    except FileNotFoundError as exc:
        log_and_continue(logger, exc, reason="the placeholder is already gone", level=logging.DEBUG)


def scratch_root_for(
    cwd: Path, *, writable: Callable[[Path], bool] | None = None
) -> tuple[Path, str | None]:
    """The scratch root ``cwd`` writes to, and why it is not the main tree's (None when it is).

    The main tree's ``untracked/scratch`` only when it is proven (Plan 00665 S1); otherwise the
    current checkout's own. With C the absolute git common dir and M = dirname(C), M is the main
    tree only when ``core.bare`` is false, ``M/.git`` is the same file as C, ``git -C M rev-parse
    --show-toplevel`` prints M, and ``M/untracked`` can be written.
    """
    cwd = cwd.absolute()
    if writable is not None:
        return _judge_root(cwd, writable)
    key = _cache_key(cwd)
    if key is None:
        return _judge_root(cwd, _real_writable)
    with _ROOT_CACHE_LOCK:
        cached = _ROOT_CACHE.get(key)
    if cached is not None:
        return cached
    judged = _judge_root(cwd, _real_writable)
    with _ROOT_CACHE_LOCK:
        if len(_ROOT_CACHE) >= _ROOT_CACHE_MAX:
            _ROOT_CACHE.clear()
        _ROOT_CACHE[key] = judged
    return judged


#: ``scratch_root_for`` answers, by the nearest ``.git`` above the cwd and that entry's identity:
#: every Write, Edit and Bash event may ask, and four git spawns per event is too slow (#767).
_ROOT_CACHE: dict[tuple[str, str, int, int], tuple[Path, str | None]] = {}
_ROOT_CACHE_LOCK = threading.Lock()
_ROOT_CACHE_MAX: Final[int] = 256


def _cache_key(cwd: Path) -> tuple[str, str, int, int] | None:
    """(cwd, nearest .git, its inode, its mtime): no spawn. A linked worktree's ``.git`` file
    changes only when its link does; a main checkout's ``.git`` directory changes on commits,
    which only costs a re-judgement. None when no ``.git`` is above ``cwd``."""
    for directory in (cwd, *cwd.parents):
        try:
            found = os.lstat(directory / ".git")
        except FileNotFoundError as exc:
            log_and_continue(
                logger, exc, reason="no .git here; the parent is tried", level=logging.DEBUG
            )
            continue
        except OSError as exc:
            log_and_continue(logger, exc, reason="an unreadable .git is judged without the cache")
            return None
        return (str(cwd), str(directory / ".git"), found.st_ino, found.st_mtime_ns)
    return None


def _judge_root(cwd: Path, can_write: Callable[[Path], bool]) -> tuple[Path, str | None]:
    """The uncached S1 proof behind :func:`scratch_root_for`."""
    toplevel = _git_line(cwd, "rev-parse", "--show-toplevel")
    own = (Path(toplevel) if toplevel else cwd) / _SCRATCH
    if toplevel is None:
        return own, NOT_A_CHECKOUT
    common = _git_line(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is None:
        return own, "the git common dir could not be read"
    if _git_line(cwd, "config", "--bool", "core.bare") == "true":
        return own, "the repository is bare: it has no main tree"
    common_dir = Path(common)
    main = common_dir.parent
    try:
        same = (main / ".git").exists() and (main / ".git").samefile(common_dir)
    except OSError as exc:
        return own, f"{main / '.git'} could not be read: {type(exc).__name__}"
    if not same:
        return (
            own,
            f"{main / '.git'} is not the main tree's .git (a separate git dir or a submodule)",
        )
    # --show-toplevel is canonical; --git-common-dir need not be, so compare the real paths.
    top = _git_line(main, "rev-parse", "--show-toplevel")
    if top is None or os.path.realpath(top) != os.path.realpath(main):
        return own, f"{main} is not the top of a work tree"
    if not can_write(main / "untracked"):
        return own, f"{main / 'untracked'} cannot be written"
    return main / _SCRATCH, None


_SCRATCH: Final[Path] = Path("untracked") / "scratch"

NOT_A_CHECKOUT: Final[str] = "not inside a git checkout"
"""The reason for a cwd in no checkout: a caller with a project root asks again from there."""


def _git_line(cwd: Path, *args: str) -> str | None:
    """git's one line of output, or None when git failed (the shared runner never raises)."""
    result = run_git(cwd, *args)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _real_writable(path: Path) -> bool:
    """``path`` can be written, or (missing) its nearest existing parent can be."""
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return probe.is_dir() and os.access(probe, os.W_OK | os.X_OK)


def migration_notice(stamped_at: float) -> str:
    """The one line naming when existing scratch was stamped and when it is removed (UTC)."""

    def utc(stamp: float) -> str:
        return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return (
        "Scratch is now removed by its declared time limit: make each entry with "
        "`hooks-daemon scratch new <name> --ttl <1m|5m|60m|24h>`. Everything already in scratch "
        f"was stamped at {utc(stamped_at)} and is removed at "
        f"{utc(stamped_at + TTL_FOLDERS['ttl-24h'])}. There is no keep: file anything worth "
        "keeping where git carries it."
    )


def session_dir(root: Path, session_id: str, *, now: float) -> Path:
    """Today's (UTC) session directory, ``root/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``, made once a day.

    Later the same UTC day it is the directory already made; only an exact name match counts, so
    another session's directory is never reused. A new day makes a new one and leaves the old.
    """
    return ensure_session_dir(root, session_id, now=now)[0]


def ensure_session_dir(root: Path, session_id: str, *, now: float) -> tuple[Path, bool]:
    """:func:`session_dir`, and whether this call made the directory."""
    if not _SESSION_ID.fullmatch(session_id):
        raise ValueError(f"the session id is outside [A-Za-z0-9_-]: {session_id!r}")
    day = datetime.fromtimestamp(now, UTC).strftime("%Y%m%d")
    folder = _ttl_folder(root, "ttl-24h")
    todays = re.compile(rf"[0-9]{{10}}-s-{day}-{re.escape(session_id)}", re.ASCII)
    existing = sorted(
        child
        for child in folder.iterdir()
        if todays.fullmatch(child.name) and child.is_dir() and not child.is_symlink()
    )
    if existing:
        return existing[0], False
    made = folder / f"{int(now)}-s-{day}-{session_id}"
    # One session's own first calls of a day racing in different seconds can make two; both are
    # stamped and swept on time, and later calls converge on the oldest. No lock is worth that.
    made.mkdir(exist_ok=True)
    return made, True
