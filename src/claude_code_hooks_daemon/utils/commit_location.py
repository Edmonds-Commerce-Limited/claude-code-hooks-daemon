"""Where a ``git commit`` runs, judged against the project's own repository."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import CommitReading
from claude_code_hooks_daemon.utils.git_facts import commit_directory
from claude_code_hooks_daemon.utils.git_repo import (
    GitRepo,
    enclosing_checkout,
    is_worktree_of_repo,
)
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

_LOG = logging.getLogger(__name__)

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
    try:
        tokens = linear_shlex.split(command)
    except ValueError as exc:
        # No correct tokenisation exists; the naive split reads an extra flag
        # out of it, which flags MORE commits rather than fewer.
        log_and_continue(_LOG, exc, reason="commit command does not tokenise; naive split used")
        tokens = command.split()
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
    home = enclosing_checkout(project_root)
    return home not in _checkouts(reading, cwd, home)


def commit_checkout(
    reading: CommitReading, cwd: str | Path | None, project_root: Path
) -> Path | None:
    """The project's folder in the checkout the commit records, or None for a foreign one.

    ``project_root`` itself, or its place in the linked worktree of the project the commit
    runs in (GitHub #1088). A commit that may run in either is judged against ``project_root``.
    Another repository is None: this project's rules are not its rules.
    """
    home = enclosing_checkout(project_root)
    roots = _checkouts(reading, cwd, home)
    if home in roots:
        return project_root
    within = path_relative_to(project_root, home)
    return next((root / within for root in roots if is_worktree_of_repo(root, home)), None)


def _checkouts(reading: CommitReading, cwd: str | Path | None, home: Path) -> tuple[Path, ...]:
    """The root of each checkout the commit could run in; ``home`` for an unknown one."""
    if not cwd:
        return (home,)
    moved = commit_directory(reading, cwd)
    places = [moved if moved is not None else Path(cwd)]
    if not reading.moves_certain:
        places.append(Path(cwd))
    repos = [GitRepo.resolve_for(place) for place in places]
    return tuple(home if repo is None else repo.root for repo in repos)
