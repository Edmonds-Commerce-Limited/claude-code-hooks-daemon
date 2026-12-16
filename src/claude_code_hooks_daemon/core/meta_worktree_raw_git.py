"""Judge a raw history-writing ``git`` run against the plans meta branch.

With ``plan_workflow.storage`` hybrid, the plans meta branch is committed and
pushed only through ``plans commit`` and ``plans push``, which run the plan QA
gates and keep the meta branch's history linear. A raw git command run where the
meta branch is checked out, or a raw ``git push`` naming it from any checkout,
skips those gates.

:func:`meta_worktree_raw_git_denial` reads a Bash command and returns why it must
be denied, or None. A command whose directory cannot be placed statically is not
judged (it would otherwise deny every ``cd -``). ``tree`` storage is never judged,
and is decided from disk alone: no git subprocess is spawned for it.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.ref_names import branch_of_ref
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import (
    MetaWorktreeSpec,
    git_output,
    is_meta_worktree,
    meta_spec_for_checkout,
)

logger = logging.getLogger(__name__)

#: The git subcommands that record or publish history on the checked-out branch.
RAW_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"commit", "merge", "push", "cherry-pick", "am", "rebase", "reset", "revert", "pull"}
)
_GIT_DIR_NAME: Final[str] = ".git"
#: The routes the denial names, in the wrapper path this install uses.
PLANS_COMMIT_COMMAND: Final[str] = daemon_cli_command_for_docs("plans", "commit")
PLANS_PUSH_COMMAND: Final[str] = daemon_cli_command_for_docs("plans", "push")


def _checkout_root(directory: Path) -> Path | None:
    """The nearest ancestor of ``directory`` holding a ``.git`` entry, by path reads only."""
    for candidate in (directory, *directory.parents):
        if (candidate / _GIT_DIR_NAME).exists():
            return candidate
    return None


def _spec_for_directory(directory: Path) -> MetaWorktreeSpec | None:
    """The meta worktree spec of the repository ``directory`` is in, else None.

    Decided from disk alone (the common git directory, then the config), so the
    ``tree`` storage default pays no git subprocess.
    """
    root = _checkout_root(directory)
    return None if root is None else meta_spec_for_checkout(root)


def _is_meta_worktree_checkout(directory: Path, spec: MetaWorktreeSpec) -> bool:
    """Whether ``directory`` is in the plans meta worktree (the only git-spawning step)."""
    top = git_output(directory, "rev-parse", "--show-toplevel")
    if top is None:
        return False
    # git reports real paths, so the configured path is compared in its real form.
    resolved = dataclasses.replace(spec, worktree=spec.worktree.resolve())
    branch = git_output(directory, "rev-parse", "--abbrev-ref", "HEAD")
    return is_meta_worktree(Path(top).resolve(), branch, resolved)


def _refspec_destination(refspec: str) -> str:
    """The ref a push refspec writes to: its branch name when it names one, else the ref."""
    destination = refspec.lstrip("+").rsplit(":", 1)[-1]
    return branch_of_ref(destination) or destination


def _push_names_branch(run: GitInvocation, branch: str) -> bool:
    """Whether ``run`` is a ``git push`` with a refspec whose destination is ``branch``.

    The first positional word is the remote, so a bare ``git push plans`` (a remote
    called ``plans``) is not a refspec.
    """
    positionals = [word for word in run.arguments if not word.startswith("-")]
    return any(_refspec_destination(spec) == branch for spec in positionals[1:])


def _denial_for(run: GitInvocation, cwd: Path) -> str | None:
    """Why ``run`` must be denied, else None."""
    if run.subcommand not in RAW_SUBCOMMANDS:
        return None
    problem = placement_problem(run, cwd)
    if problem is not None:
        logger.debug("meta_worktree_raw_git: not placed: %s", problem)
        return None
    directory = invocation_directory(run, cwd)
    if not directory.is_dir():
        return None
    spec = _spec_for_directory(directory)
    if spec is None:
        return None
    if _is_meta_worktree_checkout(directory, spec):
        return (
            f"`git {run.subcommand}` here runs in the plans meta worktree, where plan "
            "history is recorded and published only through the plan gates. "
            f"Use `{PLANS_COMMIT_COMMAND}` to commit and "
            f"`{PLANS_PUSH_COMMAND}` to push or merge."
        )
    if run.subcommand == "push" and _push_names_branch(run, spec.branch):
        return (
            "`git push` names the plans meta branch, which is published only "
            f"through the plan gates. Use `{PLANS_PUSH_COMMAND}`."
        )
    return None


def meta_worktree_raw_git_denial(command: str, cwd: Path) -> str | None:
    """Why ``command`` must be denied for a raw git write to the meta branch, else None."""
    for run in git_invocations(command):
        denial = _denial_for(run, cwd)
        if denial is not None:
            return denial
    return None
