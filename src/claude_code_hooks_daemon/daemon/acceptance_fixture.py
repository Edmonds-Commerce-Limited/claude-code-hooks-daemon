"""Perform a playbook block's declared fixture setup or cleanup (GitHub #1000).

Some acceptance tests need a fixture the guard under test refuses to let an agent
create through the Bash tool: ``secret_file_guard``'s vault tests write a file whose
name matches a protected glob, and the guard denies that ``printf ... > path``. This
module is the one sanctioned route for such a fixture, and it is narrow on purpose:

- **The content comes only from a built-in handler's block.** The caller names a
  test by its exact title or number and a phase; nothing else it passes reaches
  the disk. A block from a project handler or a plugin is refused: those are
  agent-writable, so an agent could otherwise declare its own test and content.
- **Only the vetted shapes run**, through ``playbook_harness.vet_probe_commands``:
  the closed list the pytest harness already trusts (``mkdir -p``, ``rm -rf``,
  ``printf``/``echo`` ``> path``), anchored end to end, translated into plain
  filesystem operations with no shell anywhere.
- **Only inside the acceptance root**, and **never through a symlink**: every path
  is checked component by component below that root, ``..`` is refused outright,
  and every directory is opened by descriptor with ``O_NOFOLLOW``, so a link that
  appears after the check is still not followed.
- **A write never lands in an existing inode.** ``O_NOFOLLOW`` stops a symlink
  only: a hard link to a file elsewhere is an ordinary entry, and a FIFO blocks
  the open. An existing regular file is unlinked and the file is created afresh
  with ``O_EXCL``; anything else at the name is refused.
- **All or nothing**: every command is vetted and every path checked before the
  first one runs.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import stat
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.daemon.playbook_harness import (
    FixtureAction,
    RefusedCommands,
    vet_probe_commands,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

logger = logging.getLogger(__name__)

#: The phases a block declares commands for, and the block key holding each.
PHASE_KEYS: Final[dict[str, str]] = {"setup": "setup_commands", "cleanup": "cleanup_commands"}

#: The playbook ``source`` of a built-in handler's block, the only one performed.
TRUSTED_SOURCE: Final[str] = "library"

_WRITE_FLAGS: Final[int] = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
_FILE_MODE: Final[int] = 0o644
_DIR_FLAGS: Final[int] = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_DIR_MODE: Final[int] = 0o755


class FixtureRefusedError(Exception):
    """The fixture was not performed; the message says why and nothing was changed."""


def find_block(blocks: Sequence[dict[str, Any]], test: str) -> dict[str, Any]:
    """The one playbook block that ``test`` names: its playbook number, or its exact title.

    The number is the one the generated playbook shows (``#### Test N``); it moves
    when a handler is added, so the title is the stable choice in a script.

    Raises:
        FixtureRefusedError: No block, or more than one, matches.
    """
    if test.isdigit():
        found = [block for block in blocks if block.get("test_number") == int(test)]
        named = f"numbered {test}"
    else:
        found = [block for block in blocks if block.get("title") == test]
        named = f"titled {test!r}"
    if not found:
        raise FixtureRefusedError(f"no acceptance test is {named}")
    if len(found) > 1:
        raise FixtureRefusedError(f"{len(found)} acceptance tests are {named}")
    return found[0]


def run_fixture(block: dict[str, Any], phase: str, project_root: Path) -> list[str]:
    """Perform ``block``'s ``phase`` commands under ``project_root``; return the paths acted on.

    Raises:
        FixtureRefusedError: The phase is unknown, declares nothing, or any command
            or path fails a check. Nothing has been changed when this is raised.
    """
    key = PHASE_KEYS.get(phase)
    if key is None:
        raise FixtureRefusedError(
            f"the phase must be one of {', '.join(PHASE_KEYS)}, not {phase!r}"
        )
    if block.get("source") != TRUSTED_SOURCE:
        raise FixtureRefusedError(
            f"{block.get('title')!r} is not a built-in handler's test "
            f"(source {block.get('source')!r}); only a built-in block's fixture is performed"
        )
    commands = block.get(key) or []
    if not commands:
        raise FixtureRefusedError(f"{block.get('title')!r} declares no {phase} commands")
    vetted = vet_probe_commands(list(commands), project_root)
    if isinstance(vetted, RefusedCommands):
        raise FixtureRefusedError(vetted.reason)
    root = project_root / ProjectPath.ACCEPTANCE_DIR
    for action in vetted:
        _refuse_unsafe_path(action.path, root, project_root)
    return [_perform(action, project_root) for action in vetted]


def _refuse_unsafe_path(path: Path, root: Path, project_root: Path) -> None:
    """Refuse ``..``, a path outside ``root``, and any symlink from below ``project_root`` to ``path``.

    The walk starts below the project root, not at the acceptance root, so a
    symlinked ``untracked/`` is refused as well as a symlink inside the root.
    """
    if ".." in path.parts:
        raise FixtureRefusedError(f"the fixture path {path} climbs with '..'")
    try:
        path_relative_to(path, root)
        below = path_relative_to(path, project_root)
    except ValueError as exc:
        raise FixtureRefusedError(f"the fixture path {path} is outside {root}") from exc
    current = project_root
    for part in below.parts:
        current = current / part
        if not os.path.lexists(current):
            # Nothing below a missing component can be a link. One that appears
            # after this look is caught by _perform's O_NOFOLLOW opens.
            return
        try:
            mode = os.lstat(current).st_mode
        except OSError as exc:
            raise FixtureRefusedError(
                f"the fixture path {current} cannot be checked: {exc}"
            ) from exc
        if stat.S_ISLNK(mode):
            raise FixtureRefusedError(f"the fixture path runs through a symlink: {current}")


def _perform(action: FixtureAction, project_root: Path) -> str:
    """One vetted filesystem effect, with no shell and no link followed.

    Every directory from the project root down is opened by descriptor with
    ``O_NOFOLLOW``, and the effect is made relative to the last one, so a link
    swapped in after ``_refuse_unsafe_path`` looked is refused, not followed.
    """
    *parents, name = path_relative_to(action.path, project_root).parts
    try:
        if action.kind == "mkdir":
            os.close(_open_dirs(project_root, (*parents, name), create=True))
        elif action.kind == "write":
            _write(_open_dirs(project_root, parents, create=False), name, action.content)
        elif action.kind == "remove":
            _remove(project_root, parents, name)
        else:
            raise FixtureRefusedError(f"the fixture action {action.kind!r} is not one this runs")
    except OSError as exc:
        raise FixtureRefusedError(
            f"the fixture {action.kind} at {action.path} failed: {exc}"
        ) from exc
    return str(action.path)


def _open_dirs(project_root: Path, parts: Sequence[str], *, create: bool) -> int:
    """A descriptor for ``project_root/parts``, opened one component at a time, never through a link.

    With ``create``, a missing component is made first, as ``mkdir -p`` does. An
    existing one is what ``mkdir -p`` accepts, so FileExistsError alone is
    suppressed: if the existing entry is a link, the ``O_NOFOLLOW`` open after it
    fails with ELOOP.

    Raises:
        OSError: A component is a symlink, not a directory, or missing when
            ``create`` is false.
    """
    descriptor = os.open(project_root, _DIR_FLAGS)
    try:
        for part in parts:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, _DIR_MODE, dir_fd=descriptor)
            child = os.open(part, _DIR_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _write(directory: int, name: str, content: str) -> None:
    """Write ``content`` to a new ``name`` inside ``directory``, never into an existing inode.

    An existing regular file is unlinked first, which drops only this entry: a hard
    link's other names keep their content. The create is then exclusive, so an
    entry that appears in between (a link, a FIFO) fails the open instead of
    being written through or blocking it.
    """
    try:
        try:
            mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        except FileNotFoundError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"fixture target {name} does not exist yet, so it is created fresh",
                level=logging.DEBUG,
            )
            mode = None
        if mode is not None:
            if stat.S_ISLNK(mode):
                raise FixtureRefusedError(f"the fixture path runs through a symlink: {name}")
            if not stat.S_ISREG(mode):
                raise FixtureRefusedError(f"the fixture target {name} is not a regular file")
            os.unlink(name, dir_fd=directory)
        descriptor = os.open(name, _WRITE_FLAGS, _FILE_MODE, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def _remove(project_root: Path, parents: Sequence[str], name: str) -> None:
    """Remove a file or a directory tree; a missing path is already removed."""
    # A missing path is already removed. One that vanishes after this look fails
    # the descriptor opens below, and _perform reports that as a refusal.
    if not os.path.lexists(project_root.joinpath(*parents, name)):
        return
    directory = _open_dirs(project_root, parents, create=False)
    try:
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        if stat.S_ISLNK(mode):
            raise FixtureRefusedError(f"the fixture path runs through a symlink: {name}")
        if stat.S_ISDIR(mode):
            shutil.rmtree(name, dir_fd=directory)
        else:
            os.unlink(name, dir_fd=directory)
    finally:
        os.close(directory)
