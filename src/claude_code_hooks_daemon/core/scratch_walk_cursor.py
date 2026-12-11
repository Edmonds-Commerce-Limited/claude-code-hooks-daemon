"""Where the next scratch walk starts, so a walk cut short resumes (issue #617).

The walk shares one deadline across a root. A root too large to finish in one
run used to restart from its first entry every time, so the same tail was
never reached. A run that is cut short records the first entry it never
started; the next run walks from there and wraps round to the beginning, so
every run reaches entries the last one did not.

The cursor only orders the walk: it never decides what is judged idle or
packed. So a missing, damaged or unwritable cursor file means "start at the
beginning", with a log line, never a refusal.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

#: The file's name under the daemon's untracked directory.
CURSOR_FILE_NAME = "scratch-sweep-cursor.json"


def rotate(names: Sequence[str], start: str | None) -> list[str]:
    """``names`` (sorted) from the first name not before ``start``, wrapping round."""
    if start is None:
        return list(names)
    after = [name for name in names if name >= start]
    before = [name for name in names if name < start]
    return after + before


def _load(path: Path) -> dict[str, object]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{path} unreadable: the scratch walk starts at the beginning",
            level=logging.INFO,
        )
        return {}
    return loaded if isinstance(loaded, dict) else {}


def read_cursor(path: Path, root: str) -> str | None:
    """The entry the next walk of ``root`` starts at; None: the beginning."""
    value = _load(path).get(root)
    return value if isinstance(value, str) else None


def write_cursor(path: Path, root: str, name: str | None) -> None:
    """Record where the next walk of ``root`` starts; None clears it (the walk finished).

    Nothing is written when the recorded cursor is already ``name``, so a dry run
    whose walk finished leaves the tree as it found it.
    """
    state = {key: value for key, value in _load(path).items() if isinstance(value, str)}
    if state.get(root) == name:
        return
    if name is None:
        state.pop(root, None)
    else:
        state[root] = name
    temporary = unique_temp_path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{path} not written: the next scratch walk starts at the beginning",
            level=logging.WARNING,
        )


class WalkCursor:
    """One run's view of the cursor file: each root's start read once, written on request.

    Every classification of one run must start its walk at the same entry: a
    run that moved the cursor between its first look and its apply pass would
    apply only the entries its first look had already walked, again and again.
    So the start is read the first time a root asks and kept for the run, and
    only the pass that acts records where the next run starts (:meth:`record`).
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._starts: dict[str, str | None] = {}

    def start(self, root: str) -> str | None:
        """Where this run's walks of ``root`` start; read from the file once per run."""
        if root not in self._starts:
            self._starts[root] = read_cursor(self.path, root)
        return self._starts[root]

    def record(self, root: str, name: str | None) -> None:
        """Where the NEXT run's walk of ``root`` starts; this run's start is unchanged."""
        self.start(root)
        write_cursor(self.path, root, name)


__all__ = ["CURSOR_FILE_NAME", "WalkCursor", "read_cursor", "rotate", "write_cursor"]
