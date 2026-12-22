"""Where a ``git commit`` runs, judged against the project's own repository."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.git_commit_parsing import CommitReading
from claude_code_hooks_daemon.utils.git_facts import commit_directory
from claude_code_hooks_daemon.utils.git_repo import GitRepo

_ALTERNATE_LOCATION_ENV_PREFIXES: Final[tuple[str, ...]] = (
    "GIT_INDEX_FILE=",
    "GIT_DIR=",
    "GIT_WORK_TREE=",
    "GIT_COMMON_DIR=",
    "GIT_OBJECT_DIRECTORY=",
)
_CONFIG_FLAG: Final[str] = "-c"
_ALTERNATE_LOCATION_CONFIG_KEY: Final[str] = "core.worktree"
_ALTERNATE_LOCATION_FLAGS: Final[tuple[str, ...]] = ("--git-dir", "--work-tree")
_GIT_DIR_VARIABLE: Final[str] = "GIT_DIR"
_WORK_TREE_VARIABLE: Final[str] = "GIT_WORK_TREE"
_FLAG_VARIABLES: Final[Mapping[str, str]] = {
    "--git-dir": _GIT_DIR_VARIABLE,
    "--work-tree": _WORK_TREE_VARIABLE,
}
#: What makes a shell word more than the literal it is written as: a variable,
#: a command substitution (``$(``, a backtick) or a glob.
_SHELL_COMPUTED: Final[re.Pattern[str]] = re.compile(r"[$`*?\[]")
_CONFIG_ENV_FLAG: Final[str] = "--config-env"
_CONFIG_PARAMETERS: Final[str] = "GIT_CONFIG_PARAMETERS"
_CONFIG_KEY_PATTERN: Final[re.Pattern[str]] = re.compile(r"GIT_CONFIG_KEY_[0-9]+")
ALTERNATE_LOCATION_REPHRASE: Final[str] = (
    "Commit from the repository's own directory with its default index so the staged "
    "content can be checked, or review the staged content by hand."
)


def alternate_location_cause(alternate: str, verb: str) -> str:
    """The advisory cause for a commit naming ``alternate``, beside the judgement of its cwd."""
    return (
        f"this commit names an alternate git location ({alternate}), so the staged "
        f"content judged here may not be what the commit records and what it "
        f"records may be NOT {verb}"
    )


def _command_tokens(command: str) -> list[str]:
    """``command`` as shell words; the naive split when no correct tokenisation exists."""
    try:
        return linear_shlex.split(command)
    except ValueError:
        # The naive split reads an extra flag out of it, which flags MORE
        # commits rather than fewer.
        return command.split()


@dataclass(frozen=True)
class CommitLocation:
    """The git location a commit command spells out as literals.

    ``env`` holds it as the environment git would read (``GIT_DIR``,
    ``GIT_WORK_TREE``, ``GIT_INDEX_FILE``, ``GIT_COMMON_DIR``,
    ``GIT_OBJECT_DIRECTORY``), every path made absolute from the directory the
    commit runs in, which is what git does with a relative one. ``--git-dir``,
    ``--work-tree`` and ``-c core.worktree=`` set the same things as the
    variables do, so they are carried the same way. ``work_tree`` is where the
    files the commit records are read from, when the command says.

    Empty when the command names no location, or names one the guard cannot
    read: a value the shell computes, a relative one with no known directory, or
    a command whose own ``git add`` or second commit leaves the location unclear.
    """

    env: Mapping[str, str] = field(default_factory=dict)
    work_tree: Path | None = None


def scan_environment(
    location: CommitLocation, simulated: Mapping[str, str] | None
) -> dict[str, str] | None:
    """The environment a scan's git calls run in, or ``None`` for the default one.

    The index a same-command ``git add`` leaves wins over the location, though
    :func:`read_commit_location` never reports both.
    """
    merged = {**location.env, **(simulated or {})}
    return merged or None


def _is_literal(value: str) -> bool:
    """Whether the shell leaves ``value`` as written: no expansion, substitution or glob."""
    return bool(value) and not value.startswith("~") and not _SHELL_COMPUTED.search(value)


def _resolved(value: str, directory: Path | None) -> str | None:
    """``value`` as an absolute path from ``directory``, or ``None`` when that is unknown."""
    path = Path(value)
    if path.is_absolute():
        return os.path.normpath(path)
    if directory is None:
        return None
    return os.path.normpath(directory / path)


def _commit_directory_of(reading: CommitReading, cwd: str | Path, tokens: list[str]) -> Path | None:
    """Where the commit runs, ignoring the markers a location setting leaves in its moves.

    A ``GIT_*`` assignment or ``--git-dir``/``--work-tree`` makes the reading's
    moves unstatable, though the commit has not moved. Any unstatable move
    beyond those (``cd $X``) leaves the directory unknown.
    """
    moved = commit_directory(reading, cwd)
    if moved is not None:
        return moved
    unstatable = sum(1 for move in reading.moves if move is None)
    relocating = sum(
        1
        for token in tokens
        if token.startswith(_ALTERNATE_LOCATION_ENV_PREFIXES)
        or token.split("=", 1)[0] in _ALTERNATE_LOCATION_FLAGS
    )
    if unstatable > relocating:
        return None
    return commit_directory(
        replace(reading, moves=tuple(move for move in reading.moves if move is not None)), cwd
    )


def _literal_settings(tokens: list[str]) -> dict[str, str] | None:
    """The location variables ``tokens`` set, weakest source first; ``None`` if any is computed."""
    config: dict[str, str] = {}
    variables: dict[str, str] = {}
    options: dict[str, str] = {}
    for position, token in enumerate(tokens):
        name, separator, value = token.partition("=")
        following = tokens[position + 1] if position + 1 < len(tokens) else ""
        if separator and f"{name}=" in _ALTERNATE_LOCATION_ENV_PREFIXES:
            target = variables
            setting = name
        elif name in _ALTERNATE_LOCATION_FLAGS:
            target = options
            setting = _FLAG_VARIABLES[name]
            value = value if separator else following
        elif token == _CONFIG_FLAG and following.lower().startswith(
            f"{_ALTERNATE_LOCATION_CONFIG_KEY}="
        ):
            target = config
            setting = _WORK_TREE_VARIABLE
            value = following.partition("=")[2]
        else:
            continue
        if not _is_literal(value):
            return None
        target[setting] = value
    return {**config, **variables, **options}


def read_commit_location(
    command: str, reading: CommitReading, cwd: str | Path | None
) -> CommitLocation:
    """The location ``command`` names by literals, resolved as git resolves it.

    Relative values are read from the directory the commit runs in (``cwd``
    after any ``cd``/``-C``). An empty :class:`CommitLocation` is the answer
    when there is nothing to honour or when it cannot be read; the caller then
    judges the commit from where it runs and says so with an advisory.
    """
    tokens = _command_tokens(command)
    if reading.stagings or len(reading.runs) > 1:
        return CommitLocation()
    settings = _literal_settings(tokens)
    if not settings:
        return CommitLocation()
    directory = _commit_directory_of(reading, cwd, tokens) if cwd else None
    env: dict[str, str] = {}
    for variable, value in settings.items():
        resolved = _resolved(value, directory)
        if resolved is None:
            return CommitLocation()
        env[variable] = resolved
    work_tree = env.get(_WORK_TREE_VARIABLE)
    if work_tree is None and _GIT_DIR_VARIABLE in env and directory is not None:
        work_tree = str(directory)
    return CommitLocation(env=env, work_tree=Path(work_tree) if work_tree else None)


def _names_work_tree_config(token: str, following: str | None) -> str | None:
    """The name of the setting ``token`` uses to set ``core.worktree`` another way, else ``None``.

    These forms read their value from the environment or from variables this
    guard cannot see, so they are only ever an advisory.
    """
    key = f"{_ALTERNATE_LOCATION_CONFIG_KEY}="
    lowered = token.lower()
    if lowered.startswith(f"{_CONFIG_ENV_FLAG}=") and lowered.removeprefix(
        f"{_CONFIG_ENV_FLAG}="
    ).startswith(key):
        return _CONFIG_ENV_FLAG
    if token == _CONFIG_ENV_FLAG and following is not None and following.lower().startswith(key):
        return _CONFIG_ENV_FLAG
    name, _, value = token.partition("=")
    if _CONFIG_KEY_PATTERN.fullmatch(name) and value.lower() == _ALTERNATE_LOCATION_CONFIG_KEY:
        return name
    if name == _CONFIG_PARAMETERS and _ALTERNATE_LOCATION_CONFIG_KEY in value.lower():
        return name
    return None


def alternate_git_location(command: str) -> str | None:
    """The first token of ``command`` that points git at another index or repository.

    ``GIT_INDEX_FILE``, ``GIT_DIR``, ``GIT_WORK_TREE``, ``--git-dir`` and
    ``--work-tree`` change what a commit records without moving the shell, and
    so do ``-c core.worktree=...``, ``--config-env=core.worktree=...``,
    ``GIT_CONFIG_KEY_n=core.worktree``, ``GIT_CONFIG_PARAMETERS``,
    ``GIT_COMMON_DIR`` and ``GIT_OBJECT_DIRECTORY``, so a check of the working
    directory's own index may judge a tree the commit does not record. The
    caller judges it anyway and adds an advisory saying so. ``None`` when
    there is none.

    Only this command line is read: a variable exported in an EARLIER shell
    call is not on it, so it cannot be seen here.
    """
    tokens = _command_tokens(command)
    for position, token in enumerate(tokens):
        name = token.split("=", 1)[0]
        if token.startswith(_ALTERNATE_LOCATION_ENV_PREFIXES) or name in _ALTERNATE_LOCATION_FLAGS:
            return name
        following = tokens[position + 1] if position + 1 < len(tokens) else None
        if (
            token == _CONFIG_FLAG
            and following is not None
            and following.lower().startswith(f"{_ALTERNATE_LOCATION_CONFIG_KEY}=")
        ):
            return _ALTERNATE_LOCATION_CONFIG_KEY
        named = _names_work_tree_config(token, following)
        if named is not None:
            return named
    return None


def commit_runs_in_foreign_repo(
    reading: CommitReading, cwd: str | Path | None, project_root: Path
) -> bool:
    """True when the commit runs in a repository other than the project's.

    Ledger 00474 N300/N305: a nested worktree or another checkout owns its own
    index. Where the commit runs is the hook's ``cwd`` after any ``cd``/``-C``
    move before it; a move this reading cannot state is judged against this
    project. A ``cd`` that may not have taken effect leaves two places the
    commit could run, and it stands down only when BOTH are another repository.
    """
    if not cwd:
        return False
    moved = commit_directory(reading, cwd)
    places = [moved if moved is not None else Path(cwd)]
    if not reading.moves_certain:
        places.append(Path(cwd))
    for place in places:
        repo = GitRepo.resolve_for(place)
        if repo is None or repo.root == project_root:
            return False
    return True
