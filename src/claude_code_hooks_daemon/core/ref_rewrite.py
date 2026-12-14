"""Typed ref rewrites an agent must not run.

Two families, both written by an agent in a plain git command:

* a ``git update-ref`` that deletes or overwrites a ref under ``refs/hooks-daemon/``: the
  active-wip ledger and the other daemon records change only through ``hooks-daemon``
  commands, which fetch, lease and push them;
* a force-reset of an EXISTING branch whose old tip is not contained in the new one
  (``git branch -f``, ``-M``/``-C`` onto an existing name, ``git checkout -B``,
  ``git switch -C`` and ``git update-ref refs/heads/<x> <rev>``). Commits only the old tip
  held would survive only in a reflog.

A branch that does not exist yet and a fast-forward are allowed. A shape that cannot be
resolved is refused (fail closed).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

LEDGER_PREFIX: Final[str] = "refs/hooks-daemon/"
_HEADS: Final[str] = "refs/heads/"
_OPTIONS_END: Final[str] = "--"
_MIN_LONG_PREFIX: Final[int] = 3
_BRANCH_LONG: Final[tuple[str, ...]] = ("--force", "--move", "--copy", "--delete")
_RESET_LONG: Final[str] = "--force-create"
_NOT_FOUND: Final[int] = 1


class _Unresolved(Exception):
    """A reset whose old or new tip could not be read."""


@dataclass(frozen=True)
class _Reset:
    """One branch reset: the branch it overwrites and the revision it moves to."""

    branch: str
    revision: str


def _long(argument: str, options: tuple[str, ...]) -> str | None:
    """The one of ``options`` that ``argument`` names or abbreviates, else None."""
    if argument in options:
        return argument
    if len(argument) - 2 < _MIN_LONG_PREFIX:
        return None
    found = [option for option in options if option.startswith(argument)]
    return found[0] if len(found) == 1 else None


def _positionals(arguments: tuple[str, ...]) -> list[str]:
    ended = False
    words: list[str] = []
    for argument in arguments:
        if ended or not argument.startswith("-"):
            words.append(argument)
        elif argument == _OPTIONS_END:
            ended = True
    return words


def _branch_reset(run: GitInvocation) -> _Reset | None:
    """The reset ``git branch`` makes, or None when it is no forced create, move or copy."""
    force = move_or_copy = delete = False
    for argument in run.arguments:
        if argument == _OPTIONS_END:
            break
        if argument.startswith("--"):
            option = _long(argument, _BRANCH_LONG)
            force = force or option == "--force"
            move_or_copy = move_or_copy or option in {"--move", "--copy"}
            delete = delete or option == "--delete"
        elif argument.startswith("-"):
            letters = set(argument[1:])
            force = force or bool(letters & {"f", "M", "C", "D"})
            move_or_copy = move_or_copy or bool(letters & {"m", "M", "c", "C"})
            delete = delete or bool(letters & {"d", "D"})
    if delete or not force:
        return None
    words = _positionals(run.arguments)
    if move_or_copy:
        if not words:
            return None
        return _Reset(words[-1], words[0] if len(words) > 1 else "HEAD")
    if not words:
        return None
    return _Reset(words[0], words[1] if len(words) > 1 else "HEAD")


def _create_reset(run: GitInvocation) -> _Reset | None:
    """The reset ``git checkout -B`` / ``git switch -C`` makes, or None."""
    arguments = run.arguments
    for index, argument in enumerate(arguments):
        if argument == _OPTIONS_END:
            return None
        if argument.startswith("--"):
            # `--force` alone is another option (discard changes): only `--force-c...` resets.
            named = argument.startswith("--force-") and _long(argument, (_RESET_LONG,)) is not None
        else:
            named = argument.startswith("-") and bool(set(argument[1:]) & {"B", "C"})
        if not named:
            continue
        attached = argument[2:] if argument[:2] in {"-B", "-C"} else ""
        rest = _positionals(arguments[index + 1 :])
        if attached:
            return _Reset(attached, rest[0] if rest else "HEAD")
        if not rest:
            raise _Unresolved(f"`{argument}` names no branch")
        return _Reset(rest[0], rest[1] if len(rest) > 1 else "HEAD")
    return None


def _update_ref_reset(run: GitInvocation) -> _Reset | str | None:
    """The branch ``git update-ref`` overwrites, a ledger refusal, or None."""
    arguments = run.arguments
    if "--stdin" in arguments:
        raise _Unresolved("`update-ref --stdin` names its refs where this guard cannot read them")
    delete = False
    operands: list[str] = []
    skip_next = False
    for argument in arguments:
        if skip_next:
            skip_next = False
        elif argument == "-m":
            skip_next = True
        elif argument == "-d":
            delete = True
        elif not argument.startswith("-"):
            operands.append(argument)
    if any(operand.startswith(LEDGER_PREFIX) for operand in operands):
        return _ledger_refusal()
    if delete or not operands or not operands[0].startswith(_HEADS):
        return None
    if len(operands) < 2:
        raise _Unresolved("`update-ref` names no new value")
    return _Reset(operands[0].removeprefix(_HEADS), operands[1])


def _ledger_refusal() -> str:
    command = daemon_cli_command_for_docs("active-wip")
    return (
        f"Not run: a typed `git update-ref` of a ref under `{LEDGER_PREFIX}`. The active-wip "
        "ledger and the other daemon records change only through `hooks-daemon` commands, "
        f"which fetch, lease and push them: use `{command} list | add <branch> --reason ... | "
        "clear <branch>`."
    )


def _commit(directory: Path, revision: str) -> str:
    if revision.startswith("-"):
        raise _Unresolved(f"`{revision}` is not a revision")
    answer = run_git(directory, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    if answer.returncode != 0:
        raise _Unresolved(f"`{revision}` could not be resolved to a commit")
    return answer.stdout.strip()


def _judge(directory: Path, reset: _Reset) -> str | None:
    """Why ``reset`` is refused, or None when it creates the branch or fast-forwards it."""
    ref = f"{_HEADS}{reset.branch}"
    existing = run_git(directory, "rev-parse", "--verify", "--quiet", ref)
    if existing.returncode == _NOT_FOUND:
        return None
    if existing.returncode != 0:
        raise _Unresolved(f"branch `{reset.branch}` could not be read")
    old = existing.stdout.strip()
    new = _commit(directory, reset.revision)
    contained = run_git(directory, "merge-base", "--is-ancestor", old, new)
    if contained.returncode == 0:
        return None
    if contained.returncode != _NOT_FOUND:
        raise _Unresolved(f"whether `{reset.revision}` holds `{reset.branch}` could not be read")
    return (
        f"Not run: this resets the existing branch `{reset.branch}` ({old[:9]}) to "
        f"`{reset.revision}` ({new[:9]}), which does not contain it. Commits only the old tip "
        "holds would be left to the reflog. Fast-forward it (`git merge --ff-only`), give the "
        "new work another branch name, or retire the branch with "
        f"`{daemon_cli_command_for_docs('delete-branch', reset.branch)}`."
    )


def _resets_of(run: GitInvocation) -> _Reset | str | None:
    if run.subcommand == "branch":
        return _branch_reset(run)
    if run.subcommand in {"checkout", "switch"}:
        return _create_reset(run)
    if run.subcommand == "update-ref":
        return _update_ref_reset(run)
    return None


def ref_rewrite_refusal(command: str, cwd: Path) -> str | None:
    """Why ``command`` rewrites a daemon ref or resets a branch destructively, else None.

    Args:
        command: The shell command line.
        cwd: The directory the command starts in.

    Returns:
        The refusal text, or None when nothing in ``command`` is such a rewrite.
    """
    for run in git_invocations(command):
        try:
            found = _resets_of(run)
            if found is None:
                continue
            if isinstance(found, str):
                return found
            problem = placement_problem(run, cwd)
            if problem is not None:
                raise _Unresolved(problem)
            refusal = _judge(invocation_directory(run, cwd), found)
        except _Unresolved as exc:
            return (
                f"Not run: this may reset a branch or rewrite a daemon ref and could not be "
                f"read ({exc}). Name the branch and a plain revision, or use a `hooks-daemon` "
                "command."
            )
        if refusal is not None:
            return refusal
    return None
