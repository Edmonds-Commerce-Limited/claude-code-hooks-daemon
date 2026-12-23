"""Apply ``scratch retire --worktree <path> <entry>...`` to many worktrees in one run (#1091).

A manifest has one line per worktree: ``<worktree path>TAB<entry>TAB<entry>...``. ``#`` comment
lines and blank lines are ignored and nothing is shell-expanded. Fields are split on TAB only, so a
line without one (a path and an entry joined by a space) is one refused row, never split silently.

Each worktree is judged on its own by :func:`dispose_worktree_scratch`; this module adds only the
parsing, the one-judgement-per-worktree rule, the run's time budget and the table of rows.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_apply import SCRATCH_SWEEP_DEFAULT_SECONDS
from claude_code_hooks_daemon.core.scratch_worktree_dispose import dispose_worktree_scratch

#: Shown for each entry of a worktree the budget ran out before.
BUDGET_TEXT = "not judged: budget"
#: Said for a line with no TAB between its fields.
_TAB_TEXT = (
    "expected <worktree path><TAB><entry>[<TAB><entry>...]: fields are separated by a tab, "
    "never by a space"
)


class ManifestError(ValueError):
    """The manifest could not be read; nothing was judged."""


@dataclass(frozen=True)
class ManifestRow:
    """One (worktree, entry) result. ``entry`` is "-" when the whole line is refused."""

    line: int
    worktree: str
    entry: str
    removed: bool
    text: str


@dataclass(frozen=True)
class ManifestReport:
    """The rows in file order and the manifest lines the budget left unjudged."""

    rows: tuple[ManifestRow, ...]
    #: ``(line number, raw line)`` for each worktree line not judged because the budget ran out.
    unjudged: tuple[tuple[int, str], ...] = ()
    dry_run: bool = False

    @property
    def removed(self) -> int:
        """Rows removed (or, in a dry run, that would be)."""
        return sum(1 for row in self.rows if row.removed)

    @property
    def kept(self) -> int:
        """Rows kept, refused or not judged."""
        return sum(1 for row in self.rows if not row.removed)

    @property
    def ok(self) -> bool:
        """True when every named entry was removed (would be, in a dry run) and none is unjudged."""
        return self.kept == 0 and not self.unjudged


def read_manifest(path: Path) -> list[str]:
    """The manifest's lines; :class:`ManifestError` when it cannot be read as UTF-8 text."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError(f"manifest {path} cannot be read: {type(exc).__name__}: {exc}") from exc
    return [line.rstrip("\r") for line in text.split("\n")]


def _is_skipped(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _fields(line: str) -> tuple[str, tuple[str, ...]] | None:
    """``(worktree path, entries)`` for a well-formed line; None when the TAB form is not met."""
    parts = line.split("\t")
    if len(parts) < 2 or any(not part.strip() for part in parts):
        return None
    return parts[0], tuple(parts[1:])


def run_manifest(
    repo: Path,
    lines: list[str],
    *,
    dry_run: bool = False,
    allow_young: bool = False,
    own_session: str | None = None,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    budget_seconds: float = SCRATCH_SWEEP_DEFAULT_SECONDS,
    budget_clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
) -> ManifestReport:
    """Judge each worktree line in file order, independently, within the run's time budget."""
    started = budget_clock()
    rows: list[ManifestRow] = []
    unjudged: list[tuple[int, str]] = []
    first_seen: dict[str, int] = {}
    out_of_budget = False
    for number, raw in enumerate(lines, start=1):
        if _is_skipped(raw):
            continue
        parsed = _fields(raw)
        if parsed is None:
            why = f"refused: line {number}: {_TAB_TEXT}"
            rows.append(ManifestRow(number, raw.strip(), "-", False, why))
            continue
        worktree, entries = parsed
        if not Path(worktree).is_absolute():
            # A relative path resolves against the process's cwd, so the same manifest would
            # judge different trees from different directories: refused on a delete route.
            why = f"refused: line {number}: worktree path must be absolute"
            rows.extend(ManifestRow(number, worktree, name, False, why) for name in entries)
            continue
        key = os.path.realpath(worktree)
        if key in first_seen:
            why = f"refused: line {number}: worktree already judged at line {first_seen[key]}"
            rows.extend(ManifestRow(number, worktree, name, False, why) for name in entries)
            continue
        if not out_of_budget and budget_clock() - started >= budget_seconds:
            out_of_budget = True
        if out_of_budget:
            unjudged.append((number, raw))
            rows.extend(ManifestRow(number, worktree, name, False, BUDGET_TEXT) for name in entries)
            continue
        first_seen[key] = number
        rows.extend(
            _judge(
                repo,
                number,
                worktree,
                entries,
                dry_run=dry_run,
                allow_young=allow_young,
                own_session=own_session,
                process_cwds=process_cwds,
                wall_clock=wall_clock,
            )
        )
    return ManifestReport(tuple(rows), tuple(unjudged), dry_run)


def _judge(
    repo: Path,
    number: int,
    worktree: str,
    entries: tuple[str, ...],
    *,
    dry_run: bool,
    allow_young: bool,
    own_session: str | None,
    process_cwds: Callable[[], Mapping[int, Path]] | None,
    wall_clock: Callable[[], float],
) -> list[ManifestRow]:
    """The rows for one worktree: its named entries, whatever else was removed, any refusal."""
    result = dispose_worktree_scratch(
        repo,
        Path(worktree),
        dry_run=dry_run,
        process_cwds=process_cwds,
        wall_clock=wall_clock,
        own_session=own_session,
        named=entries,
        allow_young=allow_young,
    )
    named = set(entries)
    whole = str(Path(worktree))
    for line in result.lines:
        if line.entry == whole and not line.disposed:
            # The worktree itself is refused: one row with the reason, not one per entry. An
            # entry deleted before the refusal (the credentials pass) still gets its row.
            done = [
                ManifestRow(number, worktree, each.entry, True, each.text)
                for each in result.lines
                if each.disposed
            ]
            return [*done, ManifestRow(number, worktree, "-", False, line.text)]
    rows = [
        ManifestRow(number, worktree, line.entry, line.disposed, line.text)
        for line in result.lines
        # An entry the caller did not name that was kept is not part of this run's table.
        if line.disposed or line.entry in named
    ]
    judged = {row.entry for row in rows}
    rows.extend(
        ManifestRow(number, worktree, name, False, "refused: no verdict: nothing listed it")
        for name in entries
        if name not in judged
    )
    return rows
