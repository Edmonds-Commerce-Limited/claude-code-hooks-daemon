"""Ref-name and short-flag reading shared by every guard that judges a git command.

Two small readings that were hand-rolled in each guard and drifted:

* which BRANCH a ref operand names, the way git resolves it: ``x``, ``heads/x`` and
  ``refs/heads/x`` all mean branch ``x``; ``tags/x``, ``remotes/x`` and any other ``refs/``
  path are not branches;
* which letters a combined short flag carries (``-fB`` is ``f`` and ``B``).
"""

from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git

_QUALIFIED_HEADS: Final[str] = "heads/"
_NOT_BRANCH_PREFIXES: Final[tuple[str, ...]] = ("refs/", "tags/", "remotes/")
_TAGS_PREFIX: Final[str] = "refs/tags/"
_LONG_PREFIX: Final[str] = "--"
_SHORT_PREFIX: Final[str] = "-"


def short_flag_letters(argument: str) -> frozenset[str]:
    """The letters of a short-flag cluster (``-fB``), empty for a long option or a word."""
    if argument.startswith(_LONG_PREFIX) or not argument.startswith(_SHORT_PREFIX):
        return frozenset()
    return frozenset(argument[len(_SHORT_PREFIX) :])


def branch_of_ref(ref: str, *, bare: bool = True) -> str | None:
    """The branch ``ref`` names, or None when it names no branch.

    ``refs/heads/x`` and ``heads/x`` mean ``x``. Anything else under ``refs/``, ``tags/`` or
    ``remotes/`` is not a branch. A bare word is the branch of that name when ``bare`` is
    true (a branch-name operand, or a fetch destination); a reading that takes only full
    refs (``update-ref``) passes ``bare=False``.
    """
    if not ref:
        return None
    if ref.startswith(HEADS_PREFIX):
        return ref.removeprefix(HEADS_PREFIX) or None
    if ref.startswith(_QUALIFIED_HEADS):
        return ref.removeprefix(_QUALIFIED_HEADS) or None
    if ref.startswith(_NOT_BRANCH_PREFIXES):
        return None
    return ref if bare else None


def destination_branch(directory: Path, destination: str) -> str | None:
    """The branch a fetch or push destination writes in ``directory``, as git resolves it.

    A bare ``x`` is the branch ``x`` unless only a tag ``x`` exists: git writes the branch
    when both exist and the source is a branch (reproduced), and writes the tag when no
    branch of that name does. A name that exists as neither is a new branch.
    """
    branch = branch_of_ref(destination)
    if branch is None or destination != branch:
        return branch
    has_branch = run_git(directory, "show-ref", "--verify", "--quiet", HEADS_PREFIX + branch)
    has_tag = run_git(directory, "show-ref", "--verify", "--quiet", _TAGS_PREFIX + branch)
    if has_tag.returncode == 0 and has_branch.returncode != 0:
        return None
    return branch
