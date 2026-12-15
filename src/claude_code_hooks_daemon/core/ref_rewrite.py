"""Typed ref rewrites an agent must not run.

Two families, both written by an agent in a plain git command:

* a ``git update-ref`` that deletes or overwrites a ref under ``refs/hooks-daemon/``: the
  active-wip ledger and the other daemon records change only through ``hooks-daemon``
  commands, which fetch, lease and push them;
* a force-reset of an EXISTING branch whose old tip is not contained in the new one
  (``git branch -f``, ``-M``/``-C`` onto an existing name, ``git checkout -B``,
  ``git switch -C``, ``git worktree add -B``, ``git update-ref refs/heads/<x> <rev>`` or
  ``update-ref HEAD <rev>`` on an attached HEAD, a forced ``git fetch`` or ``git pull``
  refspec into a local branch, and ``git symbolic-ref``). Commits only the old tip held would survive only in a reflog.

A branch that does not exist yet and a fast-forward are allowed. A shape that cannot be
resolved is refused (fail closed); so is a forced fetch from a named remote, whose new tip
cannot be read without the network.
"""

import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.git_long_options import (
    AmbiguousOptionError,
    resolve_long_option,
)
from claude_code_hooks_daemon.core.ref_names import (
    RefArguments,
    UnreadableRefError,
    branch_of_ref,
    destination_branch,
    literal_branch_of_ref,
    read_ref_arguments,
    read_short_cluster,
    short_flag_letters,
)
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
_RESET_LONG: Final[str] = "--force-create"
_FORCE_LONG: Final[str] = "--force"
_NOT_FOUND: Final[int] = 1
_HEAD: Final[str] = "HEAD"
#: The ``_Reset.head_op`` values: the operand named was ``HEAD`` itself.
_UPDATE_HEAD: Final[str] = "update-ref"
_SYMBOLIC_HEAD: Final[str] = "symbolic-ref"
_FETCH: Final[str] = "fetch"
_PULL: Final[str] = "pull"
_WORKTREE_ADD: Final[str] = "worktree add"
#: Per create-and-switch subcommand: the letters that take a branch name, and the one that
#: force-resets it. A letter earlier in a cluster takes the REST of the cluster as its name.
_CREATE_LETTERS: Final[dict[str, tuple[str, str]]] = {
    "checkout": ("bB", "B"),
    "switch": ("cC", "C"),
}
_WORKTREE_VALUE_LETTERS: Final[str] = "bB"
#: ``git fetch`` long options that take a separate value word.
_FETCH_VALUE_LONG: Final[frozenset[str]] = frozenset(
    {
        "--depth",
        "--deepen",
        "--shallow-since",
        "--shallow-exclude",
        "--jobs",
        "--server-option",
        "--upload-pack",
        "--refmap",
        "--filter",
        "--negotiation-tip",
    }
)
_FETCH_VALUE_SHORT: Final[frozenset[str]] = frozenset({"-j", "-o"})
#: ``git pull`` hands its fetch options on and adds the merge ones that take a value word.
_PULL_VALUE_LONG: Final[frozenset[str]] = _FETCH_VALUE_LONG | {
    "--strategy",
    "--strategy-option",
    "--cleanup",
}
_PULL_VALUE_SHORT: Final[frozenset[str]] = _FETCH_VALUE_SHORT | {"-s", "-X"}


class _Unresolved(Exception):
    """A reset whose old or new tip could not be read."""


@dataclass(frozen=True)
class _Reset:
    """One ref move: the branch it overwrites and the revision it moves to.

    ``revision`` is None when the new tip cannot be read at all (a forced fetch from a named
    remote). ``head_op`` is set when the operand was ``HEAD`` itself (``branch`` is then
    ``HEAD``): the branch it stands for is resolved when the move is judged.
    """

    branch: str
    revision: str | None
    head_op: str = ""
    #: ``branch`` is a fetch destination, resolved against the repository when judged.
    destination: bool = False


def _long(command: str, argument: str) -> str | None:
    """The long option of git ``command`` that ``argument`` names or abbreviates, else None.

    An abbreviation git rejects as ambiguous is a command this guard cannot read.
    """
    try:
        return resolve_long_option(command, argument)
    except AmbiguousOptionError as exc:
        raise _Unresolved(str(exc)) from exc


def _ref_arguments(run: GitInvocation) -> RefArguments:
    """The operands and flags of a ``git update-ref`` / ``git symbolic-ref`` command."""
    try:
        return read_ref_arguments(run.subcommand, run.arguments)
    except AmbiguousOptionError as exc:
        raise _Unresolved(str(exc)) from exc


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
            option = _long("branch", argument)
            force = force or option == _FORCE_LONG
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
    letters, reset_letter = _CREATE_LETTERS[run.subcommand]
    for index, argument in enumerate(arguments):
        if argument == _OPTIONS_END:
            return None
        if argument.startswith("--"):
            # `--force` alone is another option (discard changes): only `--force-c...` resets.
            if _long(run.subcommand, argument) != _RESET_LONG:
                continue
            attached = argument.partition("=")[2]
        else:
            cluster = read_short_cluster(argument, letters)
            if cluster.value_letter != reset_letter:
                continue
            attached = cluster.attached
        rest = _positionals(arguments[index + 1 :])
        if attached:
            return _Reset(attached, rest[0] if rest else "HEAD")
        if not rest:
            raise _Unresolved(f"`{argument}` names no branch")
        return _Reset(rest[0], rest[1] if len(rest) > 1 else "HEAD")
    return None


def _update_ref_reset(run: GitInvocation) -> _Reset | str | None:
    """The branch ``git update-ref`` overwrites, a ledger refusal, or None."""
    scanned = _ref_arguments(run)
    if scanned.stdin:
        raise _Unresolved("`update-ref --stdin` names its refs where this guard cannot read them")
    operands = scanned.operands
    if any(operand.startswith(LEDGER_PREFIX) for operand in operands):
        return _ledger_refusal()
    if scanned.delete or not operands:
        return None
    branch = literal_branch_of_ref(operands[0])
    if operands[0] != _HEAD and branch is None:
        return None
    if len(operands) < 2:
        raise _Unresolved("`update-ref` names no new value")
    if operands[0] == _HEAD:
        if scanned.no_deref:
            return None  # detaches HEAD and moves no branch: the detached-HEAD guard's to judge
        return _Reset(_HEAD, operands[1], _UPDATE_HEAD)
    return _Reset(branch or "", operands[1])


def _worktree_reset(run: GitInvocation) -> _Reset | None:
    """The reset ``git worktree add -B <branch> <path> [<rev>]`` makes, or None."""
    arguments = run.arguments
    if not arguments or arguments[0] != "add":
        return None
    rest = arguments[1:]
    branch: str | None = None
    words: list[str] = []
    skip_next = False
    ended = False
    for index, argument in enumerate(rest):
        if skip_next:
            skip_next = False
        elif ended or not argument.startswith("-"):
            words.append(argument)
        elif argument == _OPTIONS_END:
            ended = True
        elif argument.startswith("--"):
            if _long(_WORKTREE_ADD, argument) == "--reason" and "=" not in argument:
                skip_next = True
        else:
            # The first `b`/`B` in a cluster takes the rest of the word, or the next word.
            cluster = read_short_cluster(argument, _WORKTREE_VALUE_LETTERS)
            if not cluster.value_letter:
                continue
            if cluster.attached:
                value = cluster.attached
            elif index + 1 < len(rest):
                value = rest[index + 1]
                skip_next = True
            else:
                raise _Unresolved(f"`{argument}` names no branch")
            if cluster.value_letter == "B":
                branch = value
    if branch is None:
        return None
    return _Reset(branch, words[1] if len(words) > 1 else _HEAD)


def _fetch_words(run: GitInvocation) -> tuple[bool, list[str]]:
    """Whether ``git fetch`` / ``git pull`` was forced by an option, and its positional words."""
    pulling = run.subcommand == _PULL
    value_long = _PULL_VALUE_LONG if pulling else _FETCH_VALUE_LONG
    value_short = _PULL_VALUE_SHORT if pulling else _FETCH_VALUE_SHORT
    force = False
    words: list[str] = []
    skip_next = False
    ended = False
    for argument in run.arguments:
        if skip_next:
            skip_next = False
        elif ended or not argument.startswith("-"):
            words.append(argument)
        elif argument == _OPTIONS_END:
            ended = True
        elif argument.startswith("--"):
            option = _long(run.subcommand, argument)
            force = force or option == _FORCE_LONG
            skip_next = option in value_long and "=" not in argument
        elif argument in value_short:
            skip_next = True
        else:
            force = force or "f" in short_flag_letters(argument)
    return force, words


def _fetch_resets(run: GitInvocation) -> list[_Reset]:
    """The local branches a forced ``git fetch`` / ``git pull`` refspec would overwrite."""
    forced, words = _fetch_words(run)
    if len(words) < 2:
        return []
    # Only a local repository (`.`) has a source this guard can read; a named remote's new
    # tip is unknowable without the network, so a forced write into a branch is refused.
    local = words[0] == "."
    resets: list[_Reset] = []
    for refspec in words[1:]:
        source, separator, destination = refspec.partition(":")
        source = source.removeprefix("+")
        if not separator or not source or not destination:
            continue
        if not (forced or refspec.startswith("+")):
            continue
        branch = branch_of_ref(destination)
        if branch is None:
            continue
        if "*" in branch:
            raise _Unresolved("a forced wildcard refspec writes into local branches")
        resets.append(_Reset(destination, source if local else None, destination=True))
    return resets


def _symbolic_ref_reset(run: GitInvocation) -> _Reset | None:
    """The reset ``git symbolic-ref <ref> <target>`` makes, or None for a read or delete."""
    scanned = _ref_arguments(run)
    operands = scanned.operands
    if scanned.delete or len(operands) < 2:
        return None
    if operands[0] == _HEAD:
        return _Reset(_HEAD, operands[1], _SYMBOLIC_HEAD)
    branch = literal_branch_of_ref(operands[0])
    return None if branch is None else _Reset(branch, operands[1])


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


def _head_branch(directory: Path) -> str | None:
    """The branch HEAD is attached to, or None when HEAD is detached."""
    answer = run_git(directory, "symbolic-ref", "--quiet", _HEAD)
    if answer.returncode == _NOT_FOUND:
        return None
    if answer.returncode != 0:
        raise _Unresolved("HEAD could not be read")
    return answer.stdout.strip().removeprefix(_HEADS)


def _advice(branch: str) -> str:
    quoted = shlex.quote(branch)
    return (
        "Fast-forward it (`git merge --ff-only`), give the new work another branch name, "
        "or, if the branch is merged, retire it with "
        f"`{daemon_cli_command_for_docs('delete-branch', quoted)}`; unmerged work goes to a "
        f"reviewer with `{daemon_cli_command_for_docs('branch-reject', 'request', quoted)}`."
    )


def _judge(directory: Path, reset: _Reset) -> str | None:
    """Why ``reset`` is refused, or None when it creates the branch or fast-forwards it."""
    branch = reset.branch
    if reset.destination:
        try:
            resolved = destination_branch(directory, branch)
        except UnreadableRefError as exc:
            raise _Unresolved(str(exc)) from exc
        if resolved is None:
            return None
        branch = resolved
    old_ref = f"{_HEADS}{branch}"
    detached = False
    if reset.head_op:
        attached = _head_branch(directory)
        if attached is None:
            # `update-ref HEAD` on a detached HEAD is the detached-HEAD guard's to judge.
            if reset.head_op == _UPDATE_HEAD:
                return None
            detached = True
            old_ref = _HEAD
        elif reset.head_op == _SYMBOLIC_HEAD:
            return None  # the attached branch keeps its tip
        else:
            branch = attached
            old_ref = f"{_HEADS}{attached}"
    existing = run_git(directory, "rev-parse", "--verify", "--quiet", old_ref)
    if existing.returncode == _NOT_FOUND:
        return None
    if existing.returncode != 0:
        raise _Unresolved(f"branch `{branch}` could not be read")
    if reset.revision is None:
        raise _Unresolved(
            f"the remote tip a forced fetch would write into `{branch}` cannot be read "
            "without the network"
        )
    old = existing.stdout.strip()
    new = _commit(directory, reset.revision)
    contained = run_git(directory, "merge-base", "--is-ancestor", old, new)
    if contained.returncode == 0:
        return None
    if contained.returncode != _NOT_FOUND:
        raise _Unresolved(f"whether `{reset.revision}` holds `{branch}` could not be read")
    if detached:
        return (
            f"Not run: this moves HEAD off the detached HEAD ({old[:9]}) onto "
            f"`{reset.revision}` ({new[:9]}), which does not contain it. Commits only the "
            "detached HEAD holds would be left to the reflog. Give them a branch first "
            "(`git switch -c <name>`)."
        )
    return (
        f"Not run: this resets the existing branch `{branch}` ({old[:9]}) to "
        f"`{reset.revision}` ({new[:9]}), which does not contain it. Commits only the old tip "
        f"holds would be left to the reflog. {_advice(branch)}"
    )


def _resets_of(run: GitInvocation) -> list[_Reset] | str | None:
    """The ref moves ``run`` makes, a ledger refusal text, or None."""
    single: _Reset | str | None = None
    if run.subcommand == "branch":
        single = _branch_reset(run)
    elif run.subcommand in {"checkout", "switch"}:
        single = _create_reset(run)
    elif run.subcommand == "update-ref":
        single = _update_ref_reset(run)
    elif run.subcommand == "worktree":
        single = _worktree_reset(run)
    elif run.subcommand == "symbolic-ref":
        single = _symbolic_ref_reset(run)
    elif run.subcommand in {_FETCH, _PULL}:
        return _fetch_resets(run) or None
    if single is None or isinstance(single, str):
        return single
    return [single]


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
            directory = invocation_directory(run, cwd)
            refusal = next(
                (text for reset in found if (text := _judge(directory, reset)) is not None),
                None,
            )
        except _Unresolved as exc:
            return (
                f"Not run: this may reset a branch or rewrite a daemon ref and could not be "
                f"read ({exc}). Name the branch and a plain revision, or use a `hooks-daemon` "
                "command."
            )
        if refusal is not None:
            return refusal
    return None
