"""The index a command's own ``git add`` leaves, read without running the add.

Ledger 00474 N246 (and 00466 N61): ``git add leak.txt && git commit -m x`` records
``leak.txt``, but a commit gate runs BEFORE the command, so the index it reads
does not hold the file yet. :func:`simulated_staging` runs each ``git add`` that
comes before the commit against a COPY of the index, with new blobs written to
a scratch object directory, and hands back the environment that points git at
them. A gate that asks git with that environment judges the tree the commit
will record. The real index, object store and working tree are never written.

``git update-index`` and ``git apply --cached``/``--index`` are run against the
same copy, as the real commands would run. Both are atomic: a run that fails
leaves the copy as it was, so a failure that git would share (a path that does
not exist, a patch that does not apply) stages nothing, as for ``git add``. An
``apply`` is run only when its patch file exists where the command runs and the
command does not itself write a file of that name; otherwise (a patch an earlier
step writes or overwrites, stdin) it is treated like an unreadable add, and
all its patches go to one ``git apply`` as in git. ``update-index --index-info``
reads its entries from stdin: fed by a pipe, a redirect or a heredoc they are
unreadable (every change), and otherwise it stages nothing.

An add whose scope cannot be read (a pathspec the shell builds, an interactive
or file-driven option, a directory the command reaches by a move this reading
cannot state) is applied as ``git add -A --ignore-errors``: every working-tree
change git can stage, never less than the add could stage.

When even that cannot finish (git timed out, or failed outright) the copy is
NOT the index the commit will record, and a gate must not judge it as if it
were: :func:`simulated_staging` raises :class:`SimulationIncompleteError`, whose
message tells the user to run ``git add`` as its own call.

The add runs the repository's own configured clean filters and ``core.fsmonitor``
hook, as the real add does moments later; that is the owner's own configuration.
It runs with ``core.splitIndex=false`` so it never writes a ``sharedindex.*``
file into the real ``.git``.
"""

import logging
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import (
    ADD_TOKEN,
    APPLY_TOKEN,
    UPDATE_INDEX_TOKEN,
    CommitReading,
    StagingRun,
    is_shell_resolved,
)
from claude_code_hooks_daemon.utils.git_facts import landing_directories
from claude_code_hooks_daemon.utils.git_repo import enclosing_checkout, run_git

logger = logging.getLogger(__name__)

_ADD: Final[str] = "add"
_ADD_EVERYTHING: Final[tuple[str, ...]] = ("-A", "--ignore-errors")
_ADD_TRACKED: Final[tuple[str, ...]] = ("-u",)
_NO_SPLIT_INDEX: Final[tuple[str, ...]] = ("-c", "core.splitIndex=false")

#: ``git add --ignore-errors`` stages what it can and exits 1 for what it could
#: not (an embedded repository with no commit); any other non-zero status means
#: it did not run to the end.
_PARTIAL_ADD_EXIT: Final[int] = 1

#: How to get a commit the simulation could not read checked after all: the
#: gate's advisory carries it beside the cause (Plan 00478).
INCOMPLETE_SIMULATION_REPHRASE: Final[str] = (
    "Stage with `git add` as its own call, then commit as a separate command, "
    "so the gate reads the real index."
)

INCOMPLETE_SIMULATION_REASON: Final[str] = (
    "The `git add` in this command could not be simulated completely ({why}), so "
    "the commit gate cannot tell what the commit would record. Run `git add` as "
    "its own call first, then run `git commit` as a separate command: the gate "
    "then reads the real index."
)
_END_OF_OPTIONS: Final[str] = "--"
_SCRATCH_PREFIX: Final[str] = "echd-staging-"
_INDEX_NAME: Final[str] = "index"
_OBJECTS_NAME: Final[str] = "objects"

_INDEX_FILE_VAR: Final[str] = "GIT_INDEX_FILE"
_OBJECT_DIRECTORY_VAR: Final[str] = "GIT_OBJECT_DIRECTORY"
_ALTERNATE_OBJECTS_VAR: Final[str] = "GIT_ALTERNATE_OBJECT_DIRECTORIES"

#: ``git add`` flags that change WHAT is staged or only report; every other
#: option (``-p``, ``--chmod``, ``--pathspec-from-file``, ...) is one this reading
#: cannot follow.
_SHORT_FLAG_LETTERS: Final[frozenset[str]] = frozenset("fAuNvn")
_LONG_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--force",
        "--all",
        "--no-all",
        "--update",
        "--intent-to-add",
        "--verbose",
        "--dry-run",
        "--ignore-removal",
        "--no-ignore-removal",
        "--renormalize",
        "--ignore-errors",
    }
)

#: ``git update-index`` options that are safe to run against the scratch index:
#: those that put a named path in or take it out, set a mode or a bit, or only
#: refresh. ``--split-index``, ``--untracked-cache``, ``--fsmonitor``,
#: ``--index-version`` and ``--stdin`` write shared state or read input this
#: reading cannot see, so they are unreadable.
_UPDATE_INDEX_SHORT_LETTERS: Final[frozenset[str]] = frozenset("q")
_UPDATE_INDEX_LONG_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--add",
        "--remove",
        "--force-remove",
        "--replace",
        "--verbose",
        "--chmod=+x",
        "--chmod=-x",
        "--refresh",
        "--really-refresh",
        "--assume-unchanged",
        "--no-assume-unchanged",
        "--skip-worktree",
        "--no-skip-worktree",
        "--ignore-missing",
        "--unmerged",
        "--ignore-submodules",
        "--info-only",
        "--cacheinfo",
        "--index-info",
    }
)
_INDEX_INFO_FLAG: Final[str] = "--index-info"

#: ``git apply`` options that leave the patch's meaning alone; ``-p<n>``, ``-C``,
#: ``--directory``, ``--include`` and ``--exclude`` change the paths, so are unreadable.
_APPLY_TO_INDEX_FLAGS: Final[frozenset[str]] = frozenset({"--cached", "--index"})
_APPLY_SHORT_LETTERS: Final[str] = "v"
_APPLY_LONG_FLAGS: Final[frozenset[str]] = frozenset({*_APPLY_TO_INDEX_FLAGS, "--verbose"})
_STDIN_OPERAND: Final[str] = "-"

#: What git says when an add stages NOTHING because of the paths it was given,
#: rather than because git could not run: the real add fails the same way.
_NOTHING_STAGED_MESSAGES: Final[tuple[str, ...]] = (
    "did not match any files",
    "ignored by one of your .gitignore files",
)

#: The same for ``git update-index``, which is atomic: a path that does not exist
#: leaves the index as it was.
_UPDATE_INDEX_NOTHING_STAGED_MESSAGES: Final[tuple[str, ...]] = (
    "does not exist and --remove not passed",
    "Unable to process path",
    "cannot add to the index",
    "git update-index: --cacheinfo cannot add",
    "is not a valid object",
    "invalid object",
    # ``--refresh`` without ``-q`` in a dirty tree lists the files it could not
    # refresh and exits 1; it changes no entry's content.
    "needs update",
    "needs merge",
)


class SimulationIncompleteError(Exception):
    """The copy of the index is not what the command's staging run would leave.

    The message is the reason to give the user; a gate warns with it.
    """


@contextmanager
def simulated_staging(
    reading: CommitReading,
    cwd: str | Path | None,
    repo_root: Path,
    *,
    include_tracked_changes: bool = False,
) -> Iterator[dict[str, str] | None]:
    """Yield the environment of the index ``reading``'s ``git add`` runs leave, else ``None``.

    ``None`` when no staging run (add, update-index, apply) comes before the commit, or git could not set
    the copy up; the caller then reads the real index, as it always did. The
    scratch copy is removed when the block ends.

    ``include_tracked_changes`` also simulates the ``git add -u`` that a
    ``git commit -a``/``--all`` performs, so the copy holds what that commit
    records: every modified or deleted tracked file, and no untracked one.
    Off by default, because most callers judge the index as it stands.

    Raises:
        SimulationIncompleteError: If an add could not be applied to the copy,
            so the copy is not the index the commit will record.
    """
    commits_tracked = include_tracked_changes and reading.commits_all
    if not reading.stagings and not commits_tracked:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix=_SCRATCH_PREFIX, ignore_cleanup_errors=True) as scratch:
        env = _scratch_environment(repo_root, Path(scratch))
        if env is not None:
            for staging in reading.stagings:
                _apply(staging, cwd, repo_root, env)
            if commits_tracked:
                _add_tracked_changes(repo_root, env)
        yield env


def _git_path(repo_root: Path, name: str) -> Path | None:
    """Where git keeps ``name`` for the repository at ``repo_root``."""
    result = run_git(repo_root, "rev-parse", "--git-path", name)
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return repo_root / result.stdout.strip()


def _scratch_environment(repo_root: Path, scratch: Path) -> dict[str, str] | None:
    """The environment of a copy of ``repo_root``'s index in ``scratch``, or ``None``."""
    index = _git_path(repo_root, _INDEX_NAME)
    objects = _git_path(repo_root, _OBJECTS_NAME)
    if index is None or objects is None:
        logger.warning("staging simulation: git could not name the index of %s", repo_root)
        return None
    copied = scratch / _INDEX_NAME
    if index.is_file():
        # copy2, not copyfile: git decides whether a file edited within the
        # index's own timestamp tick is modified by comparing entries with the
        # index file's mtime, and a copy stamped "now" hides such an edit.
        shutil.copy2(index, copied)
    written = scratch / _OBJECTS_NAME
    written.mkdir()
    alternates = [str(objects), *filter(None, [os.environ.get(_ALTERNATE_OBJECTS_VAR)])]
    return {
        _INDEX_FILE_VAR: str(copied),
        _OBJECT_DIRECTORY_VAR: str(written),
        _ALTERNATE_OBJECTS_VAR: os.pathsep.join(alternates),
    }


def _apply(
    staging: StagingRun, cwd: str | Path | None, repo_root: Path, env: Mapping[str, str]
) -> None:
    """Run ``staging`` against the scratch index, in every directory it may run in."""
    if staging.subcommand == APPLY_TOKEN and not _APPLY_TO_INDEX_FLAGS.intersection(
        staging.arguments
    ):
        return  # without --cached/--index git apply only edits the working tree
    flags = {
        ADD_TOKEN: (_SHORT_FLAG_LETTERS, _LONG_FLAGS),
        UPDATE_INDEX_TOKEN: (_UPDATE_INDEX_SHORT_LETTERS, _UPDATE_INDEX_LONG_FLAGS),
        APPLY_TOKEN: (frozenset(_APPLY_SHORT_LETTERS), _APPLY_LONG_FLAGS),
    }[staging.subcommand]
    arguments = _readable_arguments(staging.arguments, *flags)
    fed_index_info = (
        staging.subcommand == UPDATE_INDEX_TOKEN
        and staging.stdin_fed
        and _INDEX_INFO_FLAG in staging.arguments
    )
    if arguments is None or fed_index_info or any(move is None for move in staging.moves):
        _add_everything(repo_root, env)
        return
    start = Path(cwd) if cwd else repo_root
    for directory in landing_directories(staging.moves, staging.optional_moves, start):
        if not _is_repository(directory, repo_root):
            continue
        if staging.subcommand == ADD_TOKEN:
            _add(directory, arguments, repo_root, env)
        elif staging.subcommand == UPDATE_INDEX_TOKEN:
            _update_index(directory, arguments, repo_root, env)
        else:
            _apply_patches(directory, arguments, staging.written_names, repo_root, env)


def _readable_arguments(
    arguments: Sequence[str], short_letters: frozenset[str], long_flags: frozenset[str]
) -> list[str] | None:
    """``arguments`` when every one is a known flag or a literal operand, else ``None``."""
    readable: list[str] = []
    for position, word in enumerate(arguments):
        if word == _END_OF_OPTIONS:
            readable.extend(arguments[position:])
            break
        if word.startswith("--"):
            if word not in long_flags:
                return None
        elif word.startswith("-") and len(word) > 1:
            if not set(word[1:]) <= short_letters:
                return None
        readable.append(word)
    return None if any(is_shell_resolved(word) for word in readable) else readable


def _update_index(
    directory: Path, arguments: Sequence[str], repo_root: Path, env: Mapping[str, str]
) -> None:
    """``git update-index <arguments>`` against the scratch index.

    ``--index-info`` is dropped (its entries come from stdin, which this reading
    cannot see). A failure git would share, a path that does not exist, is no
    staging, as for ``git add``; any other failure takes every change.
    """
    run_arguments = [word for word in arguments if word != _INDEX_INFO_FLAG]
    result = run_git(directory, *_NO_SPLIT_INDEX, UPDATE_INDEX_TOKEN, *run_arguments, env=env)
    if result.returncode == 0:
        return
    # ``--refresh`` reports a file it cannot refresh on stdout, the rest on stderr.
    said = result.stderr + result.stdout
    if any(message in said for message in _UPDATE_INDEX_NOTHING_STAGED_MESSAGES):
        return
    logger.debug("staging simulation: update-index failed (%s); taking every change", result.stderr)
    _add_everything(repo_root, env)


def _patch_operands(arguments: Sequence[str]) -> list[str]:
    """The patch files among the readable ``git apply`` arguments."""
    operands: list[str] = []
    options_ended = False
    for word in arguments:
        if not options_ended and word == _END_OF_OPTIONS:
            options_ended = True
        elif options_ended or not word.startswith("-") or word == _STDIN_OPERAND:
            operands.append(word)
    return operands


def _apply_patches(
    directory: Path,
    arguments: Sequence[str],
    written_names: frozenset[str],
    repo_root: Path,
    env: Mapping[str, str],
) -> None:
    """Apply the patch files to the scratch index in one ``git apply --cached``.

    A patch that is not a file where the command runs (stdin, or missing), or
    that the command itself writes (so the file on disk is not the one the run
    will read), cannot be read, so it takes every change. ``git apply`` is
    atomic across all its patches: if any does not apply the index is left as it
    was and nothing is staged, exactly as the real command.
    """
    operands = _patch_operands(arguments)
    if (
        not operands
        or _STDIN_OPERAND in operands
        or any(Path(operand).name in written_names for operand in operands)
        or not all((directory / operand).is_file() for operand in operands)
    ):
        _add_everything(repo_root, env)
        return
    applied = run_git(directory, *_NO_SPLIT_INDEX, APPLY_TOKEN, "--cached", *operands, env=env)
    if applied.returncode != 0:
        logger.debug("staging simulation: apply failed (%s); nothing staged", applied.stderr)


def _is_repository(directory: Path, repo_root: Path) -> bool:
    """Whether ``directory`` is a place inside the checkout ``repo_root`` lies in."""
    result = run_git(directory, "rev-parse", "--show-toplevel")
    checkout = enclosing_checkout(repo_root)
    return result.returncode == 0 and Path(result.stdout.strip()).resolve() == checkout.resolve()


def _add(
    directory: Path, arguments: Sequence[str], repo_root: Path, env: Mapping[str, str]
) -> None:
    """``git add <arguments>`` in ``directory``; a failure git would share is no staging."""
    result = run_git(directory, *_NO_SPLIT_INDEX, _ADD, *arguments, env=env)
    if result.returncode == 0:
        return
    if any(message in result.stderr for message in _NOTHING_STAGED_MESSAGES):
        return
    logger.debug("staging simulation: add failed (%s); taking every change", result.stderr)
    _add_everything(repo_root, env)


def _add_everything(repo_root: Path, env: Mapping[str, str]) -> None:
    """Stage every working-tree change git can into the scratch index."""
    _run_complete_add(repo_root, _ADD_EVERYTHING, env)


def _add_tracked_changes(repo_root: Path, env: Mapping[str, str]) -> None:
    """Stage every modified or deleted tracked file, as `git commit -a` does."""
    _run_complete_add(repo_root, _ADD_TRACKED, env)


def _run_complete_add(repo_root: Path, options: Sequence[str], env: Mapping[str, str]) -> None:
    """``git add <options>`` at the repository root against the scratch index.

    Raises:
        SimulationIncompleteError: If git did not run to the end (timeout, or a
            failure other than files it had to skip).
    """
    result = run_git(repo_root, *_NO_SPLIT_INDEX, _ADD, *options, env=env)
    if result.returncode not in (0, _PARTIAL_ADD_EXIT):
        logger.warning(
            "staging simulation: add %s failed in %s: %s",
            " ".join(options),
            repo_root,
            result.stderr,
        )
        raise SimulationIncompleteError(
            INCOMPLETE_SIMULATION_REASON.format(
                why=result.stderr.strip() or f"git exited {result.returncode}"
            )
        )
