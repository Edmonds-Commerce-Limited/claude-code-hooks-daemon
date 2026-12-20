"""Perform a playbook block's declared fixture setup or cleanup (GitHub #1000).

Some acceptance tests need a fixture the guard under test refuses to let an agent
create through the Bash tool: ``secret_file_guard``'s vault tests write a file whose
name matches a protected glob, and the guard denies that ``printf ... > path``. This
module is the one sanctioned route for such a fixture, and it is narrow on purpose:

- **The content comes only from the tracked playbook block.** The caller names a
  test by its exact title and a phase; nothing else it passes reaches the disk.
- **Only the vetted shapes run**, through ``playbook_harness.vet_probe_commands``:
  the closed list the pytest harness already trusts (``mkdir -p``, ``rm -rf``,
  ``printf``/``echo`` ``> path``), anchored end to end, translated into plain
  filesystem operations with no shell anywhere.
- **Only inside the acceptance root**, and **never through a symlink**: every path
  is checked component by component below that root, ``..`` is refused outright,
  and a write opens with ``O_NOFOLLOW`` so a link that appears after the check is
  still not followed.
- **All or nothing**: every command is vetted and every path checked before the
  first one runs.
"""

from __future__ import annotations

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

#: The phases a block declares commands for, and the block key holding each.
PHASE_KEYS: Final[dict[str, str]] = {"setup": "setup_commands", "cleanup": "cleanup_commands"}

_WRITE_FLAGS: Final[int] = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
_FILE_MODE: Final[int] = 0o644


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
    commands = block.get(key) or []
    if not commands:
        raise FixtureRefusedError(f"{block.get('title')!r} declares no {phase} commands")
    vetted = vet_probe_commands(list(commands), project_root)
    if isinstance(vetted, RefusedCommands):
        raise FixtureRefusedError(vetted.reason)
    root = project_root / ProjectPath.ACCEPTANCE_DIR
    for action in vetted:
        _refuse_unsafe_path(action.path, root, project_root)
    return [_perform(action) for action in vetted]


def _refuse_unsafe_path(path: Path, root: Path, project_root: Path) -> None:
    """Refuse ``..``, a path outside ``root``, and any symlink from below ``project_root`` to ``path``.

    The walk starts below the project root, not at the acceptance root, so a
    symlinked ``untracked/`` is refused as well as a symlink inside the root.
    """
    if ".." in path.parts:
        raise FixtureRefusedError(f"the fixture path {path} climbs with '..'")
    try:
        path.relative_to(root)
        below = path.relative_to(project_root)
    except ValueError as exc:
        raise FixtureRefusedError(f"the fixture path {path} is outside {root}") from exc
    current = project_root
    for part in below.parts:
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            return
        except OSError as exc:
            raise FixtureRefusedError(
                f"the fixture path {current} cannot be checked: {exc}"
            ) from exc
        if stat.S_ISLNK(mode):
            raise FixtureRefusedError(f"the fixture path runs through a symlink: {current}")


def _perform(action: FixtureAction) -> str:
    """One vetted filesystem effect, with no shell and no link followed."""
    try:
        if action.kind == "mkdir":
            action.path.mkdir(parents=True, exist_ok=True)
        elif action.kind == "write":
            descriptor = os.open(action.path, _WRITE_FLAGS, _FILE_MODE)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(action.content)
        elif action.kind == "remove":
            _remove(action.path)
        else:
            raise FixtureRefusedError(f"the fixture action {action.kind!r} is not one this runs")
    except OSError as exc:
        raise FixtureRefusedError(
            f"the fixture {action.kind} at {action.path} failed: {exc}"
        ) from exc
    return str(action.path)


def _remove(path: Path) -> None:
    """Remove a file or a directory tree; a missing path is already removed."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(mode):
        raise FixtureRefusedError(f"the fixture path runs through a symlink: {path}")
    if stat.S_ISDIR(mode):
        shutil.rmtree(path)
    else:
        path.unlink()
