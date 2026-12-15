"""Ref-name and short-flag reading shared by every guard that judges a git command.

Two small readings that were hand-rolled in each guard and drifted:

* which BRANCH a ref operand names, the way git resolves it: ``x``, ``heads/x`` and
  ``refs/heads/x`` all mean branch ``x``; ``tags/x``, ``remotes/x`` and any other ``refs/``
  path are not branches;
* which letters a combined short flag carries (``-fB`` is ``f`` and ``B``).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.git_long_options import resolve_long_option
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git

_QUALIFIED_HEADS: Final[str] = "heads/"
_NOT_BRANCH_PREFIXES: Final[tuple[str, ...]] = ("refs/", "tags/", "remotes/")
_TAGS_PREFIX: Final[str] = "refs/tags/"
_LONG_PREFIX: Final[str] = "--"
_SHORT_PREFIX: Final[str] = "-"
#: ``git symbolic-ref`` / ``git update-ref`` short options that take a value (``-m``).
_MESSAGE_LETTERS: Final[str] = "m"
#: ``git show-ref --verify --quiet`` exits 1 for a ref that does not exist; any other
#: non-zero result (a timeout, a broken repository) says nothing about the ref.
_REF_ABSENT: Final[int] = 1


class UnreadableRefError(Exception):
    """A ref-existence check failed, so whether the ref exists is unknown."""


def short_flag_letters(argument: str) -> frozenset[str]:
    """The letters of a short-flag cluster (``-fB``), empty for a long option or a word."""
    if argument.startswith(_LONG_PREFIX) or not argument.startswith(_SHORT_PREFIX):
        return frozenset()
    return frozenset(argument[len(_SHORT_PREFIX) :])


@dataclass(frozen=True)
class ShortCluster:
    """A short-flag word read for the letters that take a value.

    ``flags`` are the letters up to and including the first value letter (the rest of the
    word is that letter's value, not more flags). ``value_letter`` is that letter, empty
    when the word carries none; ``attached`` is the value written in the same word.
    """

    flags: frozenset[str]
    value_letter: str = ""
    attached: str = ""

    @property
    def wants_next_word(self) -> bool:
        """True when the value letter ends the word, so the next word is its value."""
        return bool(self.value_letter) and not self.attached


def read_short_cluster(argument: str, value_letters: str) -> ShortCluster:
    """Read ``argument`` as a short-flag cluster whose ``value_letters`` take a value.

    git hands the rest of a word to the first letter that takes a value: ``-bnewB`` is the
    flag ``b`` with the value ``newB``, and ``-fBx`` is ``f`` plus ``B`` with the value
    ``x``. A long option, ``--`` or a plain word carries no flags.
    """
    if not short_flag_letters(argument):
        return ShortCluster(flags=frozenset())
    body = argument[len(_SHORT_PREFIX) :]
    for position, letter in enumerate(body):
        if letter in value_letters:
            return ShortCluster(
                flags=frozenset(body[: position + 1]),
                value_letter=letter,
                attached=body[position + 1 :],
            )
    return ShortCluster(flags=frozenset(body))


@dataclass(frozen=True)
class RefArguments:
    """The words of a ``git update-ref`` / ``git symbolic-ref`` command."""

    operands: list[str]
    delete: bool = False
    no_deref: bool = False
    stdin: bool = False


def read_ref_arguments(command: str, arguments: tuple[str, ...]) -> RefArguments:
    """Read the operands and the delete, ``--no-deref`` and ``--stdin`` flags of a ref command.

    ``-m`` takes the next word as its message, so that word is no operand. A long option is
    resolved against git's own list for ``command`` (``update-ref`` or ``symbolic-ref``),
    so an abbreviation counts.

    Raises:
        AmbiguousOptionError: A long option git itself rejects as ambiguous.
    """
    operands: list[str] = []
    delete = no_deref = stdin = False
    skip_next = False
    for argument in arguments:
        if skip_next:
            skip_next = False
        elif argument.startswith(_LONG_PREFIX):
            option = resolve_long_option(command, argument)
            delete = delete or option == "--delete"
            no_deref = no_deref or option == "--no-deref"
            stdin = stdin or option == "--stdin"
        elif argument.startswith(_SHORT_PREFIX):
            cluster = read_short_cluster(argument, _MESSAGE_LETTERS)
            delete = delete or "d" in cluster.flags
            skip_next = cluster.wants_next_word
        else:
            operands.append(argument)
    return RefArguments(operands, delete, no_deref, stdin)


def branch_of_ref(ref: str) -> str | None:
    """The branch ``ref`` names, or None when it names no branch.

    ``refs/heads/x`` and ``heads/x`` mean ``x``, and a bare word is the branch of that name
    (a branch-name operand, or a fetch destination). Anything else under ``refs/``,
    ``tags/`` or ``remotes/`` is not a branch.
    """
    if not ref:
        return None
    if ref.startswith(HEADS_PREFIX):
        return ref.removeprefix(HEADS_PREFIX) or None
    if ref.startswith(_QUALIFIED_HEADS):
        return ref.removeprefix(_QUALIFIED_HEADS) or None
    if ref.startswith(_NOT_BRANCH_PREFIXES):
        return None
    return ref


def literal_branch_of_ref(ref: str) -> str | None:
    """The branch a LITERAL ref operand names: only a full ``refs/heads/x`` does.

    ``git update-ref`` and ``git symbolic-ref`` do not expand a short name: ``heads/x`` is
    a file in the git directory, not the branch ``x``.
    """
    if not ref.startswith(HEADS_PREFIX):
        return None
    return ref.removeprefix(HEADS_PREFIX) or None


def destination_branch(directory: Path, destination: str) -> str | None:
    """The branch a fetch or push destination writes in ``directory``, as git resolves it.

    A bare ``x`` is the branch ``x`` unless only a tag ``x`` exists: git writes the branch
    when both exist and the source is a branch (reproduced), and writes the tag when no
    branch of that name does. A name that exists as neither is a new branch.

    Raises ``UnreadableRefError`` when the branch check neither finds nor rules out the
    branch: only git's own "absent" answer may let the destination read as a tag.
    """
    branch = branch_of_ref(destination)
    if branch is None or destination != branch:
        return branch
    has_branch = run_git(directory, "show-ref", "--verify", "--quiet", HEADS_PREFIX + branch)
    if has_branch.returncode == 0:
        return branch
    if has_branch.returncode != _REF_ABSENT:
        raise UnreadableRefError(f"whether branch `{branch}` exists could not be checked")
    has_tag = run_git(directory, "show-ref", "--verify", "--quiet", _TAGS_PREFIX + branch)
    if has_tag.returncode == 0:
        return None
    return branch
