"""DetachedHeadCommitGuardHandler - no authoring on a detached HEAD.

A commit made on a detached HEAD belongs to no branch: nothing names it, no pool
counts it, and the next checkout leaves it unreachable. The guard refuses every
commit-producing command (``commit``, ``merge``, ``cherry-pick``, ``revert``, ``am``,
``pull``, ``rebase``, ``update-ref HEAD``, and ``commit-tree`` when the same command also
moves a ref) when the worktree it would run in has a detached HEAD. A marker of an operation
in progress exempts only that operation's own commands (``CHERRY_PICK_HEAD``: ``commit`` and
``cherry-pick``; a rebase begun on a branch: ``commit`` and ``rebase --continue/--skip``).
A bisect exempts nothing, and ``rebase --abort/--quit`` writes no commit.

A ``git switch -c`` or ``git checkout -b`` earlier in the same ``&&`` chain, in the same
directory, moves HEAD onto a branch before the commit runs, so that commit is not refused.
The same holds for a switch to a local branch that exists (GitHub #815).

Read-only detached use (status, log, diff, a test run) never matches. A directory
that cannot be placed or read is not judged, so the guard never blocks on a guess.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.branch_guard import POOL_DETACHED_CLAUSE
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import GatingResult
from claude_code_hooks_daemon.core.git_long_options import (
    AmbiguousOptionError,
    resolve_long_option,
)
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.ref_names import read_short_cluster, short_flag_letters
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.command_evasion import SHELL_RESERVED_COMMAND_PREFIXES
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    GitInvocation,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import branch_ref, run_git
from claude_code_hooks_daemon.utils.path_predicates import path_exists, path_is_dir
from claude_code_hooks_daemon.utils.shell_segmentation import (
    command_word,
    peel_command_wrappers,
)

logger = logging.getLogger(__name__)

#: Entries of the git dir that mark an operation, mapped to the authoring subcommands that
#: operation legitimately runs on a detached HEAD. A marker exempts only these, so a fresh
#: ``merge`` is still refused while a cherry-pick is in progress.
_IN_PROGRESS_MARKERS: Final[dict[str, frozenset[str]]] = {
    "rebase-merge": frozenset({"commit", "rebase"}),
    "rebase-apply": frozenset({"commit", "am", "rebase"}),
    "CHERRY_PICK_HEAD": frozenset({"commit", "cherry-pick"}),
    "REVERT_HEAD": frozenset({"commit", "revert"}),
    # A bisect never needs a commit, so it exempts nothing.
    "BISECT_LOG": frozenset(),
    "MERGE_HEAD": frozenset({"commit", "merge"}),
}

#: Subcommands that author a commit on the current HEAD (``pull`` merges or rebases, and
#: ``rebase`` replays commits).
_AUTHORING_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"commit", "merge", "cherry-pick", "revert", "am", "pull", "rebase"}
)

#: ``git rebase`` options that end a rebase without writing a commit.
_REBASE_ENDING_OPTIONS: Final[frozenset[str]] = frozenset({"--abort", "--quit"})

#: Subcommands that can move a ref onto the commit ``commit-tree`` printed.
_REF_MOVING_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"update-ref", "reset", "branch", "tag", "symbolic-ref"}
)

#: ``update-ref`` options that take a separate value word.
_UPDATE_REF_VALUE_OPTIONS: Final[frozenset[str]] = frozenset({"-m"})

#: The flags that make a ``switch``/``checkout`` create a branch and move HEAD onto it.
_CREATING_FLAGS: Final[dict[str, frozenset[str]]] = {
    "switch": frozenset({"c", "C", "--create", "--force-create"}),
    "checkout": frozenset({"b", "B"}),
}

#: The options of a switch to a branch that change only what it prints.
_QUIET_OPTIONS: Final[frozenset[str]] = frozenset({"-q", "--quiet"})

#: ``git rebase`` options that take a separate value word.
_REBASE_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec", "-C"}
)
#: ``git rebase <upstream> <branch>`` names two operands.
_REBASE_BRANCH_OPERANDS: Final[int] = 2
#: ``git rebase --root <branch>`` names only the branch.
_REBASE_ROOT_OPERANDS: Final[int] = 1

_GIT: Final[str] = "git"

#: Options of the authoring subcommands that take the next word as a value, so a value
#: that looks like ``--help`` is a message, not the flag.
_VALUE_OPTIONS: Final[frozenset[str]] = (
    frozenset(
        {
            "-m",
            "-F",
            "-c",
            "-C",
            "-t",
            "--message",
            "--file",
            "--reuse-message",
            "--reedit-message",
            "--fixup",
            "--squash",
            "--template",
            "--author",
            "--date",
            "--cleanup",
        }
    )
    | _REBASE_VALUE_OPTIONS
)
#: The letters of those single-letter options, for a cluster such as ``-am`` whose last letter
#: takes the next word as its value.
_SHORT_VALUE_LETTERS: Final[str] = "".join(
    sorted(option[1] for option in _VALUE_OPTIONS if len(option) == 2 and option[0] == "-")
)
_HELP_FLAGS: Final[frozenset[str]] = frozenset({"-h", "--help"})
_DRY_RUN_OPTION: Final[str] = "--dry-run"
#: ``git commit`` has no other option starting ``--dr``, so git accepts this abbreviation.
_DRY_RUN_MIN_PREFIX: Final[str] = "--dr"
_NO_WRITE_SUBCOMMANDS_WITH_DRY_RUN: Final[frozenset[str]] = frozenset({"commit"})

_FIX: Final[str] = (
    "create a branch first (`git switch -c <name>`; it counts in the branch pool), and if "
    "the pool is full, clean up merged or no-value branches first"
)

#: The throwaway repository the deny acceptance test commits into (HEAD detached).
_DETACHED_REPO: Final[str] = "untracked/acceptance-detached-head"
_GIT_ID: Final[str] = "-c user.email=acceptance@example.invalid -c user.name=acceptance"
_DETACHED_SETUP: Final[str] = (
    f"rm -rf {_DETACHED_REPO} && git init -q -b main {_DETACHED_REPO} "
    f"&& git -C {_DETACHED_REPO} {_GIT_ID} commit -q --allow-empty -m root "
    f"&& git -C {_DETACHED_REPO} switch -q --detach"
)

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.GIT_COMMIT_DETACHED_HEAD,
    blocked=(
        "a commit-producing git command (commit, merge, cherry-pick, revert, am, pull, "
        "rebase, update-ref HEAD, commit-tree feeding a ref) while the worktree's HEAD is "
        "detached; --dry-run and --help write no commit and are allowed"
    ),
    why=(
        "A commit on a detached HEAD belongs to no branch, so nothing names it and no pool "
        "counts it; it is lost the moment the checkout moves"
    ),
    fix=_FIX,
    verbose=(
        "WHY BLOCKED:\n"
        "A detached HEAD is for reading: tests and reviews. Authoring needs a branch,\n"
        "because a branch is what the pool counts and the cleanup proofs follow.\n\n"
        "DO INSTEAD:\n"
        "  - Create a branch (it counts in the branch pool).\n"
        "  - If the pool is full, clean up merged or no-value branches first.\n"
        "  - An operation in progress (rebase, cherry-pick, revert, merge) exempts only "
        "its own commands; a bisect exempts none."
    ),
)


def _head_is_detached(directory: Path) -> bool:
    """True when ``directory`` is a worktree whose HEAD names no branch."""
    if not path_is_dir(directory, unreadable_means=False):
        return False
    return run_git(directory, "symbolic-ref", "--quiet", "HEAD").returncode == 1


def _operations_in_progress(directory: Path) -> frozenset[str]:
    """The authoring subcommands the worktree's in-progress operation markers exempt."""
    result = run_git(directory, "rev-parse", "--absolute-git-dir")
    if result.returncode != 0:
        return frozenset()
    git_dir = Path(result.stdout.strip())
    exempt: set[str] = set()
    for marker, subcommands in _IN_PROGRESS_MARKERS.items():
        if path_exists(git_dir / marker, unreadable_means=False):
            exempt |= subcommands
    return frozenset(exempt)


def _update_ref_moves_head(run: GitInvocation) -> bool:
    """True for ``git update-ref [options] HEAD <new>`` (not a delete)."""
    words = list(run.arguments)
    if any("d" in short_flag_letters(word) for word in words):
        return False
    skip_next = False
    for word in words:
        if skip_next:
            skip_next = False
        elif word in _UPDATE_REF_VALUE_OPTIONS:
            skip_next = True
        elif not word.startswith("-"):
            return word == "HEAD"
    return False


def _long_option(command: str, word: str) -> str | None:
    """The full long option of git ``command`` that ``word`` names, None when it names none.

    An ambiguous prefix names no option either (git rejects the command), so it is None
    too; every caller reads None as "not that option".
    """
    try:
        return resolve_long_option(command, word)
    except AmbiguousOptionError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"git rejects the ambiguous option {word} of `git {command}`, so it names "
            "no option here",
        )
        return None


def _rebase_checks_out_a_branch(run: GitInvocation, directory: Path) -> bool:
    """True for ``git rebase <upstream> <branch>`` with ``<branch>`` an existing local branch.

    That form checks ``<branch>`` out before it replays, so the commits land on a branch.
    """
    operands: list[str] = []
    root = False
    skip_next = False
    for word in run.arguments:
        if skip_next:
            skip_next = False
        elif word.startswith("--"):
            option = _long_option(run.subcommand, word)
            root = root or option == "--root"
            skip_next = option in _REBASE_VALUE_OPTIONS and "=" not in word
        elif word in _REBASE_VALUE_OPTIONS:
            skip_next = True
        elif not word.startswith("-"):
            operands.append(word)
    # `git rebase --root [<branch>]` has no upstream operand: its one operand is the branch.
    needed = _REBASE_ROOT_OPERANDS if root else _REBASE_BRANCH_OPERANDS
    if len(operands) < needed:
        return False
    return _is_local_branch(directory, operands[needed - 1])


def _is_local_branch(directory: Path, name: str) -> bool:
    found = run_git(directory, "show-ref", "--verify", "--quiet", branch_ref(name))
    return found.returncode == 0


def _git_is_command_head(words: tuple[str, ...]) -> bool:
    """True when ``git`` is the command ``words`` run, after assignments and wrappers.

    ``echo git commit`` names git without running it; ``sudo git commit`` and
    ``env X=1 git commit`` run it.
    """
    index = 0
    while index < len(words):
        word = words[index]
        if word in SHELL_RESERVED_COMMAND_PREFIXES or is_assignment_word(word):
            index += 1
            continue
        names, offset = peel_command_wrappers(words[index:])
        if not names:
            return command_word(word) == _GIT
        index += offset
    return False


def _writes_no_commit(run: GitInvocation) -> bool:
    """True for ``--help``/``-h``, and for ``git commit --dry-run``: no commit is written."""
    skip_next = False
    for word in run.arguments:
        if skip_next:
            skip_next = False
        elif word == "--":
            return False
        elif word in _HELP_FLAGS:
            return True
        elif (
            word in _VALUE_OPTIONS or read_short_cluster(word, _SHORT_VALUE_LETTERS).wants_next_word
        ):
            skip_next = True
        elif (
            run.subcommand in _NO_WRITE_SUBCOMMANDS_WITH_DRY_RUN
            and len(word) >= len(_DRY_RUN_MIN_PREFIX)
            and _DRY_RUN_OPTION.startswith(word)
        ):
            return True
    return False


def _authors_on_head(run: GitInvocation, chain_moves_ref: bool, directory: Path) -> str | None:
    """The subcommand name when ``run`` authors a commit on, or moves, HEAD; else None."""
    if _writes_no_commit(run):
        return None
    if run.subcommand == "rebase" and _REBASE_ENDING_OPTIONS & set(run.arguments):
        return None
    if run.subcommand == "rebase" and _rebase_checks_out_a_branch(run, directory):
        return None
    if run.subcommand in _AUTHORING_SUBCOMMANDS:
        return run.subcommand
    if run.subcommand == "update-ref" and _update_ref_moves_head(run):
        return run.subcommand
    if run.subcommand == "commit-tree" and chain_moves_ref:
        return run.subcommand
    return None


def _creates_and_switches(run: GitInvocation) -> bool:
    """True for ``git switch -c|-C|--create|--force-create`` and ``git checkout -b|-B``."""
    flags = _CREATING_FLAGS.get(run.subcommand)
    if flags is None:
        return False
    options = run.arguments[: run.arguments.index("--")] if "--" in run.arguments else run.arguments
    letters = {letter for letter in flags if len(letter) == 1}
    long_flags = flags - letters
    return any(
        (
            _long_option(run.subcommand, word) in long_flags
            if word.startswith("--")
            else bool(short_flag_letters(word) & letters)
        )
        for word in options
    )


def _switches_to_a_branch(run: GitInvocation, directory: Path) -> bool:
    """True for ``git switch <branch>`` and ``git checkout <branch>`` of an existing local branch."""
    if run.subcommand not in _CREATING_FLAGS:
        return False
    names = [word for word in run.arguments if word not in _QUIET_OPTIONS]
    return len(names) == 1 and names[0][:1] != "-" and _is_local_branch(directory, names[0])


def _checks_out_files(run: GitInvocation) -> bool:
    """True for ``git checkout [<commit>] -- <path>...``, which writes files and leaves HEAD."""
    return run.subcommand == "checkout" and "--" in run.arguments and run.arguments[-1] != "--"


class DetachedHeadCommitGuardHandler(PreToolUseHandlerBase):
    """Refuse ``git commit`` on a detached HEAD, outside an operation that needs it."""

    advertises_disable = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DETACHED_HEAD_COMMIT_GUARD,
            priority=Priority.DETACHED_HEAD_COMMIT_GUARD,
            terminal=True,
            tags=[HandlerTag.WORKFLOW, HandlerTag.GIT, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )

    def get_default_enabled(self) -> bool:
        """On by default."""
        return True

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for a ``git commit`` whose worktree has a detached HEAD and no operation."""
        command = get_bash_command(hook_input)
        if not command:
            return False
        cwd = Path(str(hook_input.get(HookInputField.CWD) or Path.cwd()))
        # Directories where an earlier ``&&``-chained step put HEAD on a branch.
        branched: set[Path] = set()
        steps = simple_commands(command)
        chain_moves_ref = any(
            step.git is not None
            and _git_is_command_head(step.words)
            and step.git.subcommand in _REF_MOVING_SUBCOMMANDS
            for step in steps
        )
        for step in steps:
            if step.operator != "&&":
                branched.clear()
            run = step.git
            if (
                run is None
                or not _git_is_command_head(step.words)
                or placement_problem(run, cwd) is not None
            ):
                continue
            directory = invocation_directory(run, cwd)
            if _creates_and_switches(run) or _switches_to_a_branch(run, directory):
                branched.add(directory)
                continue
            if run.subcommand in _CREATING_FLAGS and not _checks_out_files(run):
                # Any other switch or checkout may take HEAD off the branch again.
                branched.discard(directory)
            authoring = _authors_on_head(run, chain_moves_ref, directory)
            if (
                authoring is not None
                and directory not in branched
                and _head_is_detached(directory)
                and authoring not in _operations_in_progress(directory)
            ):
                return True
        return False

    def get_rules(self) -> list[Rule]:
        """The single Rule backing this handler's deny."""
        return [_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny, naming the branch route."""
        headline = RuleFormatter().headline(_RULE)
        return GatingResult(
            decision=Decision.DENY,
            reason=f"{headline}\n\nHEAD is detached here. {_FIX}.\n\n{_RULE.verbose}",
        )

    def get_claude_md(self) -> str | None:
        """Resident guidance: where a commit may be made."""
        return (
            "## detached_head_commit_guard — commit on a branch, never on a detached HEAD\n\n"
            "`git commit`, `merge`, `cherry-pick`, `revert`, `am`, `pull`, `rebase` and "
            "`update-ref HEAD` (and `commit-tree` feeding a ref) are refused while the "
            "worktree's HEAD is detached; a rebase, cherry-pick, revert or merge in progress "
            "exempts only its own commands, and a bisect exempts none. Create a branch first "
            "(it counts in the branch pool); if the pool is full, clean up merged or no-value "
            f"branches first. Note that {POOL_DETACHED_CLAUSE}."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A commit on a branch is not refused."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="git commit on a detached HEAD is refused",
                command=f"bash -n -c 'git -C {_DETACHED_REPO} commit -m acceptance'",
                dispatch_as_bash=True,
                description="A commit made on a detached HEAD belongs to no branch and is refused",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"detached", r"create a branch"],
                setup_commands=[_DETACHED_SETUP],
                cleanup_commands=[f"rm -rf {_DETACHED_REPO}"],
                safety_notes=(
                    "The setup builds a throwaway repository under untracked/ whose HEAD is "
                    "detached; bash -n -c only parses the commit, never executes it"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git commit parsed only is not refused on a branch",
                command="bash -n -c 'git commit -m acceptance'",
                dispatch_as_bash=True,
                description="A commit on a named branch is allowed; only a detached HEAD is refused",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="bash -n -c only parses the command, never executes it",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
