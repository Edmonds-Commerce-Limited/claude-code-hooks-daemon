"""DetachedHeadCommitGuardHandler - no authoring on a detached HEAD.

A commit made on a detached HEAD belongs to no branch: nothing names it, no pool
counts it, and the next checkout leaves it unreachable. The guard refuses
``git commit`` (any form, ``-C <dir>`` and ``-a`` included) when the worktree the
commit would run in has a detached HEAD, except while a rebase, cherry-pick, revert,
bisect or merge is in progress there: those legitimately commit on a detached HEAD.

A ``git switch -c`` or ``git checkout -b`` earlier in the same ``&&`` chain, in the same
directory, moves HEAD onto a branch before the commit runs, so that commit is not refused.

Read-only detached use (status, log, diff, a test run) never matches. A directory
that cannot be placed or read is not judged, so the guard never blocks on a guess.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.branch_guard import POOL_DETACHED_CLAUSE
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, simple_commands
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

#: Entries of the git dir that mark an operation which commits on a detached HEAD.
_IN_PROGRESS_MARKERS: Final[tuple[str, ...]] = (
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "MERGE_HEAD",
)

#: The flags that make a ``switch``/``checkout`` create a branch and move HEAD onto it.
_CREATING_FLAGS: Final[dict[str, frozenset[str]]] = {
    "switch": frozenset({"-c", "-C", "--create", "--force-create"}),
    "checkout": frozenset({"-b", "-B"}),
}

_FIX: Final[str] = (
    "create a branch first (`git switch -c <name>`; it counts in the branch pool), and if "
    "the pool is full, clean up merged or no-value branches first"
)

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.GIT_COMMIT_DETACHED_HEAD,
    blocked="`git commit` while the worktree's HEAD is detached",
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
        "  - A rebase, cherry-pick, revert, bisect or merge in progress is not refused."
    ),
)


def _head_is_detached(directory: Path) -> bool:
    """True when ``directory`` is a worktree whose HEAD names no branch."""
    if not directory.is_dir():
        return False
    return run_git(directory, "symbolic-ref", "--quiet", "HEAD").returncode == 1


def _operation_in_progress(directory: Path) -> bool:
    """True when the worktree's own git dir carries an in-progress operation marker."""
    result = run_git(directory, "rev-parse", "--absolute-git-dir")
    if result.returncode != 0:
        return False
    git_dir = Path(result.stdout.strip())
    return any((git_dir / marker).exists() for marker in _IN_PROGRESS_MARKERS)


def _creates_and_switches(run: GitInvocation) -> bool:
    """True for ``git switch -c|-C|--create|--force-create`` and ``git checkout -b|-B``."""
    flags = _CREATING_FLAGS.get(run.subcommand)
    if flags is None:
        return False
    options = run.arguments[: run.arguments.index("--")] if "--" in run.arguments else run.arguments
    return any(word in flags for word in options)


class DetachedHeadCommitGuardHandler(PreToolUseHandlerBase):
    """Refuse ``git commit`` on a detached HEAD, outside an operation that needs it."""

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
        # Directories where an earlier ``&&``-chained step created and switched to a branch.
        branched: set[Path] = set()
        for step in simple_commands(command):
            if step.operator != "&&":
                branched.clear()
            run = step.git
            if run is None or placement_problem(run, cwd) is not None:
                continue
            directory = invocation_directory(run, cwd)
            if _creates_and_switches(run):
                branched.add(directory)
            elif (
                run.subcommand == "commit"
                and directory not in branched
                and _head_is_detached(directory)
                and not _operation_in_progress(directory)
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
            "`git commit` is refused while the worktree's HEAD is detached, unless a rebase, "
            "cherry-pick, revert, bisect or merge is in progress there. Create a branch first "
            "(it counts in the branch pool); if the pool is full, clean up merged or no-value "
            f"branches first. Note that {POOL_DETACHED_CLAUSE}."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A commit on a branch is not refused."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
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
