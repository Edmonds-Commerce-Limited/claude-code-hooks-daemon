"""Whether a merge commit holds nothing a person wrote (GitHub #806, #1012).

A two-parent merge whose tree is exactly what ``git merge-tree --write-tree`` makes of its
parents adds no line of its own: whatever holds both parents holds every line of it. A
conflict resolved by hand, a change folded into the merge, an octopus, or anything git
cannot answer is not shown clean.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git

#: ``git rev-list --parents -n 1`` of a two-parent merge: the merge, then its parents.
_MERGE_AND_TWO_PARENTS: Final[int] = 3


def merge_parents(repo: Path, commit: str) -> tuple[str, ...] | None:
    """The parents of ``commit``, or None when git cannot name them."""
    listed = run_git(repo, "rev-list", "--parents", "-n", "1", commit, timeout=Timeout.GIT_CONTEXT)
    words = listed.stdout.split() if listed.returncode == 0 else []
    return tuple(words[1:]) if words else None


def is_clean_merge(repo: Path, commit: str, parents: tuple[str, ...] | None = None) -> bool:
    """Whether ``commit`` is a two-parent merge whose tree is git's clean re-merge of them.

    ``parents`` saves a read when the caller already has them. ``merge-tree --write-tree``
    writes the rebuilt tree's objects to the object store, unreferenced, as any merge
    attempt does.
    """
    found = parents if parents is not None else merge_parents(repo, commit)
    if found is None or len(found) != _MERGE_AND_TWO_PARENTS - 1:
        return False
    made = run_git(
        repo, "merge-tree", "--write-tree", "--no-messages", *found, timeout=Timeout.GIT_CONTEXT
    )
    tree = run_git(repo, "rev-parse", f"{commit}^{{tree}}", timeout=Timeout.GIT_CONTEXT)
    if made.returncode != 0 or tree.returncode != 0:
        return False
    return made.stdout.split()[:1] == [tree.stdout.strip()]
