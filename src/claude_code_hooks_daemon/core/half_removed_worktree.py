"""A worktree whose removal was cut off part-way, and how it is read (GitHub #1149, #1144).

``git worktree remove`` deletes the tree file by file, in the order the directory lists them, and
drops the admin entry last. Stopped in between, it leaves a folder in which git can no longer be
asked anything: without its ``.git`` file git walks up and answers for the checkout around it.
So every question here names the admin entry (``--git-dir``) and the folder (``--work-tree``).

Two signs make a folder half removed: its ``.git`` is gone, or the note :func:`begin_removal`
wrote into the admin entry still names its HEAD while files are missing. The second is needed
because git may delete the ``.git`` file last; without the note a missing tracked file is a
person's own change.

The ``.gitignore`` files may be gone too. So a file counts as ignored when the rules in the index
or a rule file still in the folder say so (a virtual environment carries its own), or when the
note names it: it was ignored when the removal began.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.core.worktree_side import (
    COULD_NOT_VERIFY_SIDE,
    JUDGE_FROM_OTHER_SIDE,
    WorktreeSide,
    _admin_names_for,
    _find_local_counterpart,
    classify_worktrees,
    read_common_git_dir,
    read_origin_marker,
    write_origin_marker,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord, run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)

#: File in a worktree's admin entry saying that a removal began, at which HEAD.
REMOVAL_MARK_FILE: Final[str] = "hooks-daemon-removing"
_GIT_ENTRY: Final[str] = ".git"
_IGNORE_FILE: Final[str] = ".gitignore"
#: What git output holds in place of a byte that is not UTF-8.
_UNDECODED: Final[str] = "\ufffd"
#: The porcelain status of a tracked file that is only missing from the folder.
_MISSING: Final[str] = " D"
#: ``git check-ignore`` found nothing ignored: an answer, not a failure.
_NONE_IGNORED: Final[int] = 1


def _listing_timeout() -> float:
    """The limit of one git call that reads a whole folder, scaled by the host load."""
    return scaled_timeout(Timeout.GIT_WORKTREE, Timeout.GIT_WORKTREE_LISTING_MAX)


@dataclass(frozen=True)
class HalfRemoved:
    """What is left of the worktree at ``path``, whose record is the admin entry ``admin``."""

    path: Path
    admin: Path

    @property
    def git_args(self) -> tuple[str, ...]:
        """The options that make git answer for this folder, whatever is missing in it."""
        return ("--git-dir", str(self.admin), "--work-tree", str(self.path))

    def files_left(self, run_fn: RunGit) -> tuple[str | None, tuple[str, ...]]:
        """``(why a file in it keeps it, the ignored files it holds)``.

        A missing tracked file is what the removal did. An edited, staged or untracked one is
        work.
        """
        status = self._ask(run_fn, "status", "--porcelain=v1", "-z", "--untracked-files=no")
        if status is None:
            return "its status could not be read", ()
        for entry in filter(None, status):
            if not entry.startswith(_MISSING):
                return f"uncommitted change: {entry[3:]}", ()
        others = self._ask(run_fn, "ls-files", "--others", "-z")
        if others is None:
            return "its files could not be read", ()
        found = [name for name in others if name]
        noted = _read_mark(self.admin)
        known = noted.ignored if noted is not None else frozenset()
        asked = [name for name in found if name not in known]
        ignored = self._ignored(run_fn, asked) if asked else frozenset()
        if ignored is None:
            return "its ignore rules could not be read", ()
        for name in asked:
            if name not in ignored:
                return f"untracked file: {name}", ()
        return None, tuple(found)

    def _ask(self, run_fn: RunGit, *args: str) -> list[str] | None:
        """The NUL-separated answer of one git listing, or None when git gave none."""
        result = run_fn(self.path, *self.git_args, *args, timeout=_listing_timeout())
        return result.stdout.split("\0") if result.returncode == 0 else None

    def _ignored(self, run_fn: RunGit, names: list[str]) -> frozenset[str] | None:
        """Those of ``names`` git's ignore rules cover; None when git cannot say.

        The rules are the ``.gitignore`` files of the index and the untracked ones among
        ``names``. They are written out to an empty folder and asked there, so the leftover
        itself is only read.
        """
        rules = self._ask(run_fn, "ls-files", "-z", "--", ":(glob)**/.gitignore")
        if rules is None:
            return None
        with tempfile.TemporaryDirectory(dir=self.admin.parent.parent) as folder:
            written = run_fn(
                self.path,
                *self.git_args,
                "checkout-index",
                "-z",
                "--stdin",
                f"--prefix={folder}/",
                timeout=_listing_timeout(),
                stdin_text="\0".join(rules),
            )
            if written.returncode != 0:
                return None
            for name in names:
                own = self.path / name
                # git reads no ignore rules through a link.
                if own.name == _IGNORE_FILE and own.is_file() and not own.is_symlink():
                    copy = Path(folder) / name
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(own, copy)
            asked = run_fn(
                Path(folder),
                "--git-dir",
                str(self.admin),
                "--work-tree",
                folder,
                "check-ignore",
                "--no-index",
                "-z",
                "--stdin",
                timeout=_listing_timeout(),
                stdin_text="\0".join(names) + "\0",
            )
        if asked.returncode not in (0, _NONE_IGNORED):
            return None
        return frozenset(filter(None, asked.stdout.split("\0")))


def find_half_removed(path: Path, admin: Path, run_fn: RunGit) -> HalfRemoved | None:
    """The leftover at ``path``, or None for a folder no removal has been cut off in."""
    half = HalfRemoved(path=path, admin=admin)
    if not os.path.lexists(path / _GIT_ENTRY):
        return half
    noted = _read_mark(admin)
    if noted is None:
        return None
    missing = half._ask(run_fn, "ls-files", "--deleted", "-z")
    if missing is not None and any(missing):
        return half
    gone = any(
        _UNDECODED not in name and not os.path.lexists(path / name) for name in noted.ignored
    )
    return half if gone else None


@dataclass(frozen=True)
class _Mark:
    """What :func:`begin_removal` noted: the HEAD, and the files ignored at that moment."""

    head: str
    ignored: frozenset[str]


def _read_mark(admin: Path) -> _Mark | None:
    """The note of a begun removal, or None without one that still names the HEAD."""
    mark = admin / REMOVAL_MARK_FILE
    if not mark.is_file():
        return None
    head, *ignored = mark.read_text(encoding="utf-8").split("\0")
    if not head or head != _head_text(admin):
        return None
    return _Mark(head=head, ignored=frozenset(filter(None, ignored)))


def _head_text(admin: Path) -> str:
    """The commit the worktree's HEAD names, read the way every other question is asked."""
    result = run_git(admin, "rev-parse", "--verify", "--quiet", "HEAD")
    return result.stdout.strip()


def begin_removal(admin: Path, main_checkout: Path | None, ignored: tuple[str, ...]) -> None:
    """Note in ``admin`` that a removal begins now, and that this side made the worktree.

    ``ignored`` names the git-ignored files the last check found: the removal may delete the
    rules that say so before it deletes the files. The names are kept, not a time: an old
    file moved in after the cut keeps its old times.

    Written while the worktree is whole and answers here, which is what proves it is this side's.
    Both notes only help a later run, so a failure to write them is logged and stops nothing.
    """
    try:
        common = admin.parent.parent
        if main_checkout is not None and read_origin_marker(common, admin.name) is None:
            write_origin_marker(common, admin.name, main_checkout)
        mark = admin / REMOVAL_MARK_FILE
        partial = mark.with_suffix(".tmp")
        partial.write_text("\0".join((_head_text(admin), *ignored)), encoding="utf-8")
        partial.replace(mark)
    except OSError as exc:
        log_and_continue(
            logger, exc, reason="a removal cut off now may not be recognised by the next run"
        )


def clear_removal_mark(admin: Path) -> None:
    """Drop the note of a removal that deleted nothing; the worktree is whole again."""
    try:
        (admin / REMOVAL_MARK_FILE).unlink(missing_ok=True)
    except OSError as exc:
        log_and_continue(logger, exc, reason="the note only matters with tracked files missing")


def other_side_reason(
    path: Path, admin_name: str, main_checkout: Path | None, common_git_dir: Path
) -> str | None:
    """Why the leftover at ``path`` may be the other side's worktree, or None when it is ours.

    A record made on the other side of a shared checkout can name a path that is an unrelated
    folder here. It is ours when its origin marker names this main checkout, or, without a
    marker, when it lies inside this main checkout. A live copy found elsewhere under the main
    checkout always wins: that one is the worktree.
    """
    if main_checkout is None:
        return COULD_NOT_VERIFY_SIDE
    found = _find_local_counterpart(path, main_checkout, common_git_dir)
    if found is not None and found[0] != path:
        return f"the worktree itself is in another folder; {JUDGE_FROM_OTHER_SIDE}"
    origin = read_origin_marker(common_git_dir, admin_name)
    if origin is None:
        return None if path_is_relative_to(path, main_checkout) else COULD_NOT_VERIFY_SIDE
    if PurePath(origin) != PurePath(main_checkout):
        return f"made from {origin}; {JUDGE_FROM_OTHER_SIDE}"
    return None


def cut_off_worktrees(repo: Path) -> tuple[WorktreeRecord, ...]:
    """The linked worktrees of ``repo`` whose removal was cut off (:func:`find_half_removed`).

    Whether one may be finished is the whole reap's to judge.

    Raises:
        RuntimeError: If git cannot list the worktrees.
        OSError: If a record cannot be read.
    """
    common = read_common_git_dir(repo, run_git)
    if common is None:
        raise RuntimeError(f"git found no common dir in {repo}")
    found: list[WorktreeRecord] = []
    for item in classify_worktrees(repo)[1:]:
        if item.side is not WorktreeSide.LIVE or item.record.bare:
            continue
        path = item.record.path
        names = _admin_names_for(path, common)
        if len(names) != 1:
            continue
        if find_half_removed(path, common / "worktrees" / names[0], run_git) is not None:
            found.append(item.record)
    return tuple(found)
