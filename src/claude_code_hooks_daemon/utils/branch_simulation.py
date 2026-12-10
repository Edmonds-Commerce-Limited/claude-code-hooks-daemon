"""The branch each git run of a command runs on, with earlier switches simulated.

Issue #629, review finding C1: a PreToolUse guard reads git state before the
command runs, so in ``git checkout main && git merge --ff-only topic`` it would
see ``topic`` checked out and judge the merge against the wrong branch. Each
run is instead judged on every branch it MAY run on, given the switches
(``checkout``/``switch``, and ``rebase <upstream> <branch>``) the same command
makes before it in the same repository.

A switch is CERTAIN for a later run when the switch itself runs whenever the
command reaches it (it does not follow ``||``) and every operator from it up to
the later run is ``&&``: the later run then happens only if the switch
succeeded. Otherwise the switch may or may not have taken effect, so both the
branch before it and the branch after it stay possible. A caller denying when
ANY possible branch is the default branch therefore fails closed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import (
    GitInvocation,
    invocation_moves,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_facts import landing_directories
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import current_branch
from claude_code_hooks_daemon.utils.squash_routes import executable_git_runs

#: One possible checked-out branch; None is a detached HEAD.
Branch = str | None

_CHECKOUT: Final[str] = "checkout"
_SWITCH: Final[str] = "switch"
_REBASE: Final[str] = "rebase"
_BRANCH: Final[str] = "branch"
_PREVIOUS: Final[str] = "-"
_END_OF_OPTIONS: Final[str] = "--"
_AND: Final[str] = "&&"
_OR: Final[str] = "||"
_HEADS_PREFIX: Final[str] = "refs/heads/"

#: Options whose next word is the branch the switch creates and checks out.
_CREATING: Final[dict[str, frozenset[str]]] = {
    _CHECKOUT: frozenset({"-b", "-B", "--orphan"}),
    _SWITCH: frozenset({"-c", "-C", "--create", "--force-create", "--orphan"}),
}
_DETACHING: Final[frozenset[str]] = frozenset({"-d", "--detach"})
#: Checkout options that make it act on paths, never on HEAD.
_CHECKOUT_PATH_MODES: Final[frozenset[str]] = frozenset({"-p", "--patch"})
#: Valued options other than the creating ones; their value is never the target.
_SWITCH_VALUED: Final[frozenset[str]] = frozenset({"--conflict", "--pathspec-from-file"})
#: Rebase options whose value is a separate word, never the upstream or branch.
_REBASE_VALUED: Final[frozenset[str]] = frozenset(
    {"--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec"}
)
_REBASE_SEQUENCE: Final[frozenset[str]] = frozenset(
    {"--continue", "--abort", "--quit", "--skip", "--edit-todo", "--show-current-patch"}
)
_REBASE_ROOT: Final[str] = "--root"
#: ``git branch`` options that do not create the named branch.
_BRANCH_NON_CREATING: Final[frozenset[str]] = frozenset(
    {"-d", "-D", "--delete", "-l", "--list", "-a", "-r", "--show-current", "-v", "-vv"}
)


@dataclass(frozen=True)
class RunSite:
    """One git run in one directory it may execute in, and the branches it may run on."""

    run: GitInvocation
    directory: Path
    branches: frozenset[Branch]
    #: The working-tree top level of the directory; None outside a repository.
    repo: str | None = None


@dataclass(frozen=True)
class _Switch:
    """Where a switch leaves HEAD: ``target``, or back to the previous branch."""

    target: Branch
    to_previous: bool = False


@dataclass(frozen=True)
class _State:
    current: frozenset[Branch]
    previous: frozenset[Branch]


def invocation_directories(run: GitInvocation, cwd: Path) -> tuple[Path, ...]:
    """Every directory ``run`` may execute in, starting from ``cwd``."""
    moves, optional = invocation_moves(run)
    return landing_directories(moves, optional, cwd) or (cwd,)


def positionals(arguments: Sequence[str], valued: frozenset[str]) -> list[str]:
    """The non-option words of ``arguments``, skipping the value of each ``valued`` option."""
    found: list[str] = []
    skip = False
    for argument in arguments:
        if skip:
            skip = False
            continue
        if argument in valued:
            skip = True
            continue
        if not argument.startswith("-") or argument == _PREVIOUS:
            found.append(argument)
    return found


def rebase_branch(run: GitInvocation) -> str | None:
    """The ``<branch>`` argument of a ``git rebase``, which it checks out first, or None."""
    if run.subcommand != _REBASE or any(arg in _REBASE_SEQUENCE for arg in run.arguments):
        return None
    words = positionals(run.arguments, _REBASE_VALUED)
    index = 0 if _REBASE_ROOT in run.arguments else 1
    return words[index] if len(words) > index else None


def _ref_exists(repo: Path, ref: str) -> bool:
    return run_git(repo, "show-ref", "--verify", "--quiet", ref).returncode == 0


def _guessed_remote_branch(repo: Path, name: str) -> bool:
    """Whether ``git checkout <name>`` would create ``name`` from exactly one remote."""
    listed = run_git(repo, "for-each-ref", "--format=%(refname)", f"refs/remotes/*/{name}")
    return listed.returncode == 0 and len(listed.stdout.split()) == 1


def _is_commit(repo: Path, rev: str) -> bool:
    result = run_git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return result.returncode == 0


def _creating_target(run: GitInvocation) -> str | None:
    creating = _CREATING.get(run.subcommand, frozenset())
    arguments = run.arguments
    for index, argument in enumerate(arguments[:-1]):
        if argument in creating:
            return arguments[index + 1]
    return None


def _switch_of(run: GitInvocation, repo: Path, created: set[str]) -> _Switch | None:
    """Where ``run`` moves HEAD in ``repo``, or None when it does not switch."""
    rebased = rebase_branch(run)
    if rebased is not None:
        return _Switch(rebased)
    if run.subcommand not in _CREATING:
        return None
    arguments = run.arguments
    created_name = _creating_target(run)
    if created_name is not None:
        return _Switch(created_name)
    if any(argument in _DETACHING for argument in arguments):
        return _Switch(None)
    if run.subcommand == _CHECKOUT and any(a in _CHECKOUT_PATH_MODES for a in arguments):
        return None
    before, separator, after = _split_at_end_of_options(arguments)
    if separator and after:
        return None
    words = positionals(before, _SWITCH_VALUED)
    if not words:
        return None
    name = words[0]
    if name == _PREVIOUS:
        return _Switch(None, to_previous=True)
    if run.subcommand == _SWITCH:
        return _Switch(name)
    if name in created or _ref_exists(repo, f"{_HEADS_PREFIX}{name}"):
        return _Switch(name)
    if _guessed_remote_branch(repo, name):
        return _Switch(name)
    return _Switch(None) if _is_commit(repo, name) else None


def _split_at_end_of_options(
    arguments: Sequence[str],
) -> tuple[Sequence[str], bool, Sequence[str]]:
    if _END_OF_OPTIONS not in arguments:
        return arguments, False, ()
    index = list(arguments).index(_END_OF_OPTIONS)
    return arguments[:index], True, arguments[index + 1 :]


def _created_branch(run: GitInvocation) -> str | None:
    """The branch a ``git branch <name>`` creates, or None."""
    if run.subcommand != _BRANCH or any(a in _BRANCH_NON_CREATING for a in run.arguments):
        return None
    words = positionals(run.arguments, frozenset())
    return words[0] if words else None


def _toplevel(directory: Path) -> str | None:
    result = run_git(directory, "rev-parse", "--show-toplevel")
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _previous_branch(directory: Path) -> Branch:
    result = run_git(directory, "rev-parse", "--symbolic-full-name", "@{-1}")
    name = result.stdout.strip()
    if result.returncode != 0 or not name.startswith(_HEADS_PREFIX):
        return None
    return name.removeprefix(_HEADS_PREFIX)


@dataclass(frozen=True)
class _Located:
    run: GitInvocation
    directory: Path
    repo: str | None
    only_directory: bool


def _certain(operators: dict[int, str], switch_at: int, run_at: int) -> bool:
    """Whether a switch at ``switch_at`` has surely taken effect when ``run_at`` runs."""
    if operators.get(switch_at, "") == _OR:
        return False
    return all(operators.get(index) == _AND for index in range(switch_at + 1, run_at + 1))


def _apply(state: _State, switch: _Switch, certain: bool) -> _State:
    current = state.previous if switch.to_previous else frozenset({switch.target})
    moved = _State(current=current, previous=state.current)
    if certain:
        return moved
    return _State(current=state.current | moved.current, previous=state.previous | moved.previous)


def run_sites(command: str, cwd: Path, judged: frozenset[str] | None = None) -> list[RunSite]:
    """Every executable git run of ``command`` in every directory it may run in.

    Each carries the branches it may run on, given the switches earlier in the
    command in the same repository (keyed by working-tree top level, so a
    ``git -C`` into another repository or worktree moves only that one).

    ``judged`` names the subcommands the caller reads; when the command runs
    none of them, no repository state is read and no site is returned. Reading
    a site's branches spawns git, so a caller that judges only some runs keeps
    every other Bash call off that cost (the per-call hot-path CPU budget).
    """
    runs = executable_git_runs(command)
    if not runs:
        return []
    if judged is not None and not any(run.subcommand in judged for run in runs):
        return []
    operators = {step.position: step.operator for step in simple_commands(command)}
    located: list[_Located] = []
    for run in runs:
        directories = invocation_directories(run, cwd)
        located.extend(
            _Located(run, directory, _toplevel(directory), len(directories) == 1)
            for directory in directories
        )
    sites: list[RunSite] = []
    for index, here in enumerate(located):
        state = _State(
            current=frozenset({current_branch(here.directory)}),
            previous=frozenset({_previous_branch(here.directory)}),
        )
        created: set[str] = set()
        for earlier in located[:index]:
            if earlier.repo != here.repo or earlier.run.position >= here.run.position:
                continue
            new_branch = _created_branch(earlier.run)
            if new_branch is not None:
                created.add(new_branch)
            switch = _switch_of(earlier.run, earlier.directory, created)
            if switch is None:
                continue
            if switch.target is not None:
                created.add(switch.target)
            certain = earlier.only_directory and _certain(
                operators, earlier.run.position, here.run.position
            )
            state = _apply(state, switch, certain)
        sites.append(
            RunSite(
                run=here.run,
                directory=here.directory,
                branches=state.current,
                repo=here.repo,
            )
        )
    return sites
