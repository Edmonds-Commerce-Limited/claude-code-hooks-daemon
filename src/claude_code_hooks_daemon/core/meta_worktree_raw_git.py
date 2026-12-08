"""Judge a raw ``git commit``/``merge``/``push`` run inside the plans meta worktree.

With ``plan_workflow.storage`` hybrid, the plans meta branch is committed and
pushed only through ``plans commit`` and ``plans push``, which run the plan QA
gates and keep the meta branch's history linear. A raw git command run where the
meta branch is checked out skips those gates.

:func:`meta_worktree_raw_git_denial` reads a Bash command and returns why it must
be denied, or None. A command whose directory cannot be placed statically is not
judged (it would otherwise deny every ``cd -``); ``tree`` storage is never judged.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import (
    git_output,
    is_meta_worktree,
    load_meta_worktree_spec,
)

logger = logging.getLogger(__name__)

#: The git subcommands that record or publish history on the checked-out branch.
RAW_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"commit", "merge", "push"})
_GIT_DIR_NAME: Final[str] = ".git"
#: The routes the denial names, in the wrapper path this install uses.
PLANS_COMMIT_COMMAND: Final[str] = daemon_cli_command_for_docs("plans", "commit")
PLANS_PUSH_COMMAND: Final[str] = daemon_cli_command_for_docs("plans", "push")


def _main_checkout(directory: Path) -> Path | None:
    """The main checkout of the repository ``directory`` is in, else None."""
    common = git_output(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is None or Path(common).name != _GIT_DIR_NAME:
        return None
    return Path(common).parent


def _runs_in_meta_worktree(run: GitInvocation, cwd: Path) -> bool:
    """Whether ``run`` executes in the plans meta worktree."""
    problem = placement_problem(run, cwd)
    if problem is not None:
        logger.debug("meta_worktree_raw_git: not placed: %s", problem)
        return False
    directory = invocation_directory(run, cwd)
    if not directory.is_dir():
        return False
    main = _main_checkout(directory)
    top = git_output(directory, "rev-parse", "--show-toplevel")
    if main is None or top is None:
        return False
    spec = load_meta_worktree_spec(main)
    if spec is None:
        return False
    # git reports real paths, so the configured path is compared in its real form.
    resolved = dataclasses.replace(spec, worktree=spec.worktree.resolve())
    branch = git_output(directory, "rev-parse", "--abbrev-ref", "HEAD")
    return is_meta_worktree(Path(top).resolve(), branch, resolved)


def meta_worktree_raw_git_denial(command: str, cwd: Path) -> str | None:
    """Why ``command`` must be denied for a raw git write in the meta worktree, else None."""
    for run in git_invocations(command):
        if run.subcommand in RAW_SUBCOMMANDS and _runs_in_meta_worktree(run, cwd):
            return (
                f"`git {run.subcommand}` here runs in the plans meta worktree, where plan "
                "history is recorded and published only through the plan gates. "
                f"Use `{PLANS_COMMIT_COMMAND}` to commit and "
                f"`{PLANS_PUSH_COMMAND}` to push or merge."
            )
    return None
