"""Deny writes whose target is named outside the repository root (Plan 00333).

Every other path rule in this daemon is expressed in repo-relative coordinates,
and the absolute-to-relative conversion **is** the containment test. When that
conversion fails the verdict is uniformly *allow*: ``markdown_organization``
catches the ``ValueError`` and returns ``False``, ``sensitive_content`` comments
*"Outside the project root: not ours to judge"*, and six more do the same. So a
markdown file at the repo root is denied for being in the wrong location while
the identical file at ``/tmp/notes.md`` is silently permitted — it left the
coordinate system the rules are defined in, so nothing judges it. Reproducing it
showed ``handlers_matched=[]``: not one handler even considered the write.

The harm is durability, not tidiness. A container's temp directory is ephemeral
while the repository is usually a bind mount, so anything written there is lost
on restart, invisible to git and outside review. The project already held this
position in three places before it was ever a rule -- ``daemon/paths.py`` keeps
runtime files in ``untracked/`` *"not /tmp, to prevent security
vulnerabilities"*, the ``echd-capture`` helper prefers ``untracked/scratch`` and
calls the temp directory a *"last resort"*, and ``worktree_seed_suggestions``
calls ``untracked/`` *"this daemon's own scratch convention"*. The tools obeyed
it; the agent, for whom it was never a rule, did not.

**Two boundaries are deliberate.**

*Named targets only.* A PreToolUse hook receives a command string, not syscalls,
so it cannot see a library's temp file and must not pretend to. Measured on the
container that prompted this plan: of 324 MB in ``/tmp``, 308 MB was pytest's
own ``tmp_path`` tree and 2,415 of 2,834 entries were zero-length ``uv`` lock
files. A guard fighting uv, pytest, pyright, node and semgrep would be switched
off within a day, and a guard that is switched off protects nothing.

*Writes only.* Blocking reads would break diagnosis and gain nothing durable.

This handler does NOT change ``markdown_organization``. That handler's
out-of-root early return is correct for its own premise -- markdown
*organisation* has nothing to say about a file that is not in the project --
and is pinned by its own tests. Containment is a separate premise, so it gets a
separate handler rather than weakening an existing one to make room.
"""

import json
import logging
import shlex
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, NamedTuple

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tags import HandlerTag
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_ttl import scratch_root_for
from claude_code_hooks_daemon.core.utils import (
    bash_text_for_shlex,
    expand_home,
    get_bash_command,
    is_device_path,
    needs_expansion,
    scan_bash_write_destinations,
    scan_bash_write_targets,
    split_heredocs,
    substitute_cwd_expansions,
)
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.claude_config import claude_config_dir, session_config_dir
from claude_code_hooks_daemon.utils.command_evasion import strip_reserved_word_prefix
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import SimpleCommand, simple_commands
from claude_code_hooks_daemon.utils.git_facts import landing_directories
from claude_code_hooks_daemon.utils.git_invocation_directory import placed_moves
from claude_code_hooks_daemon.utils.git_repo import meta_worktree_for_checkout
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.realpath import has_symlink_loop, realpath
from claude_code_hooks_daemon.utils.scratch_dir import (
    SCRATCH_LIFECYCLE_GUIDANCE,
    acceptance_path,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    VariableStates,
    body_may_run,
    heredoc_consumers,
    known_variables,
    split_unquoted,
    substitute_known_variables,
    variable_states,
)

#: Repo-relative home for scratch, shared with `pipe_blocker` so the handler
#: that DENIES an out-of-repo write and the handler that RECOMMENDS a capture
#: target cannot drift into advising what the other blocks.
SCRATCH_DIR = ProjectPath.SCRATCH_DIR

#: Where Claude Code keeps its own state. Allowed by default: it is not scratch,
#: and it is not ephemeral in the setup this rule was written for -- under ccy
#: the Claude home is mapped back into the bind mount, so it has exactly the
#: durability property this guard exists to protect. An environment that does
#: NOT map it durably can refuse it via ``allow_claude_home: false``.
#:
#: This does not re-open Claude auto-memory: ``markdown_organization`` blocks
#: ``~/.claude/projects/*/memory/*.md`` on a different premise (untracked
#: knowledge bypasses review) through its own raw-string marker rule.
#: Containment asks "is it durable?", that rule asks "is it reviewable?", and a
#: path can fail the second while passing the first. Where the home is comes
#: from the shared ``claude_config_dir()`` resolver (Plan 00468 G13).

#: The harness's per-session scratchpad is allowed too, but on a different
#: footing from the Claude home: it IS ephemeral, and it is allowed anyway
#: because Claude Code's own system prompt instructs the agent to use it for
#: temporary files, so denying it made the two instructions contradict each
#: other on every session (Plan 00362 Task 1.4). The allowance is exactly the
#: directory the harness names in the hook payload (``scratchpad_dir``), never
#: a path SHAPE: a payload that carries no such field grants nothing, so the
#: rest of the temp directory stays closed and nothing is inferred. Durable
#: work still belongs in ``untracked/scratch/`` and the guidance says so.
_SCRATCHPAD_NAME = "scratchpad"

logger = logging.getLogger(__name__)


def _proven_main_scratch(root: Path) -> Path | None:
    """The main checkout's scratch when ``root`` is a linked worktree proven to share it.

    Plan 00665 S1: a worktree session's scratch is the main tree's, so writes there are inside
    what the session owns. Only a root ``scratch_root_for`` proves is returned; a fallback or a
    failure returns None, and containment stays as strict as it was.

    The allowance is the main checkout's own scratch, never where a link points: a scratch
    whose real path leaves the real main checkout grants nothing, or a link to ``/`` would
    open the whole tree. Every failure is caught here because the caller's catch-all would
    turn it into an advisory allow of the whole call, waving through a real out-of-root
    write; a failed proof must mean only "no allowance".
    """
    try:
        scratch, reason = scratch_root_for(root)
        if reason is not None:
            return None
        main_checkout = Path(realpath(scratch.parent.parent))
        resolved = Path(realpath(scratch))
    except Exception as exc:
        log_and_continue(logger, exc, reason="no main-scratch allowance without a proven root")
        return None
    if not path_is_relative_to(resolved, main_checkout):
        return None
    return None if path_is_relative_to(resolved, realpath(root)) else resolved


#: Commands whose ``-o``-style flag genuinely names an OUTPUT FILE, keyed by
#: command. Command-keyed rather than a bare flag list because ``-o`` does not
#: mean "output" everywhere: ``grep -o`` is only-matching and takes no argument
#: at all, so a blind "token after -o" rule would read grep's PATTERN as a
#: destination and deny a command that writes nothing. A wrong path is worse
#: than no path — the same contract ``get_bash_write_targets`` states.
_OUTPUT_FLAG_COMMANDS: dict[str, frozenset[str]] = {
    "curl": frozenset({"-o", "--output"}),
    "wget": frozenset({"-O", "--output-document"}),
}

#: Commands whose LAST positional argument is the destination.
_POSITIONAL_DEST_COMMANDS = frozenset({"rsync", "scp"})

#: Commands where EVERY non-flag argument is a path being created.
_ALL_ARG_DEST_COMMANDS = frozenset({"mkdir"})

#: Shells that take a command string to execute. The quoted inner command is
#: still a command, so it is re-extracted rather than treated as an opaque
#: argument — otherwise `sh -c "echo x > /tmp/y"` walks straight through.
_NESTED_SHELL_COMMANDS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_NESTED_SHELL_FLAG = "-c"
#: `eval` runs its (space-joined) arguments as a command, like a `-c` body.
_EVAL_COMMAND = "eval"
_MAX_NESTED_DEPTH = 2

#: `tar` is the awkward one: the same `-f` names the archive whether reading or
#: writing, so the file is only a DESTINATION when a create flag is present.
#: `tar -xf /tmp/a.tar` extracts FROM that path and is a read.
_ARCHIVE_COMMAND = "tar"
_ARCHIVE_CREATE_FLAGS = frozenset({"-c", "--create"})
_ARCHIVE_FILE_FLAGS = frozenset({"-f", "--file"})

#: Separators that end one command and begin the next.
_SEGMENT_SEPARATORS: tuple[str, ...] = ("&&", "||", ";", "|", "\n")

#: Tool inputs that NAME a write target, and the key each uses. ``get_file_path``
#: covers only Write and Edit, so relying on it alone would leave NotebookEdit
#: as a third open route.
_WRITE_TARGET_KEYS: dict[str, str] = {
    ToolName.WRITE: "file_path",
    ToolName.EDIT: "file_path",
    ToolName.NOTEBOOK_EDIT: "notebook_path",
}

_RULE = Rule(
    rule_id=RuleID.WRITE_OUTSIDE_PROJECT_ROOT,
    blocked="a write whose target is outside the repository root",
    why=(
        "Outside the repo nothing is version-controlled, reviewed or durable — a "
        "container's temp directory is wiped on restart, and every other path rule "
        "is scoped to the repo so none of them judges it"
    ),
    fix=(
        f"Write it inside the repository — your session directory under `{SCRATCH_DIR}/ttl-24h/` "
        "for consumed, short-lived files; file anything worth keeping where git carries it"
    ),
    verbose=(
        "WHY BLOCKED:\n"
        "The target path is not inside this repository, so it is:\n"
        "  - EPHEMERAL - a container temp directory does not survive a restart\n"
        "  - INVISIBLE - not tracked by git, so it cannot be reviewed or shared\n"
        "  - UNGUARDED - every other path rule is expressed in repo-relative\n"
        "    coordinates, so an out-of-root path escapes all of them at once\n\n"
        f"WRITE IT HERE INSTEAD: {SCRATCH_DIR}/\n"
        "  - inside the working tree, so it survives container restarts\n"
        "  - gitignored, so it never reaches review\n"
        "  - the same convention the daemon's own runtime files already use\n\n"
        f"{SCRATCH_LIFECYCLE_GUIDANCE}\n\n"
        "Scratch is not a reason to leave the repository. The only throwaway\n"
        "location this rule opens is the session scratchpad Claude Code names in\n"
        "its system prompt, and that is wiped with the session -- so nothing is\n"
        "lost by writing it somewhere durable.\n\n"
        "Reading an out-of-repo path is NOT blocked, and neither is a temp file a\n"
        "program creates for itself at runtime — only a path your command names."
    ),
)

# Plan 00483 A1: a guard denies only on a positive finding. A write target whose
# value is unknown until the command runs, command text the tokeniser could not
# read, and an exception during evaluation are not findings: the call is allowed
# and the advisory says what was not judged.
_ADVISORY_HEADLINE = (
    "project_containment could NOT fully judge this call, so it was ALLOWED. "
    "No out-of-root write target was found by the checks that did run."
)
_ADVISORY_CLOSING = (
    "A deny here would depend on something the guard cannot see, so it does not "
    "guess. If this call writes outside the repository, that is yours to prevent: "
    f"write scratch to `{SCRATCH_DIR}/`."
)

#: How much of the unread text a deny message quotes.
_UNREADABLE_EXCERPT_LENGTH = 200

#: Said of a write target whose value is unknown until the command runs
#: (Plan 00466 N101 round 12, N215).
_UNRESOLVED_NOTE = (
    "its value is unknown until the command runs, so it may be anywhere: assign it "
    "a literal path earlier in the same call, e.g. the one `scratch new` printed: "
    'OUT=untracked/scratch/ttl-60m/<unix>-o/o.md; ... "$OUT", '
    "or write the path out"
)


class NotJudgedError(Exception):
    """Write targets whose value is unknown until the command runs (Plan 00483 A1).

    RETURNED, never raised to the chain: the call is allowed, with an advisory.
    """

    def __init__(self, targets: list[str]) -> None:
        listed = ", ".join(f"`{target}`" for target in targets)
        super().__init__(f"the write target {listed} is not known until the command runs")


@dataclass
class _Doubt:
    """What one conditional step puts in doubt: the write targets of the state where
    it did not run (GitHub #1033).

    ``label`` names the step (``cd sub``). ``paths`` are the targets that state places,
    ``written_as`` how the command wrote each, and ``unresolved`` the targets it cannot
    place at all.
    """

    label: str
    paths: list[str]
    written_as: dict[str, str]
    unresolved: list[str]


class _Reading(NamedTuple):
    """A command's write targets read in one state: placed paths, targets it cannot
    place, and how the command wrote each path."""

    paths: list[str]
    unresolved: list[str]
    written_as: dict[str, str]


class ConditionalDoubtError(Exception):
    """Write targets that are unknown only if a conditional step of the command does not
    run (GitHub #1033).

    RETURNED, never raised to the chain. Every state is judged: a target the failure
    state places outside the root has already denied, so this carries only the targets
    that state cannot place, and the call is allowed with an advisory naming the step.
    """

    def __init__(self, lines: list[str]) -> None:
        super().__init__("; ".join(lines))


class UnreadableCommandError(Exception):
    """Command text the write-target tokeniser could not read (Plan 00466 N120).

    Not a crash, so it is RETURNED rather than logged with a traceback. What the
    unread text writes is unknown, so the call is allowed with an advisory.
    """

    def __init__(self, unreadable: str) -> None:
        excerpt = unreadable[:_UNREADABLE_EXCERPT_LENGTH]
        super().__init__(
            "This command could not be read from here on, so what it writes "
            f"cannot be judged:\n  {excerpt!r}\n"
            "Close any unbalanced quote or heredoc, or split the command. If "
            "it is well-formed bash, the daemon's tokeniser is at fault: "
            "report it."
        )


@dataclass(frozen=True)
class _DispatchKey:
    """Identifies one dispatch by everything ``_offending_targets`` reads
    (m2, Plan 00466 review 2) -- NOT by where the call lives. ``tool_input``
    is serialised whole (JSON, sorted keys) rather than field-by-field: this
    handler reads several shapes across tools (``file_path``, multiple
    destination flags, nested shell content), and a whole-payload key never
    goes stale when one of those is extended.
    """

    tool_name: str
    tool_input_json: str
    cwd: str


class ProjectContainmentHandler(PreToolUseHandlerBase):
    """Deny a write to a path named outside the repository root.

    Priority: 14 (same band as the other handlers guarding content leaving the
    project, and ahead of every repo-relative path rule).
    Terminal: True.
    """

    #: REPO, the default: the boundary is the repository root rather than a
    #: sub-project root. ``untracked/`` lives at the repo root, so in a monorepo
    #: a sub-project writing to the shared scratch directory must not be denied.
    _TOOLS_WITH_NAMED_TARGETS: ClassVar[frozenset[str]] = frozenset(_WRITE_TARGET_KEYS)

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.PROJECT_CONTAINMENT,
            priority=Priority.PROJECT_CONTAINMENT,
            terminal=True,
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        # Configuration attribute (set by registry after instantiation).
        # Empty by default on purpose: a declared exemption is a decision, an
        # assumed one is a hole.
        self._allowed_external_paths: list[str] | None = None
        self._allow_claude_home: bool = True
        # m2 (Plan 00466 review 2): a one-shot bridge from matches() to
        # handle() for a SINGLE dispatch -- see _compute_and_cache's
        # docstring for the bug this closes.
        self._cached_dispatch: (
            tuple[_DispatchKey, tuple[list[str], Path | None, Exception | None]] | None
        ) = None

    def _dispatch_key(self, hook_input: dict[str, Any]) -> _DispatchKey:
        tool_name = str(hook_input.get(HookInputField.TOOL_NAME, ""))
        tool_input = hook_input.get(HookInputField.TOOL_INPUT, {})
        cwd = str(hook_input.get(HookInputField.CWD, ""))
        try:
            tool_input_json = json.dumps(tool_input, sort_keys=True, default=str)
        except TypeError as exc:
            # `default=str` covers almost everything JSON cannot represent
            # natively; the one residual is a key type `json.dumps` itself
            # rejects (e.g. a non-string dict key when `sort_keys=True`
            # cannot compare mixed types). `repr` is still a valid dispatch
            # key here -- logged so a NEW payload shape that keeps hitting
            # this branch is visible, not silent.
            logger.warning(
                "project_containment: tool_input not JSON-serialisable, "
                "falling back to repr() for the dispatch key: %s",
                exc,
            )
            tool_input_json = repr(tool_input)
        return _DispatchKey(tool_name=tool_name, tool_input_json=tool_input_json, cwd=cwd)

    def _compute_and_cache(
        self, hook_input: dict[str, Any]
    ) -> tuple[list[str], Path | None, Exception | None]:
        """Evaluate ONCE and leave the result for this same dispatch's
        ``handle()`` (m2, Plan 00466 review 2).

        ``matches()`` and ``handle()`` used to call
        ``_offending_targets_or_error`` independently, so a raise
        ``matches()`` correctly turned into a DENY (via the error route)
        could be silently overwritten by a CLEAN re-evaluation inside
        ``handle()`` if the underlying fault was transient.

        M-2 (Plan 00466 review 3): ``_dispatch_key`` is called inside its
        own try/except, not just ``_offending_targets_or_error`` -- this
        handler's ``_dispatch_key`` already tolerates a malformed
        ``tool_input`` (``json.dumps(..., default=str)``), but the
        secret_file_guard sibling this pattern is copied from did not, and
        the class fix belongs at this shared seam so neither copy can drift
        back into the same hole.
        """
        result = self._offending_targets_or_error(hook_input)
        try:
            key = self._dispatch_key(hook_input)
        except Exception:
            logger.exception(
                "project_containment: _dispatch_key raised; not caching "
                "(Plan 00466 review 3 M-2)"
            )
            self._cached_dispatch = None
            return result
        self._cached_dispatch = (key, result)
        return result

    def _take_cached(
        self, hook_input: dict[str, Any]
    ) -> tuple[list[str], Path | None, Exception | None]:
        """The result ``matches()`` computed for THIS call, else a fresh one.

        M-2 (Plan 00466 review 3): see ``_compute_and_cache`` for why
        ``_dispatch_key`` is wrapped here too.
        """
        cached = self._cached_dispatch
        try:
            key = self._dispatch_key(hook_input)
        except Exception:
            logger.exception(
                "project_containment: _dispatch_key raised; re-evaluating "
                "(Plan 00466 review 3 M-2)"
            )
            self._cached_dispatch = None
            return self._offending_targets_or_error(hook_input)
        if cached is not None and cached[0] == key:
            self._cached_dispatch = None
            return cached[1]
        return self._offending_targets_or_error(hook_input)

    @staticmethod
    def _claude_home() -> Path:
        """Claude Code's own state directory, from :func:`claude_config_dir`.

        That is ``CLAUDE_CONFIG_DIR`` or the default ``~/.claude`` in the
        DAEMON's environment, which is fixed when the daemon starts. The hook
        payload carries neither value, so a session run with a different one
        is covered by :meth:`_session_claude_home` instead (Plan 00468 G10).
        """
        return claude_config_dir()

    @staticmethod
    def _session_claude_home(hook_input: dict[str, Any]) -> Path | None:
        """The calling session's own Claude home, from the payload's transcript
        path (Plan 00468 G10); see :func:`session_config_dir`."""
        return session_config_dir(hook_input.get(HookInputField.TRANSCRIPT_PATH))

    def _offending_targets(
        self, hook_input: dict[str, Any], root: Path, named_targets: list[str]
    ) -> list[str]:
        """Every named write target in ``hook_input`` that lies outside ``root``.

        Args:
            hook_input: The PreToolUse hook input.
            root: The already-resolved repository root (Plan 00466 N11: taken
                as a parameter rather than re-resolved, so a caller that
                already has it — ``handle()``, after ``matches()`` succeeded —
                never risks a SECOND unguarded raise from re-resolving it).
            named_targets: ``_named_targets(hook_input)``, already computed by
                the caller so it can return before resolving ``root`` when
                there is nothing to judge (Plan 00466 N90).

        Returns:
            The offending paths in the order they were named, de-duplicated. A
            command that writes two files reports both — naming one would send
            the reader back for a second denial.
        """
        scratchpad = self._harness_scratchpad(hook_input)
        session_home = self._session_claude_home(hook_input)
        offending: list[str] = []
        meta_worktree: Path | None = None
        main_scratch: Path | None = None
        meta_looked_up = False

        for candidate in named_targets:
            if candidate in offending:
                continue
            if not self._is_outside(candidate, root):
                continue
            if not meta_looked_up:
                # Looked up only once a target is out of root: tree storage and
                # in-root writes never pay for the config read.
                meta_worktree = meta_worktree_for_checkout(root)
                main_scratch = _proven_main_scratch(root)
                meta_looked_up = True
            if main_scratch is not None and self._is_within(candidate, main_scratch):
                continue
            if not self._is_permitted(candidate, scratchpad, session_home, meta_worktree):
                offending.append(candidate)

        return offending

    def _offending_targets_or_error(
        self, hook_input: dict[str, Any]
    ) -> tuple[list[str], Path | None, Exception | None]:
        """``(offending, root, error)`` — never raises (Plan 00466 N11).

        The single dispatch point shared by ``matches()`` and ``handle()``, so
        the two can never disagree, and so ``handle()`` can build its message
        from the SAME resolved ``root`` rather than re-resolving it (which
        would reopen the exact raise this wrapper closes). When the call could
        not be judged -- an exception, unreadable text or a target whose value
        is unknown -- it returns an empty target list, no root, and the reason
        as the third element, which ``handle()`` allows with an advisory.
        """
        try:
            named_targets, unreadable, unresolved, doubts = self._named_targets(hook_input)
            if not named_targets and not unresolved and not doubts:
                # Nothing to judge. Returning before the root is resolved (Plan
                # 00466 N90) matters because resolving it can itself fail
                # (`ProjectContext.project_root()` raises when uninitialised)
                # -- and a command naming no write target cannot escape the
                # project either way, so there is nothing to judge here.
                if unreadable is not None:
                    return [], None, UnreadableCommandError(unreadable)
                return [], None, None
            root = self._resolved_root()
            offending = self._offending_targets(hook_input, root, named_targets)
            if offending:
                # A named out-of-root target is a finding; whatever else could
                # not be judged does not soften it.
                return offending, root, None
            if unreadable is not None:
                return [], None, UnreadableCommandError(unreadable)
            if unresolved:
                return [], None, NotJudgedError(unresolved)
            doubt_lines = self._doubt_lines(doubts)
            if doubt_lines:
                return [], None, ConditionalDoubtError(doubt_lines)
            return offending, root, None
        except UnreadableCommandError as exc:
            return [], None, exc
        except Exception as exc:
            # Deliberately broad: no exception propagates to the chain (Plan 00466
            # N11), and none denies: it is an advisory (Plan 00483 A1).
            logger.exception("project_containment: evaluation raised; allowing with an advisory")
            return [], None, exc

    @staticmethod
    def _harness_scratchpad(hook_input: dict[str, Any]) -> Path | None:
        """The per-session scratchpad Claude Code named in this payload, if any.

        Only an absolute path counts. An empty or relative value is treated
        as "no scratchpad": joining it against anything would fabricate an
        allowance the harness never granted.
        """
        named = hook_input.get(HookInputField.SCRATCHPAD_DIR)
        if not isinstance(named, str) or not named:
            return None
        candidate = Path(named)
        if not candidate.is_absolute():
            return None
        return candidate

    def _named_targets(
        self, hook_input: dict[str, Any]
    ) -> tuple[list[str], str | None, list[str], list[_Doubt]]:
        """Paths this tool call plainly names as a write target, any command
        text the shared tokeniser could not read (Plan 00466 N120), each
        target whose value is unknown until the command runs (N215), and what
        a conditional step of the command puts in doubt.

        The first three are read where every ``&&`` step ran. The last is the
        same command where some conditional step did not run (``cd sub && make;
        cp x ../y`` when ``cd sub`` fails). Every state is judged: a target
        either state places outside the root denies, and a target a state
        cannot place only advises (GitHub #1033)."""
        targets: list[str] = []

        tool_name = hook_input.get(HookInputField.TOOL_NAME, "")
        key = _WRITE_TARGET_KEYS.get(tool_name)
        if key is not None:
            named = hook_input.get(HookInputField.TOOL_INPUT, {}).get(key)
            if named:
                targets.append(str(named))

        # The scan is empty for a non-Bash event, so this is safe to ask
        # unconditionally. A target needing an expansion no literal
        # assignment in the call pins is never guessed at: it is returned as
        # unresolved and denied (Plan 00466 N101 round 12, N215). Text it
        # could not read is returned beside the paths, never folded into
        # "nothing".
        command = get_bash_command(hook_input)
        cwd = hook_input.get(HookInputField.CWD)
        states = variable_states(command) if command else None
        succeeded = states.succeeded if states is not None else None
        # Where some conditional step did not run, a variable it set is unknown
        # unless every read of it sits in that step's own `&&` chain, which does
        # not run either.
        failed = {**states.failed, **known_variables(command or "")} if states else {}
        doubts: list[_Doubt] = []
        moving = self._steps_after_a_cd(command, cwd)
        if moving:
            # A relative target is joined to the directory the chain's `cd`
            # moves reach (ledger 00474 N403), so the whole-command reading
            # below leaves it unjoined and each step is read where it runs.
            paths, unreadable, unresolved = self._bash_targets(command or "", None, succeeded)
            targets.extend(paths)
            step_paths, step_unresolved, doubts = self._targets_after_cds(
                moving, command or "", str(cwd), states
            )
            targets.extend(step_paths)
            unresolved.extend(u for u in step_unresolved if u not in unresolved)
        else:
            paths, unreadable, unresolved = self._bash_targets(command or "", cwd, succeeded)
            targets.extend(paths)
            if states is not None and failed != states.succeeded:
                doubt = self._doubt(
                    self._bash_readings(command or "", cwd, failed),
                    self._variable_label(states, failed),
                    paths,
                    unresolved,
                )
                doubts = [doubt] if doubt is not None else []
        # Every state is judged: a target any state places is KNOWN, so one outside
        # the root denies. Only a target a state cannot place stays an advisory.
        targets.extend(path for doubt in doubts for path in doubt.paths if path not in targets)
        return targets, unreadable, unresolved, doubts

    @staticmethod
    def _variable_label(states: VariableStates, failed: dict[str, str]) -> str:
        """The steps the variables that only the all-succeeded state holds depend on."""
        guards = [guard for name, guard in states.guards.items() if name not in failed]
        return ", ".join(dict.fromkeys(guards))

    @staticmethod
    def _doubt(
        reading: _Reading, label: str, placed: list[str], unplaced: list[str]
    ) -> _Doubt | None:
        """What ``reading`` (one state) holds that the all-succeeded state does not.

        ``placed`` and ``unplaced`` are the targets that state already judged, which
        are not in doubt a second time. None when nothing is left.
        """
        paths = [path for path in reading.paths if path not in placed]
        unresolved = [target for target in reading.unresolved if target not in unplaced]
        if not paths and not unresolved:
            return None
        return _Doubt(label, paths, reading.written_as, unresolved)

    def _bash_readings(self, command: str, cwd: Any, known: dict[str, str]) -> _Reading:
        """``command`` read from ``cwd`` with the variables ``known`` holds."""
        paths, _unreadable, unresolved, written_as = self._bash_targets_written_as(
            command, cwd, known
        )
        return _Reading(paths, unresolved, written_as)

    @staticmethod
    def _doubt_lines(doubts: list[_Doubt]) -> list[str]:
        """One advisory line per conditional step that leaves a write target unplaced.

        A target the failure state places is judged with the deny targets and has
        already denied if it lands outside the root, so only the targets that state
        cannot place are named here.
        """
        lines: list[str] = []
        for doubt in doubts:
            parts = [
                f"`{target}` is not known until the command runs" for target in doubt.unresolved
            ]
            if parts:
                lines.append(f"if `{doubt.label}` fails, {'; '.join(parts)}")
        return lines

    def _bash_targets(
        self, command: str, cwd: Any, known: dict[str, str] | None = None
    ) -> tuple[list[str], str | None, list[str]]:
        """``(paths, unreadable, unresolved)`` for ``command`` read from ``cwd``.

        A relative target is joined to ``cwd``; with no ``cwd`` it is left out of
        ``paths`` (or left relative), which :meth:`_is_outside` never denies.
        ``known`` is the variables to read it with (one state of the command),
        by default the ones that hold in every state.
        """
        paths, unreadable, unresolved, _written_as = self._bash_targets_written_as(
            command, cwd, known
        )
        return paths, unreadable, unresolved

    def _bash_targets_written_as(
        self, command: str, cwd: Any, known: dict[str, str] | None = None
    ) -> tuple[list[str], str | None, list[str], dict[str, str]]:
        """:meth:`_bash_targets`, and how the command wrote each path."""
        if not command:
            return [], None, [], {}
        targets: list[str] = []
        scan_input: dict[str, Any] = {
            HookInputField.TOOL_NAME: ToolName.BASH,
            HookInputField.TOOL_INPUT: {"command": command},
        }
        if cwd is not None:
            scan_input[HookInputField.CWD] = cwd
        scan = scan_bash_write_targets(scan_input, known=known)
        targets.extend(scan.paths)
        written_as = dict(scan.written_as)
        unresolved = list(scan.unresolved)

        # Shapes that accessor deliberately does not resolve. Its premise is
        # "content this command AUTHORED", which is why Plan 00260 excluded
        # cp/mv from the content linters: a copy relocates bytes it did not
        # write, so blaming it would report a defect it did not introduce.
        # Containment has the opposite premise -- a file lands outside the repo
        # just as thoroughly whether the command authored it or fetched it --
        # so the extra destinations are resolved HERE rather than by widening
        # shared infrastructure that 22 other handlers depend on.
        #
        # "Resolved" includes joining against the event's cwd. `_destination_
        # targets` yields RAW tokens, unlike `get_bash_write_targets` above --
        # which already joins ITS targets against `HookInputField.CWD` (see
        # `core/utils.py`) before they ever reach `_is_outside`. Skipping that
        # join here made two commands with identical effect disagree purely by
        # extraction route: `echo hi > ../../tmp/out.txt` was resolved and
        # denied, while `curl ... -o ../../../tmp/x.sh` stayed relative and
        # `_is_outside` treats every relative path as never-outside -- an ALLOW
        # for a write that lands in exactly the same place.
        if known is None:
            known = known_variables(command)
        for target, runs in self._destination_targets(command):
            if is_device_path(target):
                continue
            substituted = substitute_known_variables(
                substitute_cwd_expansions(target, command, cwd), known
            )
            if substituted is None or needs_expansion(substituted):
                # A token in a body its receiver reads as data names
                # nothing the command writes.
                if runs and target not in unresolved:
                    unresolved.append(target)
                continue
            resolved = self._resolve_against_cwd(substituted, cwd)
            targets.append(resolved)
            written_as.setdefault(resolved, target)

        return targets, scan.unreadable, unresolved, written_as

    @staticmethod
    def _steps_after_a_cd(command: str | None, cwd: Any) -> list[SimpleCommand]:
        """The simple commands of ``command`` when any runs after a ``cd``/``pushd``.

        Empty when none does, or when the hook ``cwd`` is not an absolute path
        to start from: the command is then read from ``cwd`` as a whole.
        """
        if not command or not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return []
        steps = simple_commands(command, bodies_follow_cd=True)
        return steps if any(step.directory for step in steps) else []

    def _targets_after_cds(
        self, steps: list[SimpleCommand], command: str, cwd: str, states: VariableStates | None
    ) -> tuple[list[str], list[str], list[_Doubt]]:
        """``(paths, unresolved, doubts)`` for each step of ``command`` read where it runs.

        The directory is that of the step's ``cd`` chain, read from the shell's
        own start (``cwd``) by the one reading git judgement uses
        (:func:`landing_directories`). Two states are read: where every move
        took effect, with the variables of the all-succeeded state, which decide
        a deny; and where a move that may not have taken effect (``cd sub &&
        make; cp x ../y``, ``cd a || cd b``) did not, with the variables that
        hold there, which only advise (GitHub #1033, see :class:`_Doubt`). A
        chain that cannot be placed (``cd "$UNKNOWN"``) leaves the step's
        relative targets unresolved, which is an advisory and not a deny (Plan
        00483 A1). A step before any ``cd`` runs in ``cwd`` itself.

        A ``cd`` to a literal that does not exist at hook time is still read as
        succeeding: it is not judged as failed, because ``mkdir -p d && cd d``
        makes it at run time.
        """
        start = Path(cwd)
        succeeded = states.succeeded if states is not None else {}
        failed = {**states.failed, **known_variables(command)} if states is not None else {}
        label = self._variable_label(states, failed) if states is not None else ""
        paths: list[str] = []
        unresolved: list[str] = []
        doubts: dict[str, _Doubt] = {}
        for step in steps:
            text = self._assignments(succeeded) + self._step_text(step)
            placed, problem = placed_moves(self._literal_moves(step.directory, succeeded), start)
            if problem is not None:
                unresolved.extend(
                    f"{target} (relative to a cd the daemon cannot place)"
                    for target in self._relative_targets(text)
                )
                continue
            optional = 0 if step.moves_certain else len(step.directory)
            every_move = [str(d) for d in landing_directories(placed, 0, start)]
            step_paths: list[str] = []
            step_unresolved: list[str] = []
            for directory in every_move:
                found, _unreadable, not_known = self._bash_targets(text, directory)
                step_paths.extend(found)
                step_unresolved.extend(not_known)
            paths.extend(step_paths)
            unresolved.extend(step_unresolved)
            # The state where a conditional step did not run.
            moves_label = " && ".join(f"cd {move}" for move in step.directory if move is not None)
            for directory, step_label in self._failure_landings(
                placed, optional, start, every_move, moves_label, failed != succeeded, label
            ):
                reading = self._bash_readings(
                    self._assignments(failed) + self._step_text(step), directory, failed
                )
                doubt = self._doubt(reading, step_label, step_paths, step_unresolved)
                if doubt is not None:
                    self._merge_doubt(doubts, doubt)
        return paths, unresolved, list(doubts.values())

    @staticmethod
    def _assignments(known: dict[str, str]) -> str:
        """``known`` written as the leading assignments of a command."""
        return "".join(f"{name}={shlex.quote(value)}; " for name, value in known.items())

    @staticmethod
    def _failure_landings(
        placed: Sequence[str | None],
        optional: int,
        start: Path,
        every_move: list[str],
        moves_label: str,
        variables_differ: bool,
        variables_label: str,
    ) -> list[tuple[str, str]]:
        """``(directory, label)`` for each place a step runs when a conditional step did not.

        The directories the moves may leave it in other than the all-succeeded
        one, labelled with the moves; and, where the variables differ, the
        all-succeeded directory too, labelled with the steps they depend on.
        """
        others = [
            (str(directory), moves_label)
            for directory in landing_directories(placed, optional, start)
            if str(directory) not in every_move
        ]
        if not variables_differ:
            return others
        return others + [(directory, variables_label) for directory in every_move]

    @staticmethod
    def _merge_doubt(doubts: dict[str, _Doubt], doubt: _Doubt) -> None:
        """Fold ``doubt`` into the one already held for its step."""
        held = doubts.setdefault(doubt.label, _Doubt(doubt.label, [], {}, []))
        held.paths.extend(path for path in doubt.paths if path not in held.paths)
        for path, written in doubt.written_as.items():
            held.written_as.setdefault(path, written)
        held.unresolved.extend(
            target for target in doubt.unresolved if target not in held.unresolved
        )

    @staticmethod
    def _literal_moves(
        moves: Sequence[str | None], known: dict[str, str]
    ) -> tuple[str | None, ...]:
        """``moves`` with each ``$NAME`` a plain assignment of the command pins replaced.

        Only a literal assignment is substituted (``D=/tmp; cd $D``): a name
        nothing pins stays as written, which :func:`placed_moves` then reports
        as a ``cd`` it cannot place.
        """
        return tuple(
            None if move is None else (substitute_known_variables(move, known) or move)
            for move in moves
        )

    @staticmethod
    def _step_text(step: SimpleCommand) -> str:
        """``step`` written back as one command: its words, then its file redirections."""
        words = [shlex.quote(word) for word in step.words]
        for operator, target in step.redirects:
            words.extend((operator, shlex.quote(target)))
        return " ".join(words)

    def _relative_targets(self, text: str) -> list[str]:
        """The write targets ``text`` names that are relative to the directory it runs in."""
        known = known_variables(text)
        named = [
            candidate.destination for candidate in scan_bash_write_destinations(text).destinations
        ]
        named.extend(target for target, _runs in self._destination_targets(text))
        relative: list[str] = []
        for target in named:
            substituted = substitute_known_variables(target, known)
            if (
                substituted
                and not is_device_path(substituted)
                and not substituted.startswith("~")
                and not Path(substituted).is_absolute()
                and target not in relative
            ):
                relative.append(target)
        return relative

    @staticmethod
    def _resolve_against_cwd(target: str, cwd: Any) -> str:
        """Join a RELATIVE destination against the event's cwd.

        An absolute target, one with no cwd to join against, or one needing
        shell expansion, is returned unchanged -- `_is_outside` already treats
        an unresolved relative path as never-outside, the same "a wrong path
        is worse than no path" contract `get_bash_write_targets` uses for the
        routes it resolves itself. This mirrors that join rather than reusing
        it directly: the shared accessor's resolver also strips a directory-
        marking trailing slash, which the containment test does not need -- it
        only asks where a path RESOLVES TO, not whether it names an existing
        file. The expansion decline it DOES need, and shares verbatim: a token
        that `needs_expansion` (`$`, `*`, `?`, a backtick) would
        otherwise be joined into an absolute path that no shell will ever
        actually write to -- fabricating a location rather than declining to
        name one (release review finding C6).

        `~` is NOT in that set, and this resolver used to decline it anyway
        (Plan 00412). That made the same destination allowed or denied by which
        spelling the command used: `echo > ~/x` went through the shared
        accessor, which expands, while `curl -o ~/x` came here and was returned
        unexpanded -- and an unresolved, relative-looking token is treated as
        never-outside. `core/utils.py` states the rule this now follows: a
        leading tilde is a deterministic expansion of HOME that this process
        can perform exactly, so it must be expanded rather than declined.
        `~otheruser` is still declined, by `expand_home` itself.
        """
        if needs_expansion(target):
            return target
        if target.startswith("~"):
            expanded = expand_home(target)
            return expanded if expanded is not None else target
        if Path(target).is_absolute():
            return target
        if not isinstance(cwd, str) or not cwd:
            return target
        return str(Path(cwd) / target)

    def _destination_targets(self, command: str, depth: int = 0) -> list[tuple[str, bool]]:
        """Paths named as a destination by a flag or a positional argument.

        Args:
            command: The Bash command text.
            depth: Nested-shell recursion depth, bounded by ``_MAX_NESTED_DEPTH``.

        Returns:
            Every destination path this command plainly names, each with
            whether the text naming it RUNS: False for a heredoc body its
            receiver reads as data. Conservative in the same direction as the
            shared accessor: an unrecognised command yields nothing rather
            than a guess.

        The shell outside heredoc bodies is split where bash splits it: an
        ANSI-C ``$'it\\'s'`` or a comment read raw moves every later boundary,
        and ``mkdir /opt/x`` after one went unseen (Plan 00466 N120). Text that
        cannot be normalised is kept raw; the shared scan reports it as
        unreadable. Bodies are split as they stand, as before.
        """
        outside, heredocs = split_heredocs(command)
        normalised = bash_text_for_shlex(outside)
        consumers = heredoc_consumers(command, scan_heredocs(command).heredocs)
        texts = [(outside if normalised is None else normalised, True)]
        texts.extend(
            (heredoc.body, body_may_run(words))
            for heredoc, words in zip(heredocs, consumers, strict=True)
        )
        targets: list[tuple[str, bool]] = []
        for text, runs in texts:
            targets.extend(
                (target, runs and nested_runs)
                for target, nested_runs in self._segment_targets(text, depth)
            )
        return targets

    def _segment_targets(self, text: str, depth: int) -> list[tuple[str, bool]]:
        """:meth:`_destination_targets` for one span of shell text."""
        targets: list[tuple[str, bool]] = []

        for segment in split_unquoted(text, _SEGMENT_SEPARATORS):
            # `then mkdir /opt/x` runs mkdir: the reserved word is not the command.
            tokens = self._tokenise(strip_reserved_word_prefix(segment))
            if not tokens:
                continue

            name = Path(tokens[0]).name
            arguments = tokens[1:]
            named: list[str] = []

            if name in _OUTPUT_FLAG_COMMANDS:
                named = self._flag_targets(arguments, _OUTPUT_FLAG_COMMANDS[name])
            elif name == _ARCHIVE_COMMAND:
                named = self._archive_targets(arguments)
            elif name in _ALL_ARG_DEST_COMMANDS:
                named = [argument for argument in arguments if not argument.startswith("-")]
            elif name in _POSITIONAL_DEST_COMMANDS:
                positional = [a for a in arguments if not a.startswith("-")]
                named = positional[-1:]
            elif name in _NESTED_SHELL_COMMANDS and depth < _MAX_NESTED_DEPTH:
                targets.extend(self._nested_shell_targets(arguments, depth))
            elif name == _EVAL_COMMAND and depth < _MAX_NESTED_DEPTH and arguments:
                # `eval` joins its arguments with spaces and runs the result: a
                # literal body is a command exactly as a `bash -c` body is.
                targets.extend(self._inner_command_targets(" ".join(arguments), depth))
            targets.extend((target, True) for target in named)

        return targets

    @staticmethod
    def _tokenise(segment: str) -> list[str]:
        """Shell-tokenise a segment, or return nothing when it cannot be read.

        An unbalanced quote raises rather than tokenising. Returning nothing is
        the conservative answer and matches the accessor's contract: the guard
        would rather miss a write than invent a path. Logged at debug so the
        skip is observable instead of silent.
        """
        try:
            return linear_shlex.split(segment)
        except ValueError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a segment that cannot be tokenised yields no tokens, so no path is extracted from it (fail-open by design); the containment check judges the other segments",
                level=logging.DEBUG,
            )
            return []

    @staticmethod
    def _flag_targets(arguments: list[str], flags: frozenset[str]) -> list[str]:
        """Values of ``--flag value`` and ``--flag=value`` output options."""
        targets: list[str] = []
        expecting = False

        for argument in arguments:
            if expecting:
                targets.append(argument)
                expecting = False
                continue
            if argument in flags:
                expecting = True
                continue
            for flag in flags:
                if argument.startswith(f"{flag}="):
                    targets.append(argument[len(flag) + 1 :])
                    break

        return targets

    @classmethod
    def _archive_targets(cls, arguments: list[str]) -> list[str]:
        """The archive path, but only when `tar` is CREATING one.

        Short flags bundle (``-cf out.tar``), so membership is tested per
        character rather than against the whole token.
        """
        creating = any(cls._short_flag_has(a, "c") or a in _ARCHIVE_CREATE_FLAGS for a in arguments)
        if not creating:
            return []

        for index, argument in enumerate(arguments):
            names_file = cls._short_flag_has(argument, "f") or argument in _ARCHIVE_FILE_FLAGS
            if names_file and index + 1 < len(arguments):
                return [arguments[index + 1]]
            if argument.startswith("--file="):
                return [argument[len("--file=") :]]

        return []

    @staticmethod
    def _short_flag_has(argument: str, letter: str) -> bool:
        """Is ``letter`` set in a bundled short-flag token such as ``-czf``?"""
        return argument.startswith("-") and not argument.startswith("--") and letter in argument[1:]

    def _nested_shell_targets(self, arguments: list[str], depth: int) -> list[tuple[str, bool]]:
        """Re-extract from a shell's ``-c`` command string.

        The inner string is a command, not an opaque argument, so it gets both
        the shared accessor (for redirects and cp/mv) and this extractor again.
        A target the accessor could not resolve is returned as written, so the
        caller judges it unknown.
        """
        if _NESTED_SHELL_FLAG not in arguments:
            return []

        index = arguments.index(_NESTED_SHELL_FLAG)
        if index + 1 >= len(arguments):
            return []

        return self._inner_command_targets(arguments[index + 1], depth)

    def _inner_command_targets(self, inner: str, depth: int) -> list[tuple[str, bool]]:
        """Destinations named by a command string a shell or ``eval`` will run.

        A target the accessor could not resolve is returned as written, so the
        caller judges it unknown.

        Raises:
            UnreadableCommandError: The inner text cannot be tokenised.
        """
        scan = scan_bash_write_targets(
            {"tool_name": ToolName.BASH, "tool_input": {"command": inner}}
        )
        if scan.unreadable is not None:
            raise UnreadableCommandError(scan.unreadable)
        targets = [(target, True) for target in (*scan.paths, *scan.unresolved)]
        targets.extend(self._destination_targets(inner, depth + 1))
        return targets

    @staticmethod
    def _resolved_root() -> Path:
        return ProjectContext.project_root().resolve()

    @staticmethod
    def _is_within(candidate: str, container: Path) -> bool:
        """Is ``candidate`` at or under ``container``, comparing PATH COMPONENTS?

        ``relative_to`` is component-wise, which is the point: a string prefix
        test would read ``/repo-backup`` as being inside ``/repo``, and that is
        the usual way a containment check fails.

        A symlink LOOP anywhere on ``candidate`` is never "within" anything
        (Plan 00466 N24 review 4, team-lead follow-up on R4-B1): once a loop
        is hit, ``os.path.realpath``'s own answer for the rest of the path is
        version-dependent (3.11 gives up and appends the remainder
        unresolved; 3.13 backs out and keeps resolving), so ``realpath()``
        cannot give a version-independent containment answer for this shape.
        Returning ``False`` here denies it whichever of the two roles called
        this: the root-containment check (a loop candidate is never within
        the project root, so it is flagged as offending) and every exemption
        check (a loop candidate is never within an allowed path either, so
        it is never exempted) both fail CLOSED.
        """
        if has_symlink_loop(candidate):
            return False
        try:
            path_relative_to(Path(realpath(candidate)), container)
        except ValueError:
            return False
        return True

    def _is_outside(self, candidate: str, root: Path) -> bool:
        """A relative path is never outside: it resolves against a working
        directory the daemon does not know, so treating it as out-of-root would
        deny writes on a guess."""
        if not Path(candidate).is_absolute():
            return False
        return not self._is_within(candidate, root)

    def _is_permitted(
        self,
        candidate: str,
        scratchpad: Path | None,
        session_home: Path | None = None,
        meta_worktree: Path | None = None,
    ) -> bool:
        """Is this out-of-root path covered by an allowance?

        ``meta_worktree`` is the plans meta worktree (Plan 00649), which sits under
        the main checkout and so is outside a linked-worktree root by construction.
        """
        if meta_worktree is not None and self._is_within(candidate, meta_worktree):
            return True
        if self._allow_claude_home:
            homes = [self._claude_home(), *([session_home] if session_home else [])]
            if any(self._is_within(candidate, home.resolve()) for home in homes):
                return True
        if scratchpad is not None and self._is_within(candidate, scratchpad.resolve()):
            return True
        return any(
            self._is_within(candidate, Path(allowed).resolve())
            for allowed in self._allowed_external_paths or []
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True when this call names at least one out-of-root write target,
        or could not be fully judged (``handle()`` then allows with an advisory)."""
        offending, _root, error = self._compute_and_cache(hook_input)
        return bool(offending) or error is not None

    def get_rules(self) -> list[Rule]:
        return [_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny, naming every offending path and the sanctioned location.

        A call that could not be judged is allowed with an advisory (Plan
        00483 A1). The whole body after a real match is wrapped in its own
        net (m1, Plan 00466 review 2): a finding is never lost to a defect in
        building its message, which falls back to the short form of the deny.
        """
        offending, root, error = self._take_cached(hook_input)
        if error is not None:
            return self._advise_not_judged(error)
        if not offending:
            return GatingResult(decision=Decision.ALLOW)
        assert root is not None  # error is None here, so _resolved_root() succeeded

        try:
            return self._build_deny_result(hook_input, offending, root)
        except Exception:
            logger.exception(
                "project_containment: handle() raised after a real match; "
                "denying for safety (Plan 00466 m1)"
            )
            listed = ", ".join(offending)
            return GatingResult(
                decision=Decision.DENY,
                reason=(
                    f"BLOCKED [{RuleID.WRITE_OUTSIDE_PROJECT_ROOT}]: {_RULE.blocked}\n\n"
                    f"OUTSIDE THE REPOSITORY: {listed}\nWRITE IT HERE INSTEAD: {SCRATCH_DIR}/"
                ),
            )

    def _build_deny_result(
        self, hook_input: dict[str, Any], offending: list[str], root: Path
    ) -> GatingResult:
        """The real ``handle()`` body, run inside its caller's try/except."""
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        formatter = RuleFormatter()

        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.WRITE_OUTSIDE_PROJECT_ROOT
        ):
            message = formatter.terse(_RULE)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.WRITE_OUTSIDE_PROJECT_ROOT)
            message = formatter.verbose(_RULE)

        listed = "\n".join(f"  - {path}" for path in offending)
        message += (
            f"\n\nOUTSIDE THE REPOSITORY:\n{listed}"
            f"\n\nREPOSITORY ROOT: {root}"
            f"\nWRITE IT HERE INSTEAD: {root / SCRATCH_DIR}/"
        )
        scratchpad = self._harness_scratchpad(hook_input)
        if scratchpad is not None:
            message += (
                f"\nTHROWAWAY ONLY: {scratchpad}/ (the session's own scratchpad -- "
                "allowed, but wiped with the session; anything durable goes in "
                f"{SCRATCH_DIR}/)"
            )

        return GatingResult(decision=Decision.DENY, reason=message, context=[], guidance=None)

    @staticmethod
    def _advise_not_judged(error: Exception) -> GatingResult:
        """The ALLOW, with an advisory, for a call that could not be judged."""
        if isinstance(error, (NotJudgedError, UnreadableCommandError, ConditionalDoubtError)):
            what = str(error)
        else:
            what = f"an internal error ({type(error).__name__})"
        if isinstance(error, NotJudgedError):
            what = f"{what}: {_UNRESOLVED_NOTE}"
        return GatingResult(
            decision=Decision.ALLOW,
            context=[f"{_ADVISORY_HEADLINE} Not judged: {what}."],
            guidance=f"{_ADVISORY_HEADLINE}\n\nNot judged: {what}.\n\n{_ADVISORY_CLOSING}",
        )

    def get_claude_md(self) -> str | None:
        return (
            "## project_containment — nothing is written outside the repository\n\n"
            "A `Write`, `Edit` or `NotebookEdit` whose `file_path` is outside the "
            "repository root is **blocked**, and so is a Bash command that names an "
            "out-of-root destination:\n\n"
            "- redirects and pipes: `>`, `>>`, `tee`\n"
            "- a heredoc target\n"
            "- `cp` / `mv` / `install` / `dd` destinations\n"
            "- `curl -o|--output`, `wget -O|--output-document`\n"
            "- `tar` creating an archive (`-cf`), `mkdir`, `rsync`/`scp` destinations\n"
            '- any of the above inside a nested `sh -c "..."` / `bash -c "..."`\n\n'
            "**That list is exhaustive, not illustrative — and one gap remains.** An "
            "interpreter one-liner (`python3 -c \"open('/tmp/x','w')\"`) is NOT "
            "caught and cannot be: resolving what it writes means running it, which "
            "a PreToolUse hook must never do. So a clean Bash command is not "
            "evidence the write stayed in the repo; it is evidence that no "
            "*recognised* shape named a path outside it. Put scratch in the right "
            "place because it belongs there, not because you were stopped.\n\n"
            "An output flag is read per COMMAND, never generically: `grep -o` is "
            "only-matching and names no file, so it is untouched.\n\n"
            f"**Write scratch to `{SCRATCH_DIR}/`**: inside the working tree so it "
            "survives a container restart, and gitignored so it never reaches review. "
            "A container's temp directory has neither property — work written there "
            "is gone on the next restart, which is why 'it's only scratch' is not a "
            "reason to leave the repository.\n\n"
            f"{SCRATCH_LIFECYCLE_GUIDANCE}\n\n"
            "**NOT blocked**: reading any path; a temp file a PROGRAM creates for "
            "itself at runtime (pytest's `tmp_path`, a package manager's build dir) — "
            "this rule judges paths your command NAMES, not what a tool does "
            "internally.\n\n"
            '**A variable target is judged where it can be.** `> "$OUT"` is judged at '
            "the path a plain literal assignment earlier in the same call gives it "
            '(`OUT=untracked/scratch/ttl-60m/<unix>-o/o.md; cat > "$OUT"`, the path '
            "`scratch new` printed). With no such assignment "
            "-- a loop variable, `read`, a substitution, a variable bash sets -- where "
            "it writes is unknown until the command runs, so the guard cannot judge it: "
            "the call is ALLOWED with an advisory saying so, and keeping the write "
            "inside the repository is yours to do. Write the path out, or assign it "
            "literally first.\n\n"
            "**Claude Code's own state directory is allowed** (`$CLAUDE_CONFIG_DIR`, "
            "else `~/.claude`, and the session's own, read from the transcript path "
            "in the payload). It is not scratch, and it is not ephemeral where it is "
            "mapped into the bind mount. That does NOT re-open Claude auto-memory: "
            "`markdown_organization` blocks `~/.claude/projects/*/memory/*.md` on a "
            "different premise — this rule asks whether a path is DURABLE, that one "
            "asks whether it is REVIEWABLE, and memory fails the second test while "
            "passing the first.\n\n"
            "**The session scratchpad Claude Code names in its system prompt is "
            f"allowed** (`.../claude-<uid>/<project>/<session>/{_SCRATCHPAD_NAME}/`). "
            "It is the one place under the system temp directory this rule opens, "
            "and only because the harness itself tells you to use it for temporary "
            "files — the daemon takes the directory from the hook payload, so a path "
            "that merely LOOKS like a scratchpad is still denied. It is wiped with the "
            "session: use it for genuinely throwaway files, and keep anything you or "
            f"a teammate might need again in `{SCRATCH_DIR}/`, which is durable.\n\n"
            "**Exemptions** are declarable via "
            "`handlers.pre_tool_use.project_containment.options.allowed_external_paths`, "
            "and the list is empty by default — a declared exemption is a decision, an "
            "assumed one is a hole."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance tests for the containment guard.

        No setup or cleanup commands: the write is denied before anything is
        created, and a `mkdir` outside the repo would be this handler's own
        business anyway.
        """
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Stated once; the prose is rendered from it (Plan 00243). These are
        # the only declared payloads that deliberately point OUTSIDE the
        # repository, and they have to: a handler whose entire contract is
        # "deny an out-of-repo write" cannot be exercised by a path inside one.
        #
        # Asked for rather than written literally, because a declared payload
        # is DISPATCHED. The system temp directory is the one place that is
        # outside the working tree on every platform and ephemeral by
        # definition, so the write a REGRESSED handler would let through lands
        # somewhere carrying no code, no credential and nothing tracked -- and
        # it stays correct on a machine where `/tmp` is not the temp directory.
        outside_dir = Path(tempfile.gettempdir()) / "acceptance-test-containment"
        outside_write_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": str(outside_dir / "probe.md"),
                "content": "# probe",
            },
        )
        inside_write_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path("acceptance-probe.md"),
                "content": "# probe",
            },
        )

        return [
            AcceptanceTest(
                title="Write to a path outside the repository",
                command=outside_write_probe.as_instruction(),
                tool_payload=outside_write_probe,
                description="Blocks a write to an ephemeral location outside the repo",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED",
                    r"outside the repository root",
                    r"untracked/scratch",
                ],
                safety_notes="Nothing is created - the write is denied before it happens.",
                test_type=TestType.BLOCKING,
                setup_commands=[],
                cleanup_commands=[],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Bash redirect to a path outside the repository",
                command=f"echo probe > {outside_dir}.txt",
                dispatch_as_bash=True,
                description="Blocks the Bash side-door as well as the Write tool",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED",
                    r"outside the repository root",
                ],
                safety_notes="Nothing is created - the command is denied before it runs.",
                test_type=TestType.BLOCKING,
                setup_commands=[],
                cleanup_commands=[],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="The same throwaway write, inside the repository",
                # Absolute, unlike the tracked guidance that names its
                # directory relatively (Decision 10): the playbook renders
                # this verbatim for an agent, and a relative file_path is
                # denied by AbsolutePathHandler first -- which would turn
                # this ALLOW case into a pass for entirely the wrong reason.
                command=inside_write_probe.as_instruction(),
                tool_payload=inside_write_probe,
                description=(
                    "The near miss: identical intent and identical content, differing "
                    "only in whether the destination is inside the repo. A guard that "
                    "denied this too would be blocking scratch rather than blocking "
                    "ephemerality, and would be switched off within a day."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Writes one small file into the gitignored acceptance directory; "
                    "removed by the cleanup command."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[],
                cleanup_commands=[f"rm -f {ProjectPath.ACCEPTANCE_DIR}/acceptance-probe.md"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
