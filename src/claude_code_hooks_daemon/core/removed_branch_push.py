"""Say so when a push creates a remote branch again that a vote removed (GitHub #828).

A stale copy in another clone still holds the removed commit, and pushing it brings the
branch back unnoticed. The removal ledger is tracked, so every clone that has pulled knows
of the vote. A warning, never a refusal: the restore line printed with each removal is the
same push, and a branch that came back by mistake costs a second delete, not work.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from claude_code_hooks_daemon.core.branch_reject import RejectError, read_ledger
from claude_code_hooks_daemon.core.push_checks import pushed_branches


def returned_branch_notes(lines: Sequence[str], ledger: Path) -> tuple[str, ...]:
    """One note per branch in ``lines`` that the push creates at a commit a vote removed."""
    created = [push for push in pushed_branches(lines) if set(push.remote_tip) == {"0"}]
    if not created:
        return ()
    try:
        removals = [line for line in read_ledger(ledger) if line.remote]
    except RejectError as exc:
        return (f"the branch removal ledger could not be read: {exc}",)
    notes: list[str] = []
    for push in created:
        # The remote's name is each clone's own, so any remote's removal counts.
        found = [line for line in removals if (line.branch, line.tip) == (push.name, push.tip)]
        if not found:
            continue
        last = max(found, key=lambda line: line.removed_at)
        day = datetime.fromtimestamp(last.removed_at, tz=UTC).strftime("%Y-%m-%d")
        notes.append(
            f"`{push.name}` was removed from the remote at this very commit on {day} by a vote "
            f"({last.reasons or 'no reasons recorded'}), and this push creates it again. If that "
            "is not a deliberate restore, delete it again and drop the stale local copy"
        )
    return tuple(notes)
