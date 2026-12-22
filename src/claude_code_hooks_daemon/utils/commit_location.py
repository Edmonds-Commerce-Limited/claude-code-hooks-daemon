"""Where a ``git commit`` runs, judged against the project's own repository."""

from __future__ import annotations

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
ALTERNATE_LOCATION_REPHRASE: Final[str] = (
    "Commit from the repository's own directory with its default index so the staged "
    "content can be checked, or review the staged content by hand."
)


def alternate_location_cause(alternate: str, verb: str) -> str:
    """Why a commit naming ``alternate`` was not judged, for an unknown-verdict advisory."""
    return (
        f"this commit names an alternate git location ({alternate}) that "
        f"this guard does not follow, so its staged content was NOT {verb}"
    )


def alternate_git_location(command: str) -> str | None:
    """The first token of ``command`` that points git at another index or repository.

    ``GIT_INDEX_FILE``, ``GIT_DIR``, ``GIT_WORK_TREE``, ``--git-dir`` and
    ``--work-tree`` change what a commit records without moving the shell, and
    so do ``-c core.worktree=...``, ``GIT_COMMON_DIR`` and
    ``GIT_OBJECT_DIRECTORY``, so a check of the working directory's own index
    would judge the wrong tree. The caller says so instead of checking it.
    ``None`` when there is none.

    Only this command line is read: a variable exported in an EARLIER shell
    call is not on it, so it cannot be seen here.
    """
    try:
        tokens = linear_shlex.split(command)
    except ValueError:
        # No correct tokenisation exists; the naive split reads an extra flag
        # out of it, which flags MORE commits rather than fewer.
        tokens = command.split()
    for position, token in enumerate(tokens):
        name = token.split("=", 1)[0]
        if token.startswith(_ALTERNATE_LOCATION_ENV_PREFIXES) or name in _ALTERNATE_LOCATION_FLAGS:
            return name
        if (
            token == _CONFIG_FLAG
            and position + 1 < len(tokens)
            and tokens[position + 1].lower().startswith(f"{_ALTERNATE_LOCATION_CONFIG_KEY}=")
        ):
            return _ALTERNATE_LOCATION_CONFIG_KEY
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
