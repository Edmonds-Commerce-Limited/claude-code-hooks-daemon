"""Which files of a folder git already holds, judged by their content (GitHub #1139).

A file counts as held when a commit some branch or tag reaches brought its very bytes in, under
any name; an object no ref reaches does not count. A protected or quarantined file is listed by
its path and never opened. Nothing here prints a file's content.

Remote branches are read as this repository last fetched them.
"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git, run_git_records

logger = logging.getLogger(__name__)

_GIT_DIR: Final[str] = ".git"
#: Every blob a commit brought in, a merge compared with its first parent: whatever a merge
#: result holds beyond that parent shows there. With ``-z`` each field is a record of its own.
_HISTORY: Final[tuple[str, ...]] = (
    *("log", "--raw", "-z", "--no-abbrev", "--no-renames", "--root"),
    *("--diff-merges=first-parent", "--format=%H"),
)
_REMOTE: Final[tuple[str, ...]] = ("--remotes",)
_LOCAL: Final[tuple[str, ...]] = ("--branches", "--tags", "--not", "--remotes")
_NEW_BLOB_FIELD: Final[int] = 3


class Held(Enum):
    """Where git holds a file's content."""

    REMOTE = "remote"
    LOCAL = "local"
    NOWHERE = "nowhere"
    UNCHECKED = "unchecked"


@dataclass(frozen=True)
class FileState:
    """One file of the folder, and the commit and path git holds it by."""

    path: Path
    held: Held
    commit: str = ""
    known_as: str = ""
    #: Why an unchecked file was not looked at.
    note: str = ""


def files_in_git(
    folders: Sequence[Path],
    *,
    repo: Path,
    protected_fn: Callable[[Path], bool],
    read_fn: Callable[[Path], bytes] = Path.read_bytes,
) -> list[FileState]:
    """The state of every file below ``folders``, in the order of their paths.

    Raises:
        OSError: A folder is none, or the history of ``repo`` could not be read in full.
    """
    states: list[FileState] = []
    wanted: dict[str, list[Path]] = {}
    algorithm = run_git(repo, "rev-parse", "--show-object-format").stdout.strip()
    for path, note in _entries(folders):
        if note is None and protected_fn(path):
            note = "protected or quarantined, so it was not opened"
        if note is None:
            try:
                wanted.setdefault(_blob_id(read_fn(path), algorithm), []).append(path)
                continue
            except OSError as exc:
                log_and_continue(logger, exc, reason="the file is listed as not checked")
                note = f"it could not be read ({type(exc).__name__})"
        states.append(FileState(path, Held.UNCHECKED, note=note))
    for held, refs in ((Held.REMOTE, _REMOTE), (Held.LOCAL, _LOCAL)):
        if wanted:
            for blob, (commit, name) in _brought_in(repo, refs, frozenset(wanted)).items():
                states += [FileState(path, held, commit, name) for path in wanted.pop(blob)]
    states += [FileState(path, Held.NOWHERE) for paths in wanted.values() for path in paths]
    return sorted(states, key=lambda state: state.path)


def _entries(folders: Iterable[Path]) -> Iterator[tuple[Path, str | None]]:
    """Every entry below ``folders`` that is no plain directory, with why it is not opened."""

    def refuse(exc: OSError) -> None:
        raise exc

    seen: set[Path] = set()
    for folder in folders:
        root = folder.resolve()
        if not root.is_dir():
            raise NotADirectoryError(f"{folder} is not a folder")
        for directory, below, names in os.walk(root, onerror=refuse):
            here = Path(directory)
            links = [name for name in below if (here / name).is_symlink()]
            inner = [name for name in (*below, *names) if name == _GIT_DIR]
            below[:] = sorted(set(below) - {*links, _GIT_DIR})
            for name in {*names, *links, *inner}:
                path = here / name
                if path not in seen:
                    seen.add(path)
                    yield path, _not_opened(path)


def _not_opened(path: Path) -> str | None:
    if path.name == _GIT_DIR:
        return "a git repository of its own: its commits were not looked into"
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "a link: what it points to was not looked at"
    return None if stat.S_ISREG(mode) else "not a plain file"


def _blob_id(content: bytes, algorithm: str) -> str:
    """The name git gives a blob of ``content``."""
    digest = hashlib.new(algorithm or "sha1", usedforsecurity=False)
    digest.update(b"blob %d\0" % len(content))
    digest.update(content)
    return digest.hexdigest()


def _brought_in(
    repo: Path, refs: tuple[str, ...], wanted: frozenset[str]
) -> dict[str, tuple[str, str]]:
    """For each blob of ``wanted`` the newest commit of ``refs`` that brought it in, and its path."""
    found: dict[str, tuple[str, str]] = {}
    commit = ""
    blob: str | None = None

    def on_record(record: bytes) -> None:
        nonlocal commit, blob
        if blob is not None:
            if blob in wanted:
                found.setdefault(blob, (commit, os.fsdecode(record)))
            blob = None
            return
        text = os.fsdecode(record).lstrip("\n")
        if text.startswith(":"):
            blob = text.split(" ")[_NEW_BLOB_FIELD]
        elif text:
            commit = text

    code = run_git_records(
        repo, *_HISTORY, *refs, on_record=on_record, timeout=Timeout.GIT_BRANCH_SAFETY
    )
    if code != 0:
        raise OSError(f"the history of {repo} could not be read in full (git exit {code})")
    return found
