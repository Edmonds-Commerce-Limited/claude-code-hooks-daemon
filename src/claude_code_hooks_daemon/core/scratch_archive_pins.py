"""The git refs that pin an archived worktree's commits (issue #608).

Archiving a detached worktree prunes its git record, which held its HEAD, index,
reflog and per-worktree refs. Those commits are pinned first under
``refs/scratch-archive/<archive-id>/`` so a restore can bring the worktree back;
:func:`drop_archive_pins` deletes them when the archive itself expires.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_repo import run_git

#: Where the commits an archived worktree's record alone held are pinned.
PIN_PREFIX: Final[str] = "refs/scratch-archive/"


def drop_archive_pins(project_root: Path, archive_id: str) -> str:
    """Delete every ``refs/scratch-archive/<archive_id>/`` ref; "" when done, else why not.

    An archive with no pins (any scratch entry that is not a worktree) is done at once.
    A failure is returned, never raised, so an expiry run reports it and goes on.
    """
    prefix = f"{PIN_PREFIX}{archive_id}/"
    listing = run_git(project_root, "for-each-ref", "--format=%(refname)", prefix)
    if listing.returncode != 0:
        return f"pins of {archive_id} not dropped: {listing.stderr.strip()[:200]}"
    for ref in filter(None, listing.stdout.splitlines()):
        deleted = run_git(project_root, "update-ref", "-d", ref)
        if deleted.returncode != 0:
            return f"pins of {archive_id} not dropped ({ref}): {deleted.stderr.strip()[:200]}"
    return ""


__all__ = ["PIN_PREFIX", "drop_archive_pins"]
