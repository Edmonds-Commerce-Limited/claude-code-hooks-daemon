"""``hooks-daemon files-in-git``: which files of a folder git already holds (GitHub #1139)."""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import yaml

from claude_code_hooks_daemon.config.models import Config, handler_options
from claude_code_hooks_daemon.constants import HandlerID
from claude_code_hooks_daemon.core.files_in_git import FileState, Held, files_in_git
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    quarantine_globs,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

EXIT_ALL_ON_REMOTE: Final[int] = 0
EXIT_SOME_NOT: Final[int] = 1
EXIT_CANNOT_TELL: Final[int] = 2

_ABBREVIATED: Final[int] = 12
_SAID: Final[dict[Held, str]] = {
    Held.REMOTE: "on a remote branch",
    Held.LOCAL: "only in local git",
    Held.NOWHERE: "not in git",
    Held.UNCHECKED: "not checked",
}


def run_files_in_git(project_root: Path, folders: Sequence[Path], *, as_json: bool) -> int:
    """Print the state of every file below ``folders``; returns the exit code."""
    try:
        states = files_in_git(folders, repo=project_root, protected_fn=_protected_in(project_root))
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
        print(f"files-in-git cannot tell: {exc}", file=sys.stderr)
        return EXIT_CANNOT_TELL
    print(_as_json(states) if as_json else _as_text(states))
    return EXIT_ALL_ON_REMOTE if all(s.held is Held.REMOTE for s in states) else EXIT_SOME_NOT


def _protected_in(project_root: Path) -> Callable[[Path], bool]:
    """Whether the guards of the project at ``project_root`` keep a file from being read.

    Raises:
        OSError, RuntimeError, ValueError, yaml.YAMLError: The project's config, which names
            the protected files, could not be read, so no file may be opened.
    """
    handlers = Config.load(project_root / ".claude" / "hooks-daemon.yaml").handlers.pre_tool_use
    try:
        patterns = sfm.protected_patterns_from_options(
            handler_options(handlers.get(HandlerID.SECRET_FILE_GUARD.config_key))
        )
    except sfm.ProtectedSetUnreadable as exc:
        raise ValueError(f"which files are protected could not be read ({exc})") from exc
    quarantine = handler_options(handlers.get(HandlerID.QUARANTINE_ARTEFACT_READ_GUARD.config_key))
    patterns += quarantine_globs(
        quarantine.get("mode"), quarantine.get("quarantine_artefact_globs")
    )
    root = str(project_root)
    return lambda path: sfm.protecting_pattern_under(str(path), patterns, root) is not None


def _as_json(states: Sequence[FileState]) -> str:
    files = [
        {
            "path": str(state.path),
            "held": state.held.value,
            "commit": state.commit,
            "known_as": state.known_as,
            "note": state.note,
        }
        for state in states
    ]
    return json.dumps({"files": files}, indent=2)


def _as_text(states: Sequence[FileState]) -> str:
    lines = [_line(state) for state in states]
    counts = Counter(state.held for state in states)
    total = f"{len(states)} file{'' if len(states) == 1 else 's'}"
    each = ", ".join(f"{counts[held]} {said}" for held, said in _SAID.items() if counts[held])
    return "\n".join([*lines, f"{total}: {each}" if each else total])


def _line(state: FileState) -> str:
    detail = state.note
    if state.commit:
        detail = f"{state.commit[:_ABBREVIATED]} {_on_one_line(state.known_as)}"
    said = _SAID[state.held]
    return f"{said}: {_on_one_line(str(state.path))}" + (f" ({detail})" if detail else "")


def _on_one_line(name: str) -> str:
    """``name``, or its quoted form when it holds a character a terminal would act on."""
    return name if name.isprintable() else ascii(name)
