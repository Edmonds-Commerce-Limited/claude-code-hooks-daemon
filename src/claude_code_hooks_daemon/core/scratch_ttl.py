"""Scratch by declared time limit: four folders and a plain sweep (Plan 00665 DESIGN-scratch-ttl.md).

An entry's age is the unix stamp in its name (``<unix seconds>-<name>``, set by ``scratch new``); an
unstamped stray ages from its ctime. Skeleton only: the folder table, the report shape and the seams
are fixed here so the tests fail on their own assertions. The sweep is built against those tests.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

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


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return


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
    ) -> None:
        self.root = root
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

    def age_of(self, entry: Path) -> float:
        stamp = stamp_of(entry.name, now=self.now)
        if stamp is not None:
            return self.now - stamp
        return self.now - self.ctime_of(entry)

    def judge(self, entry: Path, limit: float) -> None:
        """Remove ``entry`` when it is past ``limit``; leave a ``.git`` holder; record the outcome."""
        try:
            is_link = entry.is_symlink()
            is_dir = not is_link and entry.is_dir()
            age = self.age_of(entry)
        except FileNotFoundError:
            return
        if age <= limit:
            return
        self.check_budget()
        try:
            if is_dir:
                self._remove_directory(entry, age)
                return
            _unlink(entry)
        except OSError:
            # Not ENOENT (that is success, handled below this level): the filesystem refused.
            self._fail(entry, age)
            return
        self._removed(entry, age)

    def _remove_directory(self, entry: Path, age: float) -> None:
        try:
            paths = _walk_bottom_up(entry, self.check_budget)
        except FileNotFoundError:
            self._removed_if_gone(entry, age)
            return
        if _holds_a_git(paths):
            self.left.append(entry)
            self.events.append((entry, OUTCOME_LEFT, age))
            return
        if any(self.device_of(path) != self.root_device for path, _is_dir in paths):
            self._fail(entry, age)
            return
        try:
            if self.remove_tree is not None:
                self.remove_tree(entry)
            else:
                self._remove_paths(paths)
        except FileNotFoundError:
            self._removed_if_gone(entry, age)
            return
        except OSError:
            self._fail(entry, age)
            return
        self._removed(entry, age)

    def _remove_paths(self, paths: list[tuple[Path, bool]]) -> None:
        for path, is_dir in paths:
            if is_dir:
                try:
                    path.rmdir()
                except FileNotFoundError:
                    continue
            else:
                self.check_budget()
                _unlink(path)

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
) -> SweepReport:
    """Remove every entry under ``root`` past its folder's limit. ``None`` seams mean the real ones.

    No verdicts and no state: an entry goes when its stamp (or, unstamped, its ctime) plus its
    folder's limit is before ``now``. An entry holding a ``.git`` anywhere is left for the worktree
    rule; one with a mount below it fails with nothing removed; a link is removed as a link. A
    symlinked root or folder is refused. A run past ``budget_seconds`` stops and the next resumes.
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
    )
    return sweep.report(sweep.run())


LIMITS: Final[tuple[str, ...]] = tuple(folder.removeprefix("ttl-") for folder in TTL_FOLDERS)

MAX_NAME_BYTES: Final[int] = 200
"""UTF-8 bytes: room under the 255-byte file-name limit for the stamp, its dash and a clash suffix."""

_LINE_BREAKING: Final[frozenset[str]] = frozenset({"Zl", "Zp"})
"""U+2028 and U+2029: not controls by category, but some readers split lines on them."""

_MAX_CLASH_SUFFIX: Final[int] = 1000

_SESSION_ID: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", re.ASCII)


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
        except FileExistsError:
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

    A session directory whose session is in ``live_session_ids`` is left until that session ends.
    """
    del main_scratch, worktree_scratches, now, process_cwds, device_of, rename, live_session_ids
    return MigrationReport()


def scratch_root_for(
    cwd: Path, *, writable: Callable[[Path], bool] | None = None
) -> tuple[Path, str | None]:
    """The scratch root ``cwd`` writes to, and why it is not the main tree's (None when it is).

    The main tree's ``untracked/scratch`` only when it is proven (Plan 00665 S1); otherwise the
    current checkout's own.
    """
    del writable
    return cwd, "not built"


def migration_notice(stamped_at: float) -> str:
    """The one line naming when existing scratch was stamped and when it is removed (UTC)."""
    del stamped_at
    return ""


def session_dir(root: Path, session_id: str, *, now: float) -> Path:
    """Today's (UTC) session directory, ``root/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``, made once a day.

    Later the same UTC day it is the directory already made; only an exact name match counts, so
    another session's directory is never reused. A new day makes a new one and leaves the old.
    """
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
        return existing[0]
    made = folder / f"{int(now)}-s-{day}-{session_id}"
    # One session's own first calls of a day racing in different seconds can make two; both are
    # stamped and swept on time, and later calls converge on the oldest. No lock is worth that.
    made.mkdir(exist_ok=True)
    return made
