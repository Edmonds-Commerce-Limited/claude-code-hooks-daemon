"""What holds a directory: the process and background-command facts a worktree rule reads.

Both answers fail towards "held": a reading that cannot be known counts as live.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_liveness import (
    ENVIRON_SEPARATOR,
    BackgroundRecords,
    ProcessCwdReading,
    checkout_root,
    command_names_path,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

#: The name prefix of a directory a removal had claimed by rename; a holder may still name it.
CLAIM_PREFIX = ".sweeping-"


def liveness_unknown(reading: ProcessCwdReading, background: BackgroundRecords) -> str:
    """Why nothing can be concluded from ``reading`` and ``background``; "" when it can.

    An unreadable pid that may hold more than our privileges, an empty process
    map or unreadable background records each leave liveness unknown, which
    every caller reads as "held". An unreadable plain process of our own
    (``reading.unreadable_own``) does not.
    """
    if background.error:
        return background.error
    if reading.unreadable:
        return f"{len(reading.unreadable)} process(es) unreadable"
    if not reading.cwds:
        return "no process working directory could be read"
    return ""


@dataclass(frozen=True)
class EntryHolders:
    """What holds an entry: the unknown-liveness reason and each named holder."""

    #: Why liveness is unknown (:func:`liveness_unknown`); "" when it is known.
    unknown: str = ""
    #: One line per holder: a process (pid and program name) or a background record.
    holders: tuple[str, ...] = ()

    @property
    def held(self) -> bool:
        """True when the entry may be in use: liveness unknown, or a holder found."""
        return bool(self.unknown or self.holders)

    def describe(self) -> str:
        """The unknown-reason and the holders as one phrase; "" when nothing holds it."""
        parts = [f"liveness unknown: {self.unknown}"] if self.unknown else []
        parts.extend(self.holders)
        return "; ".join(parts)


def _program(command: str) -> str:
    """The program name of ``command``: its first word's basename, nothing else.

    Only the program is named, never the arguments: a command line can carry a
    token, and a holder line is printed and written to JSON.
    """
    words = command.split()
    if not words:
        return "command unknown"
    return words[0].rsplit("/", 1)[-1] or "command unknown"


def entry_holders(
    name: str,
    *,
    root: Path,
    relative_root: str | None,
    reading: ProcessCwdReading,
    background: BackgroundRecords,
) -> EntryHolders:
    """Everything that holds entry ``name``, named; the judgement a caller reads through :attr:`EntryHolders.held`.

    ``root`` must be the resolved scratch root (process working directories are
    resolved). Both ``<root>/<name>`` and ``<root>/.sweeping-<name>`` count, as a
    working directory or as a file held open by a descriptor or a map. Liveness
    that cannot be known (:func:`liveness_unknown`) is reported as ``unknown``
    and the holders are still looked for.
    """
    unknown = liveness_unknown(reading, background)
    names = (name, f"{CLAIM_PREFIX}{name}")
    paths = tuple(root / each for each in names)
    # Each needle with the checkout root it implies (None for an absolute needle).
    needles: list[tuple[str, str | None]] = [(str(path), None) for path in paths]
    if relative_root:
        needles.extend(
            (f"{relative_root}/{each}", checkout_root(str(path), f"{relative_root}/{each}"))
            for each, path in zip(names, paths, strict=True)
        )

    def command_of(pid: int) -> str:
        text = reading.texts.get(pid)
        if text is None:
            return "command unknown"
        return _program(text.partition(ENVIRON_SEPARATOR)[0])

    holders: list[str] = []
    pids = sorted({*reading.cwds, *reading.open_paths, *reading.texts})
    for pid in pids:
        cwd = reading.cwds.get(pid)
        how: list[str] = []
        if cwd is not None and any(path_is_relative_to(cwd, path) for path in paths):
            how.append("has its working directory inside")
        if any(
            path_is_relative_to(opened, path)
            for opened in reading.open_paths.get(pid, ())
            for path in paths
        ):
            how.append("holds a path inside open")
        text = reading.texts.get(pid)
        if text is not None and any(
            command_names_path(text, needle, root=found, cwd=cwd) for needle, found in needles
        ):
            how.append("names it in its command line or environment")
        if how:
            holders.append(f"process {pid} ({command_of(pid)}) {' and '.join(how)}")
    # A background record has no working directory.
    holders.extend(
        f"a background command ({_program(command)}) names it"
        for command in background.commands
        if any(command_names_path(command, needle, root=found) for needle, found in needles)
    )
    return EntryHolders(unknown=unknown, holders=tuple(holders))


__all__ = [
    "EntryHolders",
    "entry_holders",
    "liveness_unknown",
]
