"""The changed and untracked files of a done worktree that a removal would not lose.

A done worktree is kept for any loose file, because a loose file is work. Three kinds are
not (GitHub #1073, #644):

- a plain file whose exact bytes and mode a commit of a live branch holds at the same path;
- the ``untracked/.gitignore`` the daemon writes itself, with exactly its text;
- a change only inside what the daemon generates: the marked block of ``CLAUDE.md``, or the
  handler list that carries the generator's header.

Every doubt counts as work: a link, a staged change, a deletion, a name git quotes, a git
answer that did not come. :func:`clear_loose` takes the files away, each back to what the
index holds or gone, so the removal itself never has to be forced.
"""

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.claude_md_injector import outside_generated_block
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.deployed_version import (
    TRACKED_VERSION_DOC_REL_PATH,
    version_marker_in,
)
from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_IGNORE_CONTENT

logger = logging.getLogger(__name__)

#: Runs git in the worktree: ``(returncode, stdout)``.
AskGit = Callable[..., tuple[int, str]]

UNTRACKED_CODE: Final[str] = "??"
#: Changed in the working tree only: the index still holds what HEAD holds.
_CHANGED_CODE: Final[str] = " M"
_NAME_AT: Final[int] = 3
#: Each file costs some git calls, so past this many the worktree is kept.
MAX_LOOSE: Final[int] = 50
_UNTRACKED_DIR: Final[str] = "untracked/"
DAEMON_IGNORE_FILE: Final[str] = "untracked/.gitignore"
_INSTRUCTION_FILE: Final[str] = "CLAUDE.md"


@dataclass(frozen=True)
class LooseFile:
    """One loose file a removal does not lose."""

    name: str
    tracked: bool


def loose_files(
    root: Path, status_lines: Sequence[str], ask: AskGit, proof: str
) -> tuple[str | None, tuple[LooseFile, ...]]:
    """``(the first status line that is work, the files that are not)`` of a worktree.

    ``status_lines`` are those of ``git status --porcelain=v1``. ``proof`` is the commit the
    worktree's own tip was proven merged into; its history counts as a live branch's.
    """
    found: list[LooseFile] = []
    for line in status_lines:
        code, name = line[:2], line[_NAME_AT:]
        if name.startswith('"') or code not in (UNTRACKED_CODE, _CHANGED_CODE):
            return line, ()
        tracked = code == _CHANGED_CODE
        names = _files_below(name, ask) if name.endswith("/") else [name]
        for each in names:
            if len(found) >= MAX_LOOSE or not _is_held(root, each, tracked, ask, proof):
                return line, ()
            found.append(LooseFile(each, tracked))
        if not names:
            return line, ()
    return None, tuple(found)


def clear_loose(
    root: Path, files: Sequence[LooseFile], ignored: Sequence[str], ask: AskGit
) -> str | None:
    """Take ``files`` out of the way of a plain ``git worktree remove``; why not, or None.

    Without the daemon's ignore file the ignored files beside it would count as untracked, so
    those of ``ignored`` go first and the ignore file last.
    """
    for file in files:
        if file.tracked:
            code, _ = ask("checkout-index", "--force", "--", file.name)
            if code != 0:
                return f"{file.name} could not be put back"
    gone = [file.name for file in files if not file.tracked and file.name != DAEMON_IGNORE_FILE]
    if any(file.name == DAEMON_IGNORE_FILE for file in files):
        gone.extend(name for name in ignored if name.startswith(_UNTRACKED_DIR))
        gone.append(DAEMON_IGNORE_FILE)
    for name in gone:
        try:
            (root / name).unlink(missing_ok=True)
        except OSError as exc:
            log_and_continue(
                logger, exc, reason=f"{name} could not be deleted, so its worktree is kept"
            )
            return f"{name} could not be deleted ({type(exc).__name__})"
    return None


def _files_below(directory: str, ask: AskGit) -> list[str]:
    """The untracked files git folded into the one line ``directory``; empty when unread."""
    code, listed = ask(
        "ls-files", "--others", "--exclude-standard", "-z", "--", f":(top,literal){directory}"
    )
    return [name for name in listed.split("\0") if name] if code == 0 else []


def _is_held(root: Path, name: str, tracked: bool, ask: AskGit, proof: str) -> bool:
    """Whether the loose file ``name`` is one of the three kinds that hold no work."""
    path = root / name
    try:
        mode = os.lstat(path).st_mode
        if not stat.S_ISREG(mode) or path.parent.resolve() != (root.resolve() / name).parent:
            return False
        if not tracked and name == DAEMON_IGNORE_FILE:
            return path.read_bytes() == SCRATCH_IGNORE_CONTENT.encode()
        if tracked and _only_generated(path, name, ask):
            return True
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(logger, exc, reason=f"{name} could not be read, so it counts as work")
        return False
    return _on_a_live_branch(name, "100755" if mode & stat.S_IXUSR else "100644", ask, proof)


def _only_generated(path: Path, name: str, ask: AskGit) -> bool:
    """Whether the tracked file ``name`` differs from HEAD only where the daemon writes it."""
    if name not in (_INSTRUCTION_FILE, TRACKED_VERSION_DOC_REL_PATH):
        return False
    code, committed = ask("show", f"HEAD:{name}")
    if code != 0:
        return False
    text = path.read_bytes().decode("utf-8")
    if name == TRACKED_VERSION_DOC_REL_PATH:
        return version_marker_in(text) is not None and version_marker_in(committed) is not None
    outside = outside_generated_block(text)
    return outside is not None and outside == outside_generated_block(committed)


def _on_a_live_branch(name: str, mode: str, ask: AskGit, proof: str) -> bool:
    """Whether a commit a local branch or ``proof`` reaches holds this very file at ``name``."""
    code, hashed = ask("hash-object", "--no-filters", "--", name)
    oid = hashed.strip()
    if code != 0 or not oid:
        return False
    # The commit that brought this content to the path, or the one that took it away again.
    code, commit = ask(
        "log",
        "-1",
        "--format=%H %P",
        "--full-history",
        f"--find-object={oid}",
        "--branches",
        proof,
        "--",
        f":(top,literal){name}",
    )
    wanted = f"{mode} blob {oid}\t{name}"
    return code == 0 and any(
        ask("ls-tree", sha, "--", name) == (0, f"{wanted}\n") for sha in commit.split()
    )
