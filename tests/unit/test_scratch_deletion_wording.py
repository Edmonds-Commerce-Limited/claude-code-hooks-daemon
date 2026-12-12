"""User-facing text must not promise an archive or a restore for scratch that is deleted.

Scratch removal is permanent (Plan 00657): the housekeeping apply step and the
merged-worktree disposal delete, and nothing archives a scratch entry any more.
Text that still promises "archived, restorable" is how data gets lost: a reader
who believes a restore exists does not keep what they need. A seat was misled by
exactly that wording in the housekeeping step list (#649).
"""

from __future__ import annotations

import re
from pathlib import Path

from claude_code_hooks_daemon.core.branch_creation import MERGED_WORKTREE_ROUTE
from claude_code_hooks_daemon.daemon.housekeeping import (
    HOUSEKEEPING_STEPS,
    SCRATCH_SWEEP_APPLY_STEP,
)

_REPO = Path(__file__).resolve().parents[2]

# A promise of recovery: "archive"/"archived"/"archives" or "restore"/"restorable".
# "purge-archives" names the one-off command that empties an OLD store, which is
# true and is allowed.
_PROMISE = re.compile(r"(?<!purge-)archiv|restor", re.IGNORECASE)


def _apply_step_purpose() -> str:
    return next(s.purpose for s in HOUSEKEEPING_STEPS if s.name == SCRATCH_SWEEP_APPLY_STEP)


def test_the_apply_step_says_its_deletion_is_permanent() -> None:
    purpose = _apply_step_purpose()
    assert "permanent" in purpose.lower()
    assert not _PROMISE.search(purpose), purpose


def test_the_merged_worktree_route_promises_no_restore() -> None:
    assert not _PROMISE.search(MERGED_WORKTREE_ROUTE), MERGED_WORKTREE_ROUTE


# Phrases that say scratch is archived or restorable. Every one was found in a
# printed message, a help line or a doc after removal became permanent.
_STALE = re.compile(
    r"archives (its|a merged worktree's|every entry) (worktree's )?untracked/scratch"
    r"|archives every entry|archive the scratch|scratch archived first|restorably"
    r"|packing is restorable|archived first|sweep then archives|scratch-sweep worktrees"
    r"|archive then remove|archives it and removes|reap`? archives",
    re.IGNORECASE,
)

# Everything a user or an agent can read: the shipped source (messages, help,
# docstrings, skills, templates), the human docs and the core agent docs.
_SCANNED_ROOTS = ("src", "docs/guides", "CLAUDE/core")


def _scanned_files() -> list[Path]:
    files: list[Path] = []
    for root in _SCANNED_ROOTS:
        for suffix in ("*.py", "*.md"):
            files.extend((_REPO / root).rglob(suffix))
    return sorted(files)


def test_the_scan_reads_the_tree_it_claims() -> None:
    """Vacuity guard: an empty file list would pass every check below."""
    names = {path.name for path in _scanned_files()}
    assert {"housekeeping.py", "scratch_worktree_release.py", "Worktree.core.md"} <= names


def test_no_shipped_text_says_scratch_is_archived_or_restorable() -> None:
    hits = []
    for path in _scanned_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _STALE.search(line):
                hits.append(f"{path.relative_to(_REPO)}:{number}: {line.strip()}")
    assert not hits, "\n".join(hits)
