"""Commits above merged work that hold no work of their own (GitHub #1174, #887).

Two kinds: empty commits at the very top, and one two-parent merge below them whose tree is
the one git makes of its parents by itself, both of them merged. Dropping either loses no
line anyone wrote.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.utils.clean_merge import is_clean_merge, merge_parents
from claude_code_hooks_daemon.utils.git_repo import run_git

_SHORT: Final[int] = 12
_TWO_PARENTS: Final[int] = 2


@dataclass(frozen=True)
class LandedTop:
    """What stands above the merged work under ``tip``.

    ``merged`` is the one merged commit below the empty ones, or the two merged parents of
    a clean merge. ``empties`` counts the empty commits.
    """

    tip: str
    merged: tuple[str, ...]
    empties: int
    #: The clean merge below the empty commits; the tip itself when there are none.
    merge: str | None = None

    def words(self) -> str:
        """The merged work and what stands above it, for a report."""
        if self.merge is None:
            named = f"{self.merged[0][:_SHORT]} merged"
        else:
            sides = " and ".join(side[:_SHORT] for side in self.merged)
            named = f"{self.merge[:_SHORT]} is a clean merge of {sides}, both merged"
        if not self.empties:
            return named
        noun = "commit" if self.empties == 1 else "commits"
        return f"{named}, with {self.empties} empty {noun} above it ({self.tip[:_SHORT]})"


def _is_merged(repo: Path, commit: str, base: str) -> bool:
    done = run_git(repo, "merge-base", "--is-ancestor", commit, base, timeout=Timeout.GIT_CONTEXT)
    return done.returncode == 0


def landed_top(repo: Path, tip: str, base: str, *, merges: bool) -> LandedTop | None:
    """What stands above work merged into ``base``, or None when ``tip`` holds work.

    None as well for a ``tip`` that is itself merged, and when git cannot say. A clean
    merge counts only with ``merges``.
    """
    top = empty_top_run(repo, tip, base)
    if top is None:
        return None
    below, empties = top.effective_tip, len(top.dropped)
    if _is_merged(repo, below, base):
        return LandedTop(tip, (below,), empties) if empties else None
    parents = merge_parents(repo, below) if merges else None
    if parents is None or len(parents) != _TWO_PARENTS:
        return None
    if not all(_is_merged(repo, parent, base) for parent in parents):
        return None
    return LandedTop(tip, parents, empties, below) if is_clean_merge(repo, below, parents) else None
