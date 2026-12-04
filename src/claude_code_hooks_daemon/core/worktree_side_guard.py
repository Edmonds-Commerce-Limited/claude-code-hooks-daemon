"""Judge ``git worktree prune`` and ``git worktree remove`` against the other side's records.

One checkout can be shared by a container and its host (see
:mod:`~claude_code_hooks_daemon.core.worktree_side`). Git marks the other side's live
worktrees ``prunable``, so a bare ``git worktree prune`` run from this side deletes their
registrations, and ``git worktree remove`` of one deletes the directory they live in.

:func:`worktree_side_denial` reads a Bash command and returns why it must be denied, or
None. A command whose repository, records or sides cannot be established is denied too:
this guard never allows what it could not check.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    WorktreeSide,
    classify_worktrees,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import git_deadline

logger = logging.getLogger(__name__)

#: The command the denial names as the safe route for a prune, in the wrapper path
#: this install uses (self-install and client installs differ).
SAFE_PRUNE_COMMAND: Final[str] = daemon_cli_command_for_docs("worktree-prune")

_WORKTREE: Final[str] = "worktree"
_PRUNE: Final[str] = "prune"
_REMOVE: Final[str] = "remove"
_DRY_RUN_LONG: Final[str] = "--dry-run"
_DRY_RUN_LETTER: Final[str] = "n"
_LONG_PREFIX: Final[str] = "--"
_DASH: Final[str] = "-"
#: Sides whose records the other side may own, so this side must neither prune nor remove them.
_OTHER_SIDE: Final[frozenset[WorktreeSide]] = frozenset(
    {WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE}
)


def _worktree_runs(command: str, subcommand: str) -> list[GitInvocation]:
    return [
        run
        for run in git_invocations(command)
        if run.subcommand == _WORKTREE and run.arguments[:1] == (subcommand,)
    ]


def names_worktree_prune_or_remove(command: str) -> bool:
    """Whether ``command`` runs ``git worktree prune`` or ``git worktree remove``."""
    return bool(_worktree_runs(command, _PRUNE) or _worktree_runs(command, _REMOVE))


def _is_dry_run(run: GitInvocation) -> bool:
    """Whether the prune only reports (``-n``, ``--dry-run``, or a short cluster holding ``n``)."""
    return any(
        argument == _DRY_RUN_LONG
        or (
            argument.startswith(_DASH)
            and not argument.startswith(_LONG_PREFIX)
            and _DRY_RUN_LETTER in argument[1:]
        )
        for argument in run.arguments[1:]
    )


def _removal_paths(run: GitInvocation) -> list[str]:
    """The operands of a ``worktree remove`` (after ``--`` everything is one)."""
    paths: list[str] = []
    options_ended = False
    for argument in run.arguments[1:]:
        if options_ended or not argument.startswith(_DASH):
            paths.append(argument)
        elif argument == _LONG_PREFIX:
            options_ended = True
    return paths


def _describe(item: ClassifiedWorktree) -> str:
    return f"`{item.record.path}` ({item.side.value})"


def _names_record(item: ClassifiedWorktree, operand: str, directory: Path) -> bool:
    """Whether ``git worktree remove <operand>`` would pick ``item``.

    Git resolves the operand against the directory it runs in (``..`` and a trailing slash
    included) and compares real paths, so the operand is compared normalised and resolved
    against the record's path and the local form of a foreign-side record. Git also takes a
    trailing part of one recorded path (``wt-foreign`` for ``/root/wts/wt-foreign``).
    """
    wanted = _resolved_forms(directory / Path(operand).expanduser())
    for known in (item.record.path, item.local_path):
        if known is not None and wanted & _resolved_forms(known):
            return True
    tail = os.path.normpath(operand).strip("/")
    return (
        bool(tail)
        and not Path(operand).is_absolute()
        and not tail.startswith("..")
        and str(item.record.path).endswith(f"/{tail}")
    )


def _resolved_forms(path: Path) -> frozenset[str]:
    """``path`` normalised, and with every existing part resolved (a missing tail is kept)."""
    return frozenset({os.path.normpath(path), os.path.realpath(path)})


def missing_registered_record(directory: Path, operand: str) -> ClassifiedWorktree | None:
    """The registered worktree ``operand`` names whose directory is gone and no side vouches for.

    Such a record (``unverifiable``, or ``truly-gone``) holds no file, so removing it by
    name may be allowed; its admin entry still holds a HEAD, which the caller must prove
    is held (``record.head``). None when nothing matches.

    Raises:
        RuntimeError: If the records cannot be classified within
            :attr:`Timeout.GIT_WORKTREE_SIDE_GUARD`.
        OSError: If the records cannot be read.
    """
    with git_deadline(time.monotonic() + Timeout.GIT_WORKTREE_SIDE_GUARD):
        items = classify_worktrees(directory)
    return next(
        (
            item
            for item in items
            if item.side in (WorktreeSide.UNVERIFIABLE, WorktreeSide.TRULY_GONE)
            and _names_record(item, operand, directory)
        ),
        None,
    )


def unverified_denial(why: str) -> str:
    """The denial for a command whose worktree records could not be verified."""
    return (
        f"The worktree records could not be verified ({why}), so this command is denied: a "
        "record the other side of a shared checkout owns looks missing from here, and this "
        "command would delete it. Run it from the side that created the worktree, or use "
        f"`{SAFE_PRUNE_COMMAND}` for a prune."
    )


def _prune_problem(items: tuple[ClassifiedWorktree, ...]) -> str | None:
    open_records = [item for item in items if item.side in _OTHER_SIDE and not item.record.locked]
    if not open_records:
        return None
    listed = ", ".join(_describe(item) for item in open_records)
    message = (
        f"`git worktree prune` here would delete the registration of {listed}: each may be live "
        "on the other side of this shared checkout, and prune has no per-path form to spare it. "
        f"Run `{SAFE_PRUNE_COMMAND}` instead: it locks those records for the length of the "
        "prune, prunes the rest, and unlocks them. `git worktree prune --dry-run` is allowed."
    )
    unverifiable = [item for item in open_records if item.side is WorktreeSide.UNVERIFIABLE]
    if unverifiable:
        routes = "; ".join(
            f"if you know {item.record.path} is gone on every side, "
            f"`git worktree remove {item.record.path}`"
            for item in unverifiable
        )
        message += (
            " A record no side can vouch for stays registered until it is named: " + routes + "."
        )
    return message


def _remove_problem(
    items: tuple[ClassifiedWorktree, ...], operands: list[str], directory: Path
) -> str | None:
    # Naming one `unverifiable` record is a deliberate choice, and the only route that clears
    # it (a prune spares it), so only a `foreign-side` record is denied.
    named = [
        item
        for item in items
        if item.side is WorktreeSide.FOREIGN_SIDE
        and any(_names_record(item, operand, directory) for operand in operands)
    ]
    if not named:
        return None
    listed = ", ".join(_describe(item) for item in named)
    return (
        f"`git worktree remove` here would delete {listed}, which is live on the other side "
        "of this shared checkout. Judge it from the other side (the side whose path it is) and "
        "remove it there; do not remove it from here."
    )


def worktree_side_denial(command: str, cwd: Path) -> str | None:
    """Why ``command`` must be denied for the other side's worktree records, else None.

    Judges every ``git worktree prune`` (except a dry run) and ``git worktree remove`` in
    ``command``, each in the repository it runs in (``cd``, ``git -C``). A repository that
    cannot be placed or classified within :attr:`Timeout.GIT_WORKTREE_SIDE_GUARD` is denied.
    """
    runs = [run for run in _worktree_runs(command, _PRUNE) if not _is_dry_run(run)]
    runs += _worktree_runs(command, _REMOVE)
    if not runs:
        return None
    classified: dict[Path, tuple[ClassifiedWorktree, ...]] = {}
    with git_deadline(time.monotonic() + Timeout.GIT_WORKTREE_SIDE_GUARD):
        for run in runs:
            problem = placement_problem(run, cwd)
            if problem is not None:
                return unverified_denial(problem)
            directory = invocation_directory(run, cwd)
            if directory not in classified:
                try:
                    classified[directory] = classify_worktrees(directory)
                except (RuntimeError, OSError) as exc:
                    logger.warning("worktree_side_guard: %s not classified: %s", directory, exc)
                    return unverified_denial(f"{directory}: {exc}")
            items = classified[directory]
            if run.arguments[0] == _PRUNE:
                denial = _prune_problem(items)
            else:
                denial = _remove_problem(items, _removal_paths(run), directory)
            if denial is not None:
                return denial
    return None
