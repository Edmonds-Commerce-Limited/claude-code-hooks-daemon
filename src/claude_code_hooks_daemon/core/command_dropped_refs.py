"""The refs a Bash command deletes or moves, so they hold nothing once it has run.

A command is judged before any of it runs. A proof that asks git which refs hold a commit
therefore still sees a tag the same command deletes, and counting it lets the command drop
the last name of a commit (GitHub #1121). :func:`dropped_refs` names those refs, so the
proof can leave them out.

It errs towards naming too much: a ref named here without need only makes a proof look for
another holder. A name only the running shell knows drops every ref of its kind.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations

HEADS_PREFIX: Final[str] = "refs/heads/"
REMOTES_PREFIX: Final[str] = "refs/remotes/"
TAGS_PREFIX: Final[str] = "refs/tags/"
_REFS: Final[str] = "refs/"
_TAG: Final[str] = "tag"
_BRANCH: Final[str] = "branch"
_REMOTE: Final[str] = "remote"
_UPDATE_REF: Final[str] = "update-ref"
_STDIN: Final[str] = "--stdin"
_REMOTE_REMOVALS: Final[frozenset[str]] = frozenset({"remove", "rm"})
#: The shortest unique spelling git accepts for each long option.
_DELETE_LONG: Final[tuple[str, str]] = ("--d", "--delete")
_FORCE_LONG: Final[tuple[str, str]] = ("--forc", "--force")
_REMOTES_LONG: Final[tuple[str, str]] = ("--r", "--remotes")
#: Text the shell rewrites before git sees it: a variable, a substitution, a glob, a brace.
_SHELL_TEXT: Final[re.Pattern[str]] = re.compile(r"[$`*?\[{]")


@dataclass(frozen=True)
class DroppedRefs:
    """Full ref names, and the prefixes beneath which every ref counts as dropped."""

    names: frozenset[str] = frozenset()
    prefixes: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.names or self.prefixes)

    def drops(self, ref: str) -> bool:
        """Whether the full name ``ref`` is one of these."""
        return ref in self.names or ref.startswith(tuple(self.prefixes))


def dropped_refs(command: str) -> DroppedRefs:
    """Every ref ``command`` deletes or moves with ``git``.

    ``git tag -d``/``-f``, ``git update-ref``, ``git branch -r -d`` and
    ``git remote remove``. A local ``git branch -d`` is refused where it is typed, so it
    is not read here.
    """
    names: set[str] = set()
    prefixes: set[str] = set()
    for run in git_invocations(command):
        if run.subcommand == _TAG and _has(run, "df", _DELETE_LONG, _FORCE_LONG):
            _add(_operands(run.arguments), TAGS_PREFIX, names, prefixes)
        elif (
            run.subcommand == _BRANCH
            and _has(run, "dD", _DELETE_LONG)
            and _has(run, "r", _REMOTES_LONG)
        ):
            _add(_operands(run.arguments), REMOTES_PREFIX, names, prefixes)
        elif run.subcommand == _UPDATE_REF:
            _add_updated(run, names, prefixes)
        elif (
            run.subcommand == _REMOTE
            and run.arguments[:1]
            and (run.arguments[0] in _REMOTE_REMOVALS)
        ):
            for remote in _operands(run.arguments[1:]) or ["$"]:
                unread = _SHELL_TEXT.search(remote) is not None
                prefixes.add(REMOTES_PREFIX if unread else f"{REMOTES_PREFIX}{remote}/")
    return DroppedRefs(frozenset(names), frozenset(prefixes))


def _has(run: GitInvocation, letters: str, *longs: tuple[str, str]) -> bool:
    """Whether ``run`` carries one of the short ``letters`` or a spelling of a long option."""
    for argument in run.arguments:
        if argument == "--":
            return False
        if argument.startswith("--"):
            if any(
                argument.startswith(least) and full.startswith(argument) for least, full in longs
            ):
                return True
        elif argument.startswith("-") and set(argument[1:]) & set(letters):
            return True
    return False


def _operands(arguments: Sequence[str]) -> list[str]:
    return [argument for argument in arguments if not argument.startswith("-")]


def _add(operands: Sequence[str], prefix: str, names: set[str], prefixes: set[str]) -> None:
    """Name each operand beneath ``prefix``; the whole prefix when one cannot be read."""
    if not operands or any(_SHELL_TEXT.search(operand) for operand in operands):
        prefixes.add(prefix)
        return
    names.update(prefix + operand for operand in operands)


def _add_updated(run: GitInvocation, names: set[str], prefixes: set[str]) -> None:
    operands = _operands(run.arguments)
    if _STDIN in run.arguments or not operands or _SHELL_TEXT.search(" ".join(operands)):
        prefixes.update({HEADS_PREFIX, REMOTES_PREFIX, TAGS_PREFIX})
        return
    names.update(operand for operand in operands if operand.startswith(_REFS))
