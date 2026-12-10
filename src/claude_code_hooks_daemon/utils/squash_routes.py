"""The command shapes that squash history, read from the git runs a command makes.

Issue #629: a squash merge is only one way to collapse a topic's commits into
new shas. The local routes reach the same end without any merge at all:

* a rebase that rewrites its todo list -- ``--autosquash`` (or
  ``rebase.autoSquash`` set for the run), a todo rewritten by a scripted
  ``GIT_SEQUENCE_EDITOR`` / ``sequence.editor``, or ``--exec`` inserting steps;
* a ``git commit --fixup=`` / ``--squash=``, made only to be folded by such a
  rebase;
* ``git reset --soft`` (or ``--mixed``) to an older commit followed by a
  ``git commit`` in the same command, which re-records the topic as one commit.

Every route is read from :func:`git_invocations`, then kept only when its
subcommand also appears in the command-position view of the command, so a
route named in an ``echo`` or a commit message is data rather than a run.
Pure: command text in, findings out, no git and no filesystem.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from claude_code_hooks_daemon.utils.command_evasion import GIT_INVOCATION
from claude_code_hooks_daemon.utils.command_position import command_position_segments
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.shell_segmentation import strip_inert_spans

_REBASE: Final[str] = "rebase"
_COMMIT: Final[str] = "commit"
_RESET: Final[str] = "reset"

_AUTOSQUASH: Final[str] = "--autosquash"
_EXEC_LONG: Final[str] = "--exec"
_EXEC_SHORT: Final[str] = "-x"
_CONFIG_OPTION: Final[str] = "-c"
#: ``-c`` keys that make a rebase rewrite its own todo list, lower-cased.
_TODO_REWRITING_CONFIG_KEYS: Final[frozenset[str]] = frozenset(
    {"sequence.editor", "rebase.autosquash"}
)
#: Any mention of a sequence editor in the executable text drives the todo list
#: (``export GIT_SEQUENCE_EDITOR=...; git rebase -i`` sets it in another command).
_SEQUENCE_EDITOR_TEXT: Final[re.Pattern[str]] = re.compile(
    r"GIT_SEQUENCE_EDITOR\s*=|sequence\.editor", re.IGNORECASE
)
_SEQUENCE_EDITOR_ASSIGNMENT: Final[str] = "GIT_SEQUENCE_EDITOR="

#: Long options a ``git commit`` accepts by unique prefix; the shortest prefix
#: git still reads unambiguously is the floor.
_FIXUP: Final[str] = "--fixup"
_SQUASH: Final[str] = "--squash"
_MIN_FIXUP_PREFIX: Final[int] = len("--fix")
_MIN_SQUASH_PREFIX: Final[int] = len("--squ")

_SOFT: Final[str] = "--soft"
_MIXED: Final[str] = "--mixed"
_TIP_MOVING_MODES: Final[frozenset[str]] = frozenset({_SOFT, _MIXED})
_RESET_MODES: Final[frozenset[str]] = _TIP_MOVING_MODES | {"--hard", "--keep", "--merge"}
#: Names of the current commit: a reset to these moves no tip.
_CURRENT_COMMIT_NAMES: Final[frozenset[str]] = frozenset({"HEAD", "@"})
_PATHSPEC_SEPARATOR: Final[str] = "--"
#: Without a mode, ``git reset <word>`` unstages a PATH unless the word reads as
#: a revision; only the unmistakable revision spellings count.
_REVISION_WORD: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:HEAD|@|ORIG_HEAD)[~^][~^\d]*|[0-9a-f]{7,40})$"
)


class SquashRoute(StrEnum):
    """Which squash route a command takes."""

    REBASE = "git rebase that rewrites its todo list (autosquash, scripted editor, --exec)"
    COMMIT = "git commit --fixup / --squash"
    RESET = "git reset to an older commit followed by git commit"


def executable_git_runs(command: str) -> list[GitInvocation]:
    """The git runs of ``command`` whose subcommand is in command position."""
    runs = git_invocations(command)
    if not runs:
        return []
    segments = command_position_segments(strip_inert_spans(command))
    present = {
        run.subcommand
        for run in runs
        if any(
            re.search(rf"{GIT_INVOCATION}{re.escape(run.subcommand)}\b", segment)
            for segment in segments
        )
    }
    return [run for run in runs if run.subcommand in present]


def _config_values(run: GitInvocation) -> list[str]:
    """The ``key=value`` operands of every ``-c`` global option of ``run``."""
    options = run.global_options
    values: list[str] = []
    for index, option in enumerate(options):
        if option == _CONFIG_OPTION and index + 1 < len(options):
            values.append(options[index + 1])
        elif option.startswith(_CONFIG_OPTION) and len(option) > len(_CONFIG_OPTION):
            values.append(option[len(_CONFIG_OPTION) :])
    return values


def _rewrites_todo(run: GitInvocation, executable_text: str) -> bool:
    """Whether the rebase ``run`` rewrites its todo list."""
    for argument in run.arguments:
        if argument in (_AUTOSQUASH, _EXEC_SHORT):
            return True
        if argument == _EXEC_LONG or argument.startswith(f"{_EXEC_LONG}="):
            return True
    for value in _config_values(run):
        if value.split("=", 1)[0].lower() in _TODO_REWRITING_CONFIG_KEYS:
            return True
    if any(item.startswith(_SEQUENCE_EDITOR_ASSIGNMENT) for item in run.assignments):
        return True
    return _SEQUENCE_EDITOR_TEXT.search(executable_text) is not None


def _is_prefix_of(argument: str, option: str, minimum: int) -> bool:
    name = argument.split("=", 1)[0]
    return len(name) >= minimum and option.startswith(name)


def _makes_fold_commit(run: GitInvocation) -> bool:
    """Whether the commit ``run`` is a ``--fixup``/``--squash`` commit."""
    return any(
        _is_prefix_of(argument, _FIXUP, _MIN_FIXUP_PREFIX)
        or _is_prefix_of(argument, _SQUASH, _MIN_SQUASH_PREFIX)
        for argument in run.arguments
    )


def _reset_target(run: GitInvocation) -> tuple[str | None, str | None]:
    """The mode flag and the first positional (before ``--``) of a reset."""
    mode: str | None = None
    target: str | None = None
    for argument in run.arguments:
        if argument == _PATHSPEC_SEPARATOR:
            break
        if argument.startswith("-"):
            if argument in _RESET_MODES:
                mode = argument
            continue
        if target is None:
            target = argument
    return mode, target


def _moves_tip_back(run: GitInvocation) -> bool:
    """Whether the reset ``run`` moves the branch tip and keeps the changes."""
    mode, target = _reset_target(run)
    if target is None or target in _CURRENT_COMMIT_NAMES:
        return False
    if mode in _TIP_MOVING_MODES:
        return True
    return mode is None and _REVISION_WORD.match(target) is not None


def squash_route(command: str) -> SquashRoute | None:
    """The squash route ``command`` takes, or ``None`` when it takes none."""
    runs = executable_git_runs(command)
    if not runs:
        return None
    executable_text = strip_inert_spans(command)
    for run in runs:
        if run.subcommand == _REBASE and _rewrites_todo(run, executable_text):
            return SquashRoute.REBASE
        if run.subcommand == _COMMIT and _makes_fold_commit(run):
            return SquashRoute.COMMIT
    reset_positions = [
        run.position for run in runs if run.subcommand == _RESET and _moves_tip_back(run)
    ]
    if reset_positions and any(
        run.subcommand == _COMMIT and run.position > min(reset_positions) for run in runs
    ):
        return SquashRoute.RESET
    return None


def soft_reset_invocations(command: str) -> list[GitInvocation]:
    """Every ``git reset --soft <older commit>`` ``command`` runs.

    The caller judges each against git state: on the default branch it is the
    first half of a squash even without a commit in the same command.
    """
    found: list[GitInvocation] = []
    for run in executable_git_runs(command):
        if run.subcommand != _RESET:
            continue
        mode, target = _reset_target(run)
        if mode == _SOFT and target is not None and target not in _CURRENT_COMMIT_NAMES:
            found.append(run)
    return found
