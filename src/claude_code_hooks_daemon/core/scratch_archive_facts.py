"""Fresh facts for an apply run's claim re-check (Plan 00627 Task 3.8, DESIGN.md section 5.2).

:class:`~claude_code_hooks_daemon.core.scratch_deletion` takes
callables; these are the ones the CLI wires. Both fail towards "not safe": an
answer that cannot be known counts as live, or as referenced.

:func:`entry_in_use` deliberately reads no age signal. The sweep's liveness
(``scratch_liveness.entry_liveness``) also treats a recently changed root ctime
as activity; the claim's own rename changes that ctime, so the same signal at
claim time would refuse every claim. Age is judged once, by the classification.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_archive_claim import CLAIM_PREFIX
from claude_code_hooks_daemon.core.scratch_liveness import (
    BackgroundRecords,
    ProcessCwdReading,
    checkout_root,
    command_names_path,
    session_hold_reasons,
)
from claude_code_hooks_daemon.core.scratch_references import ReferenceSet
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

_LOG = logging.getLogger(__name__)

#: How long one process-table read is reused within an apply run.
DEFAULT_SHARED_READING_SECONDS = 1.0


def liveness_unknown(reading: ProcessCwdReading, background: BackgroundRecords) -> str:
    """Why nothing can be concluded from ``reading`` and ``background``; "" when it can.

    An unreadable pid that may hold more than our privileges, an empty process
    map or unreadable background records each leave liveness unknown, which
    every caller reads as "in use". An unreadable plain process of our own
    (``reading.unreadable_own``) does not: the sweep's own rule
    (``scratch_sweep.liveness_unknown_reason``, GitHub #617/#732) protects an
    entry only such a process could be in by its age.
    """
    if background.error:
        return background.error
    if reading.unreadable:
        return f"{len(reading.unreadable)} process(es) unreadable"
    if not reading.cwds:
        return "no process working directory could be read"
    return ""


def entry_in_use(
    name: str,
    *,
    root: Path,
    relative_root: str | None,
    reading: ProcessCwdReading,
    background: BackgroundRecords,
    lifetime_only: bool = False,
) -> bool:
    """True when a process or a tracked background command may be using entry ``name``.

    ``root`` must be the resolved scratch root (process working directories are
    resolved). Both ``<root>/<name>`` and ``<root>/.sweeping-<name>`` count, as a
    working directory or as a file held open by a descriptor or a map. A possibly
    privileged unreadable pid, an empty process map or unreadable background
    records are "live": liveness is then unknown (:func:`liveness_unknown`).
    ``lifetime_only`` says the classification found the entry due by its maximum
    lifetime alone (its idle time has not run out): an unreadable plain process of
    our own (``reading.unreadable_own``) may be writing in it, so it is live too.
    """
    if liveness_unknown(reading, background):
        return True
    if lifetime_only and reading.unreadable_own:
        return True
    names = (name, f"{CLAIM_PREFIX}{name}")
    paths = tuple(root / each for each in names)
    if any(path_is_relative_to(cwd, path) for cwd in reading.cwds.values() for path in paths):
        return True
    held = (each for opened in reading.open_paths.values() for each in opened)
    if any(path_is_relative_to(each, path) for each in held for path in paths):
        return True
    # Each needle with the checkout root it implies (None for an absolute needle).
    needles: list[tuple[str, str | None]] = [(str(path), None) for path in paths]
    if relative_root:
        needles.extend(
            (f"{relative_root}/{each}", checkout_root(str(path), f"{relative_root}/{each}"))
            for each, path in zip(names, paths, strict=True)
        )
    # A background record has no working directory; a process text is read with its own.
    texts: list[tuple[str, Path | None]] = [(command, None) for command in background.commands]
    texts.extend((text, reading.cwds.get(pid)) for pid, text in reading.texts.items())
    return any(
        command_names_path(text, needle, root=found, cwd=cwd)
        for text, cwd in texts
        for needle, found in needles
    )


def container_in_use(
    session: str,
    *,
    root: Path,
    relative_root: str | None,
    reading: ProcessCwdReading,
    background: BackgroundRecords,
) -> bool:
    """True when session directory ``session`` holds EVERY child live, by the sweep's own rule.

    The same judgement the sweep report applies
    (:func:`~claude_code_hooks_daemon.core.scratch_liveness.session_hold_reasons`),
    so ``--apply`` and the report agree for the siblings of an entry something
    names: work inside one child holds that child only (its own
    :func:`entry_in_use` judges it), where a process at, or text naming, the
    session itself holds all. Unknown liveness is "in use", as in
    :func:`entry_in_use`.
    """
    if liveness_unknown(reading, background):
        return True
    return bool(
        session_hold_reasons(
            resolved=root / session,
            relative=f"{relative_root}/{session}" if relative_root else None,
            cwds=reading.cwds,
            commands=(*background.commands, *background.finished),
            process_texts=reading.texts,
        )
    )


class SharedReading:
    """One process-table read reused while it is fresh, so a run reads ``/proc`` once.

    Reading every process for every entry costs processes times entries. A
    reading is reused until it is ``max_age_seconds`` old by ``clock``, then
    read again: the claim's re-check still sees a process that appeared in the
    last moments, but entries checked in the same instant share one read.
    """

    def __init__(
        self,
        read: Callable[[], ProcessCwdReading],
        clock: Callable[[], float],
        *,
        max_age_seconds: float = DEFAULT_SHARED_READING_SECONDS,
    ) -> None:
        self._read = read
        self._clock = clock
        self._max_age = max_age_seconds
        self._held: tuple[float, ProcessCwdReading] | None = None

    def discard(self) -> None:
        """Forget the held reading: the next call reads the process table now."""
        self._held = None

    def __call__(self) -> ProcessCwdReading:
        now = self._clock()
        if self._held is None or not 0 <= now - self._held[0] < self._max_age:
            self._held = (now, self._read())
        return self._held[1]


class LazyReferences:
    """``referenced(name)``: the reference set built on first use, once per run.

    True when a tracked file names the entry, when the set is unknown, when the
    name cannot be searched for, or when building the set failed.
    """

    def __init__(self, build: Callable[[], ReferenceSet]) -> None:
        self._build = build
        self._set: ReferenceSet | None = None

    def __call__(self, name: str) -> bool:
        found = self._loaded().for_entry(name)
        return bool(found.unknown or found.sites)

    def root_named(self) -> bool:
        """True when a tracked file names the root itself, or the set is unknown.

        A session directory's children are all held by this: from inside the
        session, a mention of the parent root is a mention of every child.
        """
        loaded = self._loaded()
        return bool(loaded.unknown or loaded.root_sites)

    def _loaded(self) -> ReferenceSet:
        if self._set is None:
            try:
                self._set = self._build()
            except Exception as exc:  # any failure leaves the answer unknown
                log_and_continue(
                    _LOG,
                    exc,
                    reason="a failed reference-set build leaves every entry in use (unknown)",
                )
                self._set = ReferenceSet(unknown=f"reference set could not be built: {exc}")
        return self._set


__all__ = [
    "DEFAULT_SHARED_READING_SECONDS",
    "LazyReferences",
    "SharedReading",
    "container_in_use",
    "entry_in_use",
    "liveness_unknown",
]
