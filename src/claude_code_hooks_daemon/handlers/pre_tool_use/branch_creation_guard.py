"""Deny creating a branch while the open work branches are past the cap (Plan 00558 Task 4.2).

The deny starts at ``branches.wip.cap`` plus ``wip.creation_grace``; below that the
guard only warns, so with a grace of 0 it denies at the cap itself.

Two routes create a branch from a tool call: a git command (``switch -c``,
``checkout -b``, ``branch <n>``, ``worktree add``, or ``scripts/setup_worktree.sh <n>``,
which runs ``git worktree add`` itself) and an Agent dispatch with
``isolation: "worktree"``. Both are judged by the one
:func:`~claude_code_hooks_daemon.core.branch_creation.creation_verdict`, which
reads the repository the git run acts on (``cd`` and ``-C`` followed). The
WorktreeCreate event, the third route, calls the same verdict from its own
handler.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.branch_guard import (
    POOL_DELETE_CONDITION,
    POOL_PARK_CLAUSE,
    VALID_ROUTES,
    VOTE_REQUEST_LINE,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import SUBAGENT_DISPATCH_TOOL_NAMES
from claude_code_hooks_daemon.core import GatingResult
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    CreationVerdict,
    creation_verdict,
    ledger_reserved_creation,
    new_work_verdict,
    read_labels,
)
from claude_code_hooks_daemon.core.branch_practice import (
    nested_worktree_advisory,
    recovery_copy_advisory,
)
from claude_code_hooks_daemon.core.branch_rescue import (
    RescueCheck,
    RescueProof,
    RescueRefusal,
    certain_start,
    rescue_proof,
)
from claude_code_hooks_daemon.core.branch_rescue_record import (
    RescueKind,
    RescueRecordError,
    record_rescue,
)
from claude_code_hooks_daemon.core.dispatch_write_capability import (
    READ_ONLY_BUILTIN_TYPES,
    READ_ONLY_TOOL_NAMES,
    dispatch_may_create_branch,
)
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.release_branch_exemption import (
    authorised_release_reason,
    release_in_flight_reason,
)
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_reject_dispatch_gate import (
    BranchRejectDispatchGateHandler,
)
from claude_code_hooks_daemon.handlers.registry import (
    build_handler_config_mapping,
    handler_is_enabled,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.config_cache import default_config, load_config_cached
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_branch_creation import (
    ROUTE_WORKTREE,
    Creation,
    created_branches,
    worktree_add_path,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, git_invocations
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch
from claude_code_hooks_daemon.utils.path_containment import (
    path_is_relative_to,
    path_relative_to,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    known_variables,
    peel_command_wrappers,
    substitute_known_variables,
)
from claude_code_hooks_daemon.utils.simple_commands import (
    SHELL_INTERPRETERS,
    SUBSTITUTION_WORD,
    SimpleCommand,
    git_subcommand,
    nested_command_strings,
    simple_commands,
)

logger = logging.getLogger(__name__)

_ISOLATION_KEY = "isolation"
_ISOLATION_WORKTREE = "worktree"
_NAME_KEY = "name"
_SEVERITY = {"allow": 0, "warn": 1, "deny": 2}
#: The plan scaffolder, judged only where a command RUNS it (#1058).
_MKPLAN_NAME = "mkplan.bash"
_MKPLAN_VERBS: frozenset[str] = frozenset({_MKPLAN_NAME})
#: How the helper reads a run that makes no plan: ``-h``/``--help`` as its SOLE
#: argument, ``--journal`` (writes into an existing plan) as its FIRST.
_HELP_FLAGS: frozenset[str] = frozenset({"-h", "--help"})
_JOURNAL_FLAG = "--journal"
#: How deep ``bash -c`` code inside ``bash -c`` code is read; deeper counts as a run.
_MAX_NESTED_SHELLS = 8
#: Commands whose every operand is text: the helper's name there runs nothing.
_PLAIN_TEXT_VERBS: frozenset[str] = frozenset(
    {
        "echo",
        "printf",
        "teamchat",
        "cat",
        "grep",
        "ls",
        "wc",
        "head",
        "tail",
        "stat",
        "realpath",
        "readlink",
        "basename",
        "dirname",
        "test",
        "[",
        "[[",
    }
)
#: Commands that only read the files they are handed; an option of theirs may run a program.
_FILE_READER_VERBS: frozenset[str] = frozenset(
    {"cmp", "diff", "file", "md5sum", "sha1sum", "sha256sum", "shellcheck"}
)
#: git subcommands whose operands are commits, files and patterns, so none is run.
_GIT_FILE_SUBCOMMANDS: frozenset[str] = frozenset(
    {"add", "blame", "commit", "diff", "grep", "log", "ls-files", "ls-tree", "show", "status"}
)
_AWK_VERBS: frozenset[str] = frozenset({"awk", "gawk", "mawk"})
#: What an awk program needs to run a command or to take code from elsewhere.
_AWK_RUNS_CODE = re.compile(r"system|getline|[|@]")
#: git subcommands whose message options take text, and those options.
_GIT_MESSAGE_SUBCOMMANDS: frozenset[str] = frozenset({"commit", "tag", "merge"})
_GIT_MESSAGE_OPTIONS: frozenset[str] = frozenset({"-m", "--message", "-F", "--file"})
#: gh options whose value is text.
_GH_TEXT_OPTIONS: frozenset[str] = frozenset({"--body", "--title", "-b", "-t"})
#: Commands that run what they read on standard input or are handed as operands.
_INPUT_RUNNERS: frozenset[str] = frozenset({"xargs", "parallel"})
#: A command named by a variable or a substitution (``$f p``): it may be the helper.
_COMPUTED_VERB = re.compile(r"\$[\w{]|" + re.escape(SUBSTITUTION_WORD) + "$")
#: Shell options whose value is the next word, so that word is not the script.
_SHELL_OPTIONS_WITH_VALUE: frozenset[str] = frozenset(
    {"-o", "-O", "+o", "+O", "--rcfile", "--init-file"}
)
#: A shell option cluster with ``s`` reads the script from stdin (``sh -s``, ``bash -es``).
_STDIN_SHELL_OPTION = "s"
#: ``NAME=value`` naming the helper, such as ``GIT_EDITOR=<helper> git commit``.
_ASSIGNMENT_NAMING_HELPER = re.compile(
    r"(?:^|[\s;&|(`])[A-Za-z_][A-Za-z0-9_]*=\S*" + re.escape(_MKPLAN_NAME)
)


def runs_new_plan(command: str, depth: int = 0) -> bool:
    """Whether ``command`` runs the plan scaffolder to make a new plan (#1058).

    The reading fails CLOSED. A command that names the helper counts as a run unless
    every mention sits in a known TEXT position: a ``git commit``/``tag``/``merge``
    message value, a file or pattern of a git command that reads or stages, a ``gh``
    body or title, an awk program that runs nothing, or an operand of a command whose
    operands are all text (``echo``, ``cat``, ``grep``, a ``teamchat`` body). A
    mention anywhere else, in an assignment's value, or in a command that also runs a
    shell script, a stdin shell, ``xargs`` or ``parallel`` is a run. The code a shell
    is handed (``bash -c '...'``) is read the same way. A run of the helper itself
    makes no plan only as the helper reads it: ``-h``/``--help`` as its sole
    argument, ``--journal`` as its first.
    """
    if _MKPLAN_NAME not in command:
        return False
    if depth > _MAX_NESTED_SHELLS or _ASSIGNMENT_NAMING_HELPER.search(command):
        return True
    for lift in (False, True):
        commands = simple_commands(command, known_verbs=_MKPLAN_VERBS, lift=lift)
        if any(_runs_other_code(simple) for simple in commands):
            return True
        for simple in commands:
            code = nested_command_strings(simple)
            if _runs_the_helper(simple, code):
                return True
            if any(runs_new_plan(text, depth + 1) for text in code):
                return True
    return False


def _makes_no_plan(arguments: tuple[str, ...]) -> bool:
    """Whether the helper, given ``arguments``, takes its help or journal path."""
    if len(arguments) == 1 and arguments[0] in _HELP_FLAGS:
        return True
    return bool(arguments) and arguments[0] == _JOURNAL_FLAG


def _shell_script(simple: SimpleCommand) -> str | None:
    """The script operand a shell is given, past its options; None when it reads stdin."""
    skip_next = False
    for operand in simple.file_operands:
        if skip_next:
            skip_next = False
        elif operand in _SHELL_OPTIONS_WITH_VALUE:
            skip_next = True
        elif operand.startswith("-") and not operand.startswith("--"):
            if _STDIN_SHELL_OPTION in operand:
                return None
        elif not operand.startswith(("-", "+")):
            return operand
    return None


def _is_the_helper(word: str) -> bool:
    return word.rsplit("/", 1)[-1] == _MKPLAN_NAME


def _runs_other_code(simple: SimpleCommand) -> bool:
    """A command not known here: a script or stdin shell, xargs, parallel, a computed name.

    In a command that names the helper anywhere, its name may reach such a command by
    a file or a pipe (``echo ... | tee f && bash f``), so that counts as a run.
    """
    wrapped = simple.words[peel_command_wrappers(simple.words)[1] :][:1]
    named = (simple.verb, *(word.strip("\"'").rsplit("/", 1)[-1] for word in wrapped))
    if simple.verb in _INPUT_RUNNERS or any(_COMPUTED_VERB.match(name) for name in named):
        return True
    if simple.verb not in SHELL_INTERPRETERS or nested_command_strings(simple):
        return False
    script = _shell_script(simple)
    return script is None or not _is_the_helper(script)


def _runs_the_helper(simple: SimpleCommand, code: list[str]) -> bool:
    """Whether one simple command runs the helper, past a run that makes no plan."""
    if simple.verb == _MKPLAN_NAME:
        return not _makes_no_plan(simple.file_operands)
    mentions = [index for index, op in enumerate(simple.operands) if _MKPLAN_NAME in op]
    if not mentions:
        return False
    if simple.verb in SHELL_INTERPRETERS:
        if code:
            # The code is read by the caller; the name anywhere else (``$0``) is a run.
            return any(simple.operands[index] not in code for index in mentions)
        if simple.file_operands[:1] == ("-n",) and _is_the_helper(simple.file_operands[-1]):
            return len(simple.file_operands) != 2
        script = _shell_script(simple)
        if script is None:
            return True
        rest = simple.file_operands[simple.file_operands.index(script) + 1 :]
        return not _makes_no_plan(rest)
    return not all(_in_text_position(simple, index) for index in mentions)


def _in_text_position(simple: SimpleCommand, index: int) -> bool:
    """Whether operand ``index`` of ``simple`` is text the command never runs."""
    if simple.verb in _PLAIN_TEXT_VERBS:
        return True
    operand = simple.operands[index]
    if simple.verb in _FILE_READER_VERBS:
        return not operand.startswith("-")
    if simple.verb in _AWK_VERBS:
        # An option other than the field separator hands awk a value or a program.
        return not operand.startswith("-") and not any(
            (word.startswith("-") and not word.startswith("-F"))
            or _AWK_RUNS_CODE.search(word.replace("||", ""))
            for word in simple.file_operands
        )
    previous = simple.operands[index - 1] if index else ""
    if simple.verb == "git":
        subcommand = git_subcommand(simple)
        if (
            subcommand in _GIT_FILE_SUBCOMMANDS
            and not operand.startswith("-")
            and subcommand in simple.operands[:index]
        ):
            return True
        return subcommand in _GIT_MESSAGE_SUBCOMMANDS and _is_value_of(
            operand, previous, _GIT_MESSAGE_OPTIONS
        )
    if simple.verb == "gh":
        return _is_value_of(operand, previous, _GH_TEXT_OPTIONS)
    return False


def _is_value_of(operand: str, previous: str, options: frozenset[str]) -> bool:
    """Whether ``operand`` is the value of one of ``options`` (``-m X`` or ``--message=X``)."""
    if previous in options:
        return True
    return any(operand.startswith(f"{option}=") for option in options if option.startswith("--"))


#: How many (session, repository) pairs are remembered before the memory starts afresh.
_MAX_FOREIGN_TOLD = 256
#: #780: the dispatches that still pass over the cap, so a review or diagnosis has a route.
_READ_ONLY_ROUTE = (
    "A dispatch with no worktree isolation still passes when the agent cannot write: "
    f"the built-in {', '.join(sorted(READ_ONLY_BUILTIN_TYPES))} type, or a project agent "
    "in .claude/agents/ whose tools are only "
    f"{', '.join(READ_ONLY_TOOL_NAMES)} and Bash; so does any non-isolated dispatch "
    "while an authorised release is in flight."
)


def _placed_creations(command: str) -> list[Creation]:
    """The branches ``command`` creates, each folder read with the variables it sets (#1078)."""
    creations = created_branches(command)
    known = known_variables(command) if creations and "$" in command else {}
    if not known:
        return creations

    def filled(word: str) -> str:
        value = substitute_known_variables(word, known) if "$" in word else None
        return word if value is None else value

    return [
        replace(
            creation,
            invocation=replace(
                creation.invocation,
                directory=tuple(
                    None if step is None else filled(step) for step in creation.invocation.directory
                ),
                global_options=tuple(map(filled, creation.invocation.global_options)),
            ),
        )
        for creation in creations
    ]


class BranchCreationGuardHandler(PreToolUseHandlerBase):
    """Hold the open work branches to ``branches.wip.cap`` (the deny starts ``wip.creation_grace``
    past it, so at a grace of 0 at the cap; below that it warns); warn on likely duplicates."""

    #: The refusal names no way to switch the guard off.
    advertises_disable = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.BRANCH_CREATION_GUARD,
            priority=Priority.BRANCH_CREATION_GUARD,
            tags=[HandlerTag.WORKFLOW, HandlerTag.GIT, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        self._branches: BranchesConfig = BranchesConfig()
        self._project_root_override: Path | None = None
        #: The (directory, name) creations the current call judged, for the ledger write.
        self._created: list[tuple[Path, str]] = []
        #: The (directory, name, proof) rescues the current call admitted, to be recorded.
        self._rescued: list[tuple[Path, str, RescueProof]] = []
        #: The directories of other repositories the current call makes a branch in.
        self._foreign: list[Path] = []
        #: The (session, repository) pairs already told that no cap applies there.
        self._foreign_told: set[tuple[str, str]] = set()
        self._rule = Rule(
            rule_id=RuleID.BRANCH_WIP_CAP,
            blocked="creating a branch while the open work branches are past `branches.wip.cap` "
            "plus `wip.creation_grace` (it only warns below that point, so with a grace of 0 "
            "it denies at the cap)",
            why="Work that is started and never finished piles up as branches nobody "
            "returns to; the cap makes an agent finish before it starts",
            fix=f"Finish (merge) one of the listed branches, {POOL_PARK_CLAUSE}, or delete it "
            f"({POOL_DELETE_CONDITION}); only then start new work. {VALID_ROUTES}",
            verbose=(
                "WHY:\n"
                "  Every open branch is work someone must finish, park or delete.\n"
                "  The list below puts the cheapest to close first: only a branch the\n"
                "  default holds by ancestry is merged and carries its delete command;\n"
                "  patch-equivalent work is open and counts toward the cap."
            ),
        )
        self._dormant_rule = Rule(
            rule_id=RuleID.BRANCH_DORMANT,
            blocked="creating a branch while an unparked, unmerged branch is at the "
            "`branches.dormancy` block stage and the open pool is over `branches.wip.cap` "
            "(under that cap it only warns)",
            why="A branch nobody has touched for weeks is work that is being forgotten; "
            "new work waits until each one is finished, parked or deleted",
            fix=f"Merge it, {POOL_PARK_CLAUSE} (`hooks-daemon branch-park <name> --reason ...`), "
            f"or `delete-branch` it ({POOL_DELETE_CONDITION}). {VALID_ROUTES}",
            verbose=(
                "WHY:\n"
                "  Dormancy ages a branch from its tip's commit date. Parked and merged\n"
                "  branches never trip it; `dormancy.mode: warn` stops at the noisy stage."
            ),
        )
        self._parked_rule = Rule(
            rule_id=RuleID.BRANCH_PARKED_POOL,
            blocked="creating a branch while the parked pool is past `branches.parked.cap` "
            "(at the cap itself it only warns) or holds a branch parked past `branches.parked.max_age_days`",
            why="Parking is a pause, not a place to leave work for ever; an un-cleared "
            "park is dormant work with a reason attached",
            fix=f"Merge it, `branch-park <name> --clear`, delete it ({POOL_DELETE_CONDITION}), "
            f"or re-park it with a NEW reason (a same-reason re-park is refused). {VALID_ROUTES}",
            verbose=(
                "WHY:\n"
                "  A park commit ages the branch from the day it was written. The list\n"
                "  below shows each parked branch with the commands that clear it."
            ),
        )
        self._merged_rule = Rule(
            rule_id=RuleID.BRANCH_MERGED_POOL,
            blocked="creating a branch while the open pool is over `branches.wip.cap` and the "
            "merged pool is past `branches.merged.cap` or holds an unkept merged branch "
            "(otherwise it only warns)",
            why="A merged branch is finished work: it is deleted, or kept on purpose with a "
            "reason, so merged branches never pile up unexplained",
            fix="Run the `branch-sweep --clean` line below (it deletes only what its proof shows "
            f"loses nothing; a branch it will not delete goes through `{VOTE_REQUEST_LINE}`; "
            "your own assertion never counts), or keep a branch with "
            f"`branch-keep <name> --reason ...`. {VALID_ROUTES}",
            verbose=(
                "WHY:\n"
                "  An unkept merged branch is stale from day 0; a keep lapses after\n"
                "  `branches.merged.max_age_days`. A branch a worktree holds is not stale."
            ),
        )
        self._single_branch_rule = Rule(
            rule_id=RuleID.BRANCH_SINGLE_BRANCH_MODE,
            blocked="creating a named branch in a `branches.mode: single-branch` repository",
            why="This repository's workflow is to commit on the default branch and push; "
            "a named branch is the branching the workflow exists to avoid",
            fix="commit on the default branch and push; for parallel sub-agent work dispatch "
            'the Agent with `isolation: "worktree"`, whose branch lands on the default branch',
            verbose=(
                "WHY:\n"
                "  `branches.mode: single-branch` declares a repository with no feature\n"
                "  branches and no pull requests. Only the daemon-made worktree branch of an\n"
                "  isolated sub-agent is allowed, and it must land on the default branch."
            ),
        )
        self._rescue_cap_rule = Rule(
            rule_id=RuleID.BRANCH_RESCUE_CAP,
            blocked="a staged-only rescue creation past `branches.rescue.staged_cap` standing "
            "rescues, while a pool refuses the creation",
            why="A rescue only puts work under a ref; standing rescues are bounded so a "
            "rescue can never be a way around the open-branch limit",
            fix="Land or vote one of the standing rescues (see `branch-preflight`); a rescue "
            "also ends at its first new commit or after `branches.rescue.max_age_hours`",
            verbose=(
                "WHY:\n"
                "  A commit only a reflog holds has no cap. Staged work in a detached worktree\n"
                "  is counted: each such rescue stands until its first new commit or its window."
            ),
        )
        self._rules_by_id: dict[str, Rule] = {
            RuleID.BRANCH_RESCUE_CAP: self._rescue_cap_rule,
            RuleID.BRANCH_DORMANT: self._dormant_rule,
            RuleID.BRANCH_PARKED_POOL: self._parked_rule,
            RuleID.BRANCH_MERGED_POOL: self._merged_rule,
        }
        self._formatter = RuleFormatter()
        self._new_work_lines: list[str] = []

    def get_rules(self) -> list[Rule]:
        """Return the Rules backing this handler's deny paths."""
        return [
            self._rule,
            self._dormant_rule,
            self._parked_rule,
            self._merged_rule,
            self._single_branch_rule,
            self._rescue_cap_rule,
        ]

    def _project_root(self) -> Path:
        if self._project_root_override is not None:
            return self._project_root_override
        try:
            return ProjectContext.project_root()
        except RuntimeError:
            logger.debug("ProjectContext not initialised; no labels snapshot for the guard")
            return Path.cwd()

    @staticmethod
    def _is_isolated_dispatch(hook_input: dict[str, Any]) -> bool:
        if hook_input.get(HookInputField.TOOL_NAME) not in SUBAGENT_DISPATCH_TOOL_NAMES:
            return False
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        return isinstance(tool_input, dict) and (
            tool_input.get(_ISOLATION_KEY) == _ISOLATION_WORKTREE
        )

    def _is_admitted_removal_vote(self, hook_input: dict[str, Any]) -> bool:
        """True for a removal-vote dispatch the reject dispatch gate would admit.

        The vote is the route for clearing an over-cap pool, so the cap must not refuse
        it (#747, #712). The judgement is the gate's own; it writes nothing, the gate
        records the dispatch when it runs.
        """
        if not self._vote_gate_enabled():
            return False
        return BranchRejectDispatchGateHandler(self._branches).would_admit(hook_input)

    def _vote_gate_enabled(self) -> bool:
        """Whether the registry runs the reject dispatch gate under this project's config.

        With the gate off nothing records a vote's dispatch, so its verdict never counts
        and the vote must not be waved through the cap. An unreadable config reads as
        the defaults, as the registry's own fallback does.
        """
        try:
            config = load_config_cached(self._project_root() / ".claude" / "hooks-daemon.yaml")
        except (ValidationError, OSError, ValueError, RuntimeError) as exc:
            logger.debug("branch_creation_guard: config unavailable: %s", exc)
            config = default_config()
        return handler_is_enabled(
            build_handler_config_mapping(config).get("pre_tool_use"),
            HandlerID.BRANCH_REJECT_DISPATCH_GATE.config_key,
            BranchRejectDispatchGateHandler.TAGS,
            default_enabled=True,
        )

    def _is_new_work(self, hook_input: dict[str, Any]) -> bool:
        """A sub-agent dispatch that can create a branch, or a command that scaffolds a plan.

        A dispatch of a read-only agent type without worktree isolation creates no
        branch and is not new work (Plan 00665 G9a); an unknown type still counts.
        Nor is a non-isolated dispatch while an authorised release is in flight (#780):
        the release is what relieves the pool, so its agents must run. An isolated one
        gets a branch of its own and still counts.
        """
        if hook_input.get(HookInputField.TOOL_NAME) in SUBAGENT_DISPATCH_TOOL_NAMES:
            return (
                dispatch_may_create_branch(hook_input, self._project_root())
                and not self._is_admitted_removal_vote(hook_input)
                and (
                    self._is_isolated_dispatch(hook_input)
                    or release_in_flight_reason(self._project_root()) is None
                )
            )
        command = get_bash_command(hook_input)
        return command is not None and runs_new_plan(command)

    def _over_cap_lines(self, hook_input: dict[str, Any]) -> list[str]:
        """Why new work is refused: the open pool is at its refusal point (block mode); else none.

        The open pool alone, by the count and threshold a branch creation and
        ``branch-preflight`` use (``cap + creation_grace``); no other pool refuses new work.
        Counted from git on every call. A repository that cannot be read refuses nothing here;
        the creation verdict reports its own failure.
        """
        try:
            labels = read_labels(self._project_root() / LABELS_RELATIVE_PATH)
            verdict = new_work_verdict(self._pool_cwd(hook_input), self._branches, labels=labels)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="branch_creation_guard: the open pool could not be counted; "
                "nothing is refused for being over the cap",
                level=logging.WARNING,
            )
            return []
        if verdict.decision != "deny":
            return []
        return [
            "Starting new work (a sub-agent dispatch or a new plan) is refused while the open "
            "pool is full; every other tool call still passes.",
            *verdict.lines,
            f"{_READ_ONLY_ROUTE} {VALID_ROUTES}",
        ]

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """A git command that creates a branch, an isolated dispatch, or new work over the cap."""
        self._new_work_lines = (
            self._over_cap_lines(hook_input) if self._is_new_work(hook_input) else []
        )
        if self._new_work_lines:
            return True
        if self._is_isolated_dispatch(hook_input):
            return True
        command = get_bash_command(hook_input)
        return command is not None and bool(created_branches(command))

    def _is_foreign(self, directory: Path) -> bool:
        """True when ``directory`` belongs to another repository than the project (#614).

        A nested clone of a different repository has pools of its own, never this
        project's. Either side unreadable counts as the project, so the guard still judges.
        """
        ours = self._common_dir(self._project_root())
        theirs = self._common_dir(directory)
        return ours is not None and theirs is not None and theirs != ours

    def _foreign_advisories(self, hook_input: dict[str, Any]) -> list[str]:
        """What a session is told once about each other repository it makes a branch in (#1112)."""
        session = str(hook_input.get(HookInputField.SESSION_ID) or "")
        lines: list[str] = []
        for directory in self._foreign:
            told = (session, str(self._common_dir(directory)))
            if told in self._foreign_told:
                continue
            if len(self._foreign_told) >= _MAX_FOREIGN_TOLD:
                self._foreign_told.clear()
            self._foreign_told.add(told)
            root = self._project_root()
            inside = path_is_relative_to(directory, root)
            shown = path_relative_to(directory, root) if inside else directory
            lines.append(
                f"`{shown}` is another repository: its branches are not counted here, and this "
                "project's branch caps do not apply there. Keep to that repository's own rules, "
                "and finish or remove what you create in it."
            )
        return lines

    def _pool_cwd(self, hook_input: dict[str, Any]) -> Path:
        """The directory whose pools new work is counted against: the project's own.

        The session's cwd when it is in this repository (or unreadable), else the
        project root: an agent dispatched from inside a nested clone is still this
        project's work.
        """
        cwd = Path(str(hook_input.get(HookInputField.CWD) or self._project_root()))
        return self._project_root() if self._is_foreign(cwd) else cwd

    def _verdicts(self, hook_input: dict[str, Any]) -> list[CreationVerdict]:
        cwd = Path(str(hook_input.get(HookInputField.CWD) or self._project_root()))
        labels = read_labels(self._project_root() / LABELS_RELATIVE_PATH)
        if self._is_isolated_dispatch(hook_input):
            cwd = self._pool_cwd(hook_input)
            tool_input = hook_input.get(HookInputField.TOOL_INPUT) or {}
            name = tool_input.get(_NAME_KEY)
            return [
                creation_verdict(
                    cwd,
                    self._branches,
                    name if isinstance(name, str) and name else None,
                    labels=labels,
                    name_is_branch=False,
                )
            ]
        verdicts: list[CreationVerdict] = []
        command = get_bash_command(hook_input) or ""
        # One branch per command may join a stack at the cap: a second one is judged before the
        # first exists, so git cannot show that the two share a start (GitHub #1169).
        first = True
        for creation in _placed_creations(command):
            directory = self._creation_directory(creation.invocation, cwd)
            if self._is_foreign(directory):
                self._foreign.append(directory)
                continue
            if self._is_authorised_release(creation.name):
                continue
            verdict = creation_verdict(
                directory,
                self._branches,
                creation.name,
                labels=labels,
                rescue=self._rescue_source(directory, creation, command),
                start=(
                    certain_start(
                        directory, creation, earlier=self._earlier_runs(creation, command)
                    )
                    if first
                    else None
                ),
            )
            first = False
            verdicts.append(verdict)
            if creation.name:
                self._created.append((directory, creation.name))
                if verdict.rescue is not None:
                    self._rescued.append((directory, creation.name, verdict.rescue))
        return verdicts

    def _rescue_source(
        self, directory: Path, creation: Creation, command: str
    ) -> Callable[[], RescueProof | RescueRefusal]:
        """The rescue proof for one creation, made only if a pool refuses it (#821)."""
        return lambda: self._proof_for(directory, creation, command)

    @staticmethod
    def _earlier_runs(creation: Creation, command: str) -> list[GitInvocation]:
        """The git runs of ``command`` that stand before ``creation``."""
        return [
            run for run in git_invocations(command) if run.position < creation.invocation.position
        ]

    def _proof_for(
        self, directory: Path, creation: Creation, command: str
    ) -> RescueProof | RescueRefusal:
        """The proof for one creation of ``command``, judged with what runs before it.

        An earlier git step that can move HEAD refuses a HEAD-relative start point, and a
        command admits one rescue per proven commit (per worktree for the staged case).
        """
        earlier = self._earlier_runs(creation, command)
        outcome = rescue_proof(directory, creation, self._branches, earlier=earlier)
        if isinstance(outcome, RescueProof) and any(
            taken.kind is outcome.kind
            and taken.commit == outcome.commit
            and (outcome.kind is RescueKind.COMMIT or where == directory)
            for where, _name, taken in self._rescued
        ):
            return RescueRefusal(
                RescueCheck.ALREADY_RESCUED,
                f"{outcome.commit[:12]} is already rescued by an earlier branch of this "
                "command; one rescue covers one commit",
                None,
                True,
            )
        return outcome

    def _rescue_failure(self) -> str | None:
        """Record each rescue the call admitted; the first failure, else None.

        The record is what keeps the branch out of the pools and bounds the rescue, so a
        rescue that cannot be recorded is not admitted.
        """
        for directory, name, proof in self._rescued:
            try:
                record_rescue(directory, name, proof, self._branches)
            except RescueRecordError as exc:
                return (
                    f"`{name}` passed as a rescue but the rescue record could not be "
                    f"written ({exc}); the creation is refused."
                )
        return None

    def _ledger_failure(self) -> str | None:
        """Ledger each allowed creation under a reserved name; the first failure, else None."""
        for directory, name in self._created:
            failure = ledger_reserved_creation(directory, self._branches, name)
            if failure is not None:
                return failure
        return None

    def _is_authorised_release(self, name: str | None) -> bool:
        """True when on-disk release state authorises creating ``release/<version>`` (C3)."""
        reason = authorised_release_reason(self._project_root(), name, int(time.time() * 1000))
        if reason is not None:
            logger.info("branch_creation_guard: %s is exempt: %s", name, reason)
        return reason is not None

    @staticmethod
    def _creation_directory(run: GitInvocation, cwd: Path) -> Path:
        """The directory a git run acts in, or ``cwd`` when it cannot be placed."""
        return cwd if placement_problem(run, cwd) else invocation_directory(run, cwd)

    def _unplaced_lines(self, hook_input: dict[str, Any]) -> list[str]:
        """What a refusal adds when a creation's folder is not known: whose pool it counted."""
        if self._is_isolated_dispatch(hook_input):
            return []
        cwd = Path(str(hook_input.get(HookInputField.CWD) or self._project_root()))
        for creation in _placed_creations(get_bash_command(hook_input) or ""):
            problem = placement_problem(creation.invocation, cwd)
            if problem is not None:
                return [
                    f"The folder this branch is made in could not be placed ({problem}), so "
                    "this project's branches were counted. For a branch in another repository, "
                    "run the command with that folder's path written out."
                ]
        return []

    def _practice_advisories(self, hook_input: dict[str, Any]) -> list[str]:
        """Branch-practice advice for a git command: recovery-copy names, nested worktrees."""
        if self._is_isolated_dispatch(hook_input):
            return []
        cwd = Path(str(hook_input.get(HookInputField.CWD) or self._project_root()))
        lines: list[str] = []
        for creation in _placed_creations(get_bash_command(hook_input) or ""):
            advice = recovery_copy_advisory(creation.name)
            if advice is not None:
                lines.append(advice)
            if creation.route == ROUTE_WORKTREE:
                target = worktree_add_path(creation.invocation.arguments)
                directory = self._creation_directory(creation.invocation, cwd)
                nested = nested_worktree_advisory(directory, target) if target else None
                if nested is not None:
                    lines.append(nested)
        return lines

    @staticmethod
    def _common_dir(directory: Path) -> Path | None:
        """The repository ``directory`` belongs to (its git common dir), or None if unreadable."""
        result = run_git(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return Path(result.stdout.strip()).resolve()

    def _single_branch_refusals(self, hook_input: dict[str, Any]) -> list[str]:
        """The new work-branch names a Bash command creates in this repository.

        A creation in another repository, the default branch and a name already in
        ``refs/heads`` (a reset) are not refused; a protected, line or exempt name
        is judged like any other. A directory git cannot read is refused: the mode
        fails closed, as feature mode's pools do.
        """
        cwd = Path(str(hook_input.get(HookInputField.CWD) or self._project_root()))
        ours = self._common_dir(self._project_root())
        refused: list[str] = []
        command = get_bash_command(hook_input) or ""
        for creation in _placed_creations(command):
            directory = self._creation_directory(creation.invocation, cwd)
            theirs = self._common_dir(directory)
            if ours is not None and theirs is not None and theirs != ours:
                continue
            name = creation.name
            if name and theirs is not None:
                exists = run_git(directory, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")
                default = resolve_default_branch(self._branches, directory)
                if exists.returncode == 0 or name == default:
                    continue
                # A rescue only puts existing work under a ref: the expiry makes it land.
                proof = self._proof_for(directory, creation, command)
                if isinstance(proof, RescueProof):
                    self._rescued.append((directory, name, proof))
                    continue
            refused.append(name or "a new branch")
        return refused

    def _single_branch_verdict(self, hook_input: dict[str, Any]) -> GatingResult:
        """Single-branch mode: an isolated dispatch passes, a new work branch here is refused."""
        if self._is_isolated_dispatch(hook_input):
            return GatingResult(decision=Decision.ALLOW)
        self._rescued = []
        refused = self._single_branch_refusals(hook_input)
        if not refused:
            failure = self._rescue_failure()
            if failure is not None:
                reason = "\n".join(
                    [self._formatter.headline(self._single_branch_rule), "", failure]
                )
                return GatingResult(decision=Decision.DENY, reason=reason)
            return GatingResult(decision=Decision.ALLOW)
        reason = "\n".join(
            [
                self._formatter.headline(self._single_branch_rule),
                "",
                f"Refused: {', '.join(f'`{name}`' for name in refused)}.",
                *self._unplaced_lines(hook_input),
            ]
        )
        return GatingResult(decision=Decision.DENY, reason=reason)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny at the cap in block mode; otherwise allow with any warning lines."""
        if self._branches.single_branch:
            return self._single_branch_verdict(hook_input)
        if self._new_work_lines:
            preflight = daemon_cli_command_for_docs("branch-preflight")
            reason = "\n".join(
                [
                    self._formatter.headline(self._rule),
                    "",
                    *self._new_work_lines,
                    f"Re-check every blocker and its fix at any time: `{preflight}`",
                ]
            )
            return GatingResult(decision=Decision.DENY, reason=reason)
        self._created = []
        self._rescued = []
        self._foreign = []
        verdicts = self._verdicts(hook_input)
        lines = [line for verdict in verdicts for line in verdict.lines]
        advice = self._practice_advisories(hook_input)
        worst = max(
            (verdict.decision for verdict in verdicts), key=_SEVERITY.__getitem__, default="allow"
        )
        if worst == "deny":
            denying = next(verdict for verdict in verdicts if verdict.decision == "deny")
            rule = self._rules_by_id.get(denying.rule_id or "", self._rule)
            preflight = daemon_cli_command_for_docs("branch-preflight")
            reason = "\n".join(
                [
                    self._formatter.headline(rule),
                    "",
                    *lines,
                    *self._unplaced_lines(hook_input),
                    f"Re-check every blocker and its fix at any time: `{preflight}`",
                ]
            )
            return GatingResult(decision=Decision.DENY, reason=reason)
        failure = self._rescue_failure() or self._ledger_failure()
        if failure is not None:
            reason = "\n".join([self._formatter.headline(self._rule), "", failure])
            return GatingResult(decision=Decision.DENY, reason=reason)
        lines += self._foreign_advisories(hook_input)
        return GatingResult(decision=Decision.ALLOW, context=list(dict.fromkeys([*lines, *advice])))

    def get_claude_md(self) -> str | None:
        return (
            "## branch_creation_guard — three branch pools, each capped\n\n"
            "Creating a branch (`git switch -c`, `checkout -b`, `branch <name>`, "
            '`worktree add`, `scripts/setup_worktree.sh <name>`, or an Agent dispatch with `isolation: "worktree"`) is '
            "denied while a pool is full: OPEN work at `branches.wip.cap` plus "
            "`branches.wip.creation_grace` (below that it only warns, so with a grace of 0 it "
            "denies at the cap, except one branch per command that joins a stack within "
            "`branches.wip.stack_max_depth` and so leaves the count as it is; the stop gate holds a stop only past the same point, and "
            "session start carries the pressure), PARKED "
            "branches past `branches.parked.cap` (or one parked past "
            "`branches.parked.max_age_days`), MERGED branches past `branches.merged.cap` "
            "(at either cap itself it only warns; or one unkept or kept past `branches.merged.max_age_days`). Each pool "
            "has `mode: block|warn|off`. Merge an open branch, or delete it only when the guard proves "
            f"nothing is lost or the three votes agreed (`{VOTE_REQUEST_LINE}`); "
            "parking is a short, bounded "
            "pause. Clear a park with `branch-park <name> --clear` or re-park with a NEW reason; "
            "clear merged branches with `branch-sweep --clean` or keep one with "
            "`branch-keep <name> --reason ...`. `branch-preflight [name]` (read-only) lists "
            "every pool that blocks a creation right now with its exact fix; the deny "
            "prints the same report. A branch vote 3 kept (`complete`) is completion work: it "
            "counts as open work, is named until its work is cited "
            "(`branch-reject cite <name> --work 'Plan NNNNN Task X.Y'`), and is named again "
            "once overdue. Bot-owned branches (`branches.bot_owned`) "
            "are in no pool. A name already in `refs/heads` is a "
            "reset, never a creation. A name close to an existing branch's draws a "
            "duplicate warning naming it; that never blocks. Advisory only: a branch named "
            "like a recovery copy (`rescue/*`, `recovery/*`, `backup/*`, `*-rescue`, "
            "`*-backup`) is told to merge its work or file it for the no-value vote "
            f"(`{VOTE_REQUEST_LINE}`), since no backup is kept; a worktree created inside "
            "another worktree is told the main checkout is where it is created, never "
            "nested; a branch made in another repository inside the project (a submodule, a "
            "clone) is not counted, and that is said once a session. Starting new work is refused by the OPEN pool alone, at the same count "
            "as a branch creation (block mode: `branches.wip.cap` plus `wip.creation_grace`): "
            "any Agent/Task dispatch and a new plan (`mkplan.bash`, not `--journal`). The "
            "parked and merged pools, dormancy and the ledger refuse a branch creation only. "
            "`branch-preflight` prints the open-pool count the verdict used. Remote-tracking "
            "refs count (a stale one, its branch gone from the remote, until "
            "`git fetch --prune <remote>`). Every other tool call passes. "
            "With `branches.mode: single-branch` there "
            "are no pools: every named creation is denied (`R-BRANCH-SINGLE-BRANCH-MODE`) "
            "and only an isolated Agent dispatch is allowed. A rescue passes every pool and "
            "single-branch mode: a branch (`switch -c`, `checkout -b`, `branch <n> <sha>`) "
            "that only puts work under a ref, proved from git (no ref holds the commit, a "
            "worktree's detached HEAD or reflog keeps it, its patch is not on the default "
            "branch or a declared line; or tracked changes in a detached linked worktree, "
            "capped by `branches.rescue.staged_cap`). It ends at its first new commit or "
            "`branches.rescue.max_age_hours`, then counts as open work. `worktree add -b` "
            "is not a rescue route."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the branch creation guard."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="resetting an existing branch is not a creation",
                command="bash -n -c 'git branch -f main main'",
                dispatch_as_bash=True,
                description="A name already in refs/heads is never counted against the cap",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="bash -n -c only parses the command, never executes it",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="an uncited kept branch is named at creation",
                command="git switch -c acceptance-kept-new",
                description=(
                    "A branch vote 3 kept (a completion record) whose work is not yet cited "
                    "to a plan task or issue is named as 'kept, no completion work' with the "
                    "cite command (Plan 00637 D7). The decision follows the live pools; the "
                    "kept line appears either way"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[
                    r"acceptance-kept-probe: kept, no completion work",
                    r"branch-reject cite acceptance-kept-probe",
                ],
                safety_notes="Never run: the harness cannot produce it",
                test_type=TestType.ADVISORY,
                harness_cannot_produce=(
                    "A kept branch must hold unmerged work, which real cleanup cannot remove "
                    "under the ancestry-only delete rule. Covered by the TestKeptBranches "
                    "unit tests"
                ),
            ),
            AcceptanceTest(
                title="a named branch is refused in a single-branch repository",
                command="git switch -c acceptance-single-branch",
                description=(
                    "With branches.mode: single-branch every named creation is denied under "
                    "R-BRANCH-SINGLE-BRANCH-MODE, pointing at commit-and-push and an isolated "
                    "Agent dispatch (Plan 00654)"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"R-BRANCH-SINGLE-BRANCH-MODE",
                    r"commit on the default branch",
                ],
                safety_notes="Never run: the harness cannot produce it",
                test_type=TestType.BLOCKING,
                harness_cannot_produce=(
                    "This repository runs branches.mode: feature-branch, and a session cannot "
                    "switch the mode. Covered by test_branch_creation_single_branch.py and the "
                    "Plan 00654 client-mode probe in a single-branch fixture"
                ),
            ),
        ]
