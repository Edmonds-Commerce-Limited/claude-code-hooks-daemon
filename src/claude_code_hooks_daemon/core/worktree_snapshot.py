"""The uncommitted state of a worktree, as one commit id (GitHub #1199).

A no-value vote is bound to a commit. The changes of a finished worktree have none, so
:func:`snapshot` makes one from them without touching the worktree, its index or a ref.
The id depends on nothing but that state, so a second call tells whether anything in it
changed since the voters read it. :func:`put_back` takes exactly those changes away again.
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import stat
import tempfile
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.held_elsewhere import DAEMON_IGNORE_FILE, UNTRACKED_CODE
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_IGNORE_CONTENT

_CODE_WIDTH: Final = 2
_PATH_START: Final = 3
_DELETED: Final = "D"
_CHUNK: Final = 1 << 20
_ABSENT: Final = "absent"
_FOLDER: Final = "folder"
_IGNORE_FILE: Final = ".gitignore"
#: The code of a file that only an uncommitted ignore rule hides.
_HIDDEN: Final = "!!"
#: ``git check-ignore`` found nothing ignored: an answer, not a failure.
_NONE_IGNORED: Final = 1
#: What git output holds in place of a byte that is not UTF-8.
_UNDECODED: Final = "\ufffd"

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
    #: What each of ``paths`` held: its kind and the digest of its bytes.
    contents: tuple[str, ...]


def snapshot(worktree: Path, *, is_protected: Callable[[str], bool]) -> Snapshot:
    """The uncommitted state of ``worktree`` as a commit on its HEAD, held by no ref.

    When the index holds something that neither HEAD nor the files hold, a commit of the
    index stands between the two, so a voter sees that as well. Raises
    :class:`SnapshotError` for a clean worktree, for a repository inside it, for a change
    ``is_protected`` names (its content is then stored nowhere), and for any failed read.

    An ignored file is no change, except one that only an uncommitted ignore rule hides:
    nobody agreed to that rule, so its files are part of the state.
    """
    top = _git(worktree, "rev-parse", "--show-toplevel").strip()
    if not top or not Path(top).samefile(worktree):
        raise SnapshotError(f"{worktree} is not the top of a worktree")
    head = _git(worktree, "rev-parse", "--verify", "HEAD^{commit}").strip()
    codes = _changes(worktree)
    if not codes:
        raise SnapshotError("it holds no uncommitted change")
    codes.update({path: {_HIDDEN} for path in _hidden(worktree, codes)})
    if any(_UNDECODED in path for path in codes):
        raise SnapshotError("the name of a changed file is not UTF-8")
    paths = tuple(sorted(codes))
    protected = [path for path in paths if is_protected(path)]
    if protected:
        raise SnapshotError(
            f"{len(protected)} changed path(s) are protected files, which no vote reads"
        )
    held = {path: _content(worktree, path, codes[path]) for path in paths}
    digest = hashlib.sha256()
    for path, content in held.items():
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
        gone = [path for path in paths if held[path] == _ABSENT]
        # Not by git add, which refuses a path that lies behind a link by now.
        _git(
            worktree,
            "update-index",
            "--force-remove",
            "-z",
            "--stdin",
            env=env,
            stdin_text="\0".join(gone),
        )
        added = [path for path in paths if held[path] != _ABSENT]
        if added:
            _git(
                worktree,
                "--literal-pathspecs",
                "add",
                "--force",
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
    return Snapshot(
        commit=_commit(worktree, tree, parent, message),
        head=head,
        paths=paths,
        contents=tuple(held.values()),
    )


def put_back(worktree: Path, seen: Snapshot) -> None:
    """Bring every path of ``seen`` back to what HEAD holds, each only while it holds the same.

    A path that holds something else by now is left as it is and raises
    :class:`SnapshotError`, before anything is touched when it differs from the start.
    """
    held = dict(zip(seen.paths, seen.contents, strict=True))
    for path, content in held.items():
        _refuse_changed(worktree, path, content)
    _git(
        worktree,
        "--literal-pathspecs",
        "reset",
        "--quiet",
        "--pathspec-from-file=-",
        "--pathspec-file-nul",
        "HEAD",
        stdin_text="\0".join(held),
    )
    for path, content in held.items():
        _refuse_changed(worktree, path, content)
        if content != _ABSENT:
            _delete(worktree, path)
    missing = _git(worktree, "diff-files", "--name-only", "--diff-filter=D", "-z").split("\0")
    # Without --force: a file made in this moment is not written over.
    _git(
        worktree,
        "checkout-index",
        "--index",
        "-z",
        "--stdin",
        stdin_text="\0".join(path for path in missing if path in held),
    )


def _refuse_changed(worktree: Path, path: str, content: str) -> None:
    now = _found(worktree, path)
    if (_ABSENT if now == _FOLDER else now) != content:
        raise SnapshotError(f"{path} changed since it was judged")


def _delete(worktree: Path, path: str) -> None:
    """Delete the file or link ``path`` and the folders it leaves empty."""
    at = worktree / path
    try:
        at.unlink()
    except OSError as exc:
        raise SnapshotError(f"{path} could not be deleted ({type(exc).__name__})") from exc
    with contextlib.suppress(OSError):  # a folder that still holds something stays
        for parent in PurePosixPath(path).parents[:-1]:
            (worktree / parent).rmdir()


def _hidden(worktree: Path, changed: Collection[str]) -> list[str]:
    """The ignored files that the committed ignore rules, and rules that are no change, let show."""
    if not any(PurePosixPath(path).name == _IGNORE_FILE for path in changed):
        return []
    names = _names(_git(worktree, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"))
    if not names:
        return []
    trusted = {name for name in names if PurePosixPath(name).name == _IGNORE_FILE}
    if _is_daemon_ignore(worktree):
        trusted.add(DAEMON_IGNORE_FILE)
    while True:
        shown = _shown(worktree, names, trusted)
        untrusted = trusted.intersection(shown)
        if not untrusted:
            return shown
        trusted -= untrusted


def _shown(worktree: Path, names: list[str], rule_files: Collection[str]) -> list[str]:
    """Those of ``names`` that HEAD's ignore files and ``rule_files`` do not ignore.

    The rules are written out to an empty folder and asked there: the worktree is only read.
    """
    git_dir = _git(worktree, "rev-parse", "--absolute-git-dir").strip()
    with tempfile.TemporaryDirectory(prefix="hooks-daemon-rules-") as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        rules = Path(folder) / "rules"
        rules.mkdir()
        _git(worktree, "read-tree", "HEAD", env=env)
        committed = _git(worktree, "ls-files", "-z", "--", f":(glob)**/{_IGNORE_FILE}", env=env)
        _git(
            worktree,
            "checkout-index",
            "-z",
            "--stdin",
            f"--prefix={rules}/",
            env=env,
            stdin_text=committed,
        )
        for name in rule_files:
            own = worktree / name
            # git reads no ignore rules through a link.
            if own.is_file() and not own.is_symlink():
                copy = rules / name
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(own, copy)
        ignored = _names(
            _git(
                rules,
                "--git-dir",
                git_dir,
                "--work-tree",
                str(rules),
                "check-ignore",
                "--no-index",
                "-z",
                "--stdin",
                env=env,
                stdin_text="\0".join(names) + "\0",
                also_fine=_NONE_IGNORED,
            )
        )
    known = frozenset(ignored)
    return [name for name in names if name not in known]


def _is_daemon_ignore(worktree: Path) -> bool:
    """Whether the ignore file the daemon writes itself is there with exactly its text."""
    at = worktree / DAEMON_IGNORE_FILE
    if at.is_symlink() or not at.is_file():
        return False
    try:
        return at.read_bytes() == SCRATCH_IGNORE_CONTENT.encode()
    except OSError as exc:
        raise SnapshotError(
            f"{DAEMON_IGNORE_FILE} could not be read ({type(exc).__name__})"
        ) from exc


def _names(listing: str) -> list[str]:
    return [name for name in listing.split("\0") if name]


def _git(
    worktree: Path,
    *args: str,
    env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
    also_fine: int = 0,
) -> str:
    done = run_git(
        worktree,
        *args,
        timeout=scaled_timeout(Timeout.GIT_BRANCH_SAFETY, Timeout.GIT_BRANCH_SAFETY_MAX),
        env=env,
        stdin_text=stdin_text,
    )
    if done.returncode not in (0, also_fine):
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
    """Every changed or untracked path with its status codes; ignored files are not among them.

    Nor is the ignore file the daemon writes itself: it is nobody's work.
    """
    listing = _git(
        worktree, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"
    )
    codes: dict[str, set[str]] = {}
    for entry in filter(None, listing.split("\0")):
        codes.setdefault(entry[_PATH_START:], set()).add(entry[:_CODE_WIDTH])
    if codes.get(DAEMON_IGNORE_FILE) == {UNTRACKED_CODE} and _is_daemon_ignore(worktree):
        del codes[DAEMON_IGNORE_FILE]
    return codes


def _content(worktree: Path, path: str, codes: set[str]) -> str:
    """What the changed ``path`` holds; its absence only where git calls it deleted."""
    found = _found(worktree, path)
    if found == _ABSENT:
        if any(_DELETED in code for code in codes):
            return _ABSENT
        raise SnapshotError(f"{path} went away while it was read")
    if found == _FOLDER:
        if all(_DELETED in code for code in codes):
            return _ABSENT
        raise SnapshotError(f"{path} is a repository of its own")
    return found


def _found(worktree: Path, path: str) -> str:
    """The kind and the exact bytes of ``path``: git may drop a difference it calls none.

    Nothing is read through a link: what lies behind one is not in the worktree.
    """
    at = worktree / path
    try:
        if any((worktree / parent).is_symlink() for parent in PurePosixPath(path).parents[:-1]):
            return _ABSENT
        found = at.lstat()
        if stat.S_ISLNK(found.st_mode):
            return f"link {at.readlink()}"
        if stat.S_ISREG(found.st_mode):
            read = hashlib.sha256()
            with at.open("rb") as file:
                while chunk := file.read(_CHUNK):
                    read.update(chunk)
            return f"file {bool(found.st_mode & stat.S_IXUSR)} {read.hexdigest()}"
    except (FileNotFoundError, NotADirectoryError):
        return _ABSENT
    except OSError as exc:
        raise SnapshotError(f"{path} could not be read ({type(exc).__name__})") from exc
    if stat.S_ISDIR(found.st_mode):
        return _FOLDER
    raise SnapshotError(f"{path} is neither a file nor a link")
