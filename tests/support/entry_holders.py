"""A yes/no reading of ``entry_holders`` for the liveness tests (Plan 00665)."""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.scratch_archive_facts import entry_holders, liveness_unknown
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading


def entry_in_use(
    name: str,
    *,
    root: Path,
    relative_root: str | None,
    reading: ProcessCwdReading,
) -> bool:
    """True when liveness is unknown or a process holds ``name``."""
    if liveness_unknown(reading):
        return True
    return entry_holders(name, root=root, relative_root=relative_root, reading=reading).held
