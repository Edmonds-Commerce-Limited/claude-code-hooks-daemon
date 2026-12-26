"""The uncommitted state of a worktree, as one commit id (GitHub #1199).

A no-value vote is bound to a commit. The changes of a finished worktree have none, so
:func:`snapshot` makes one from them without touching the worktree, its index or a ref.
The id depends on nothing but that state, so a second call tells whether anything in it
changed since the voters read it.
"""

from __future__ import annotations

import hashlib
import shutil
import stat
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout

_CODE_WIDTH: Final = 2
_PATH_START: Final = 3
#: Gone from the index and from the worktree: there is nothing to add for it.
_STAGED_DELETION: Final = "D "
_DELETED: Final = "D"
_CHUNK: Final = 1 << 20
_ABSENT: Final = "absent"

#: Who and when are fixed, so that the id tells of the state alone.
_FIXED: Final[Mapping[str, str]] = {
    f"GIT_{role}_{field}": value
    for role in ("AUTHOR", "COMMITTER")
    for field, value in (
        ("NAME", "hooks-daemon"),
        ("EMAIL", "hooks-daemon@localhost"),
        ("DATE", "1000000000 +0000"),
    )
}


class SnapshotError(RuntimeError):
    """The state cannot be put to a vote; the text says why."""


@dataclass(frozen=True)
class Snapshot:
    """The state of a worktree: its HEAD, the paths changed on it and the commit of both."""

    commit: str
    head: str
    paths: tuple[str, ...]


def snapshot(worktree: Path, *, is_protected: Callable[[str], bool]) -> Snapshot:
    """The uncommitted state of ``worktree`` as a commit on its HEAD, held by no ref.

    When the index holds something that neither HEAD nor the files hold, a commit of the
    index stands between the two, so a voter sees that as well. Raises
    :class:`SnapshotError` for a clean worktree, for a repository inside it, for a change
    ``is_protected`` names (its content is then stored nowhere), and for any failed read.
    """
    top = _git(worktree, "rev-parse", "--show-toplevel").strip()
    if not top or not Path(top).samefile(worktree):
        raise SnapshotError(f"{worktree} is not the top of a worktree")
    head = _git(worktree, "rev-parse", "--verify", "HEAD^{commit}").strip()
    codes = _changes(worktree)
    if not codes:
        raise SnapshotError("it holds no uncommitted change")
    paths = tuple(sorted(codes))
    protected = [path for path in paths if is_protected(path)]
    if protected:
        raise SnapshotError(
            f"{len(protected)} changed path(s) are protected files, which no vote reads"
        )
    digest = hashlib.sha256()
    for path in paths:
        content = _content(worktree, path, codes[path])
        digest.update(f"{path}\0{content}\0".encode())
    with tempfile.TemporaryDirectory(prefix="hooks-daemon-snapshot-") as folder:
        index = Path(folder) / "index"
        own = Path(
            _git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index").strip()
        )
        if own.exists():
            shutil.copyfile(own, index)
        env = {"GIT_INDEX_FILE": str(index)}
        staged = _git(worktree, "write-tree", env=env).strip()
        added = [path for path in paths if codes[path] != {_STAGED_DELETION}]
        if added:
            _git(
                worktree,
                "--literal-pathspecs",
                "add",
                "--all",
                "--pathspec-from-file=-",
                "--pathspec-file-nul",
                env=env,
                stdin_text="\0".join(added),
            )
        tree = _git(worktree, "write-tree", env=env).strip()
    parent = head
    if staged not in (tree, _git(worktree, "rev-parse", f"{head}^{{tree}}").strip()):
        parent = _commit(worktree, staged, parent, "Staged changes of a worktree")
    message = f"Uncommitted changes of a worktree\n\nIndex: {staged}\nFiles: {digest.hexdigest()}"
    return Snapshot(commit=_commit(worktree, tree, parent, message), head=head, paths=paths)


def _git(
    worktree: Path,
    *args: str,
    env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
) -> str:
    done = run_git(
        worktree,
        *args,
        timeout=scaled_timeout(Timeout.GIT_BRANCH_SAFETY, Timeout.GIT_BRANCH_SAFETY_MAX),
        env=env,
        stdin_text=stdin_text,
    )
    if done.returncode != 0:
        said = done.stderr.strip() or "no detail"
        raise SnapshotError(f"git {args[0]} failed: {said}")
    return done.stdout


def _commit(worktree: Path, tree: str, parent: str, message: str) -> str:
    return _git(
        worktree,
        "-c",
        "i18n.commitEncoding=UTF-8",
        "commit-tree",
        tree,
        "-p",
        parent,
        env=_FIXED,
        stdin_text=message,
    ).strip()


def _changes(worktree: Path) -> dict[str, set[str]]:
    """Every changed or untracked path with its status codes; ignored files are not among them."""
    listing = _git(
        worktree, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"
    )
    codes: dict[str, set[str]] = {}
    for entry in filter(None, listing.split("\0")):
        codes.setdefault(entry[_PATH_START:], set()).add(entry[:_CODE_WIDTH])
    return codes


def _content(worktree: Path, path: str, codes: set[str]) -> str:
    """The kind and the exact bytes of ``path``: git may drop a difference it calls none."""
    at = worktree / path
    try:
        found = at.lstat()
        if stat.S_ISLNK(found.st_mode):
            return f"link {at.readlink()}"
        if stat.S_ISREG(found.st_mode):
            read = hashlib.sha256()
            with at.open("rb") as file:
                while chunk := file.read(_CHUNK):
                    read.update(chunk)
            return f"file {bool(found.st_mode & stat.S_IXUSR)} {read.hexdigest()}"
    except (FileNotFoundError, NotADirectoryError) as exc:
        if any(_DELETED in code for code in codes):
            return _ABSENT
        raise SnapshotError(f"{path} went away while it was read") from exc
    except OSError as exc:
        raise SnapshotError(f"{path} could not be read ({type(exc).__name__})") from exc
    if stat.S_ISDIR(found.st_mode):
        if all(_DELETED in code for code in codes):
            return _ABSENT
        raise SnapshotError(f"{path} is a repository of its own")
    raise SnapshotError(f"{path} is neither a file nor a link")
