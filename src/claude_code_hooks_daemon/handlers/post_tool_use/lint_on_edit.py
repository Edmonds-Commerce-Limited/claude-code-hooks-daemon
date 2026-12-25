"""LintOnEditHandler - runs language-aware lint validation after Write/Edit.

Uses Strategy Pattern: all language-specific logic is delegated to LintStrategy
implementations. The handler itself has ZERO language awareness.
"""

import logging
import shlex
import subprocess  # nosec B404 - subprocess used for lint validation only (trusted tools)
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    Timeout,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import BlockingResult, Decision, get_data_layer, ownership
from claude_code_hooks_daemon.core.apply_once import ApplyOnce, LazyLanguageFilterMixin
from claude_code_hooks_daemon.core.handler import WorkspaceScope
from claude_code_hooks_daemon.core.handler_bases import PostToolUseHandlerBase
from claude_code_hooks_daemon.core.ownership import OwnershipHint
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_written_file_paths
from claude_code_hooks_daemon.core.workspace import Workspace, resolve_workspace
from claude_code_hooks_daemon.strategies.lint.common import (
    build_lint_argv,
    is_findings_exit,
    lint_search_dirs,
    lint_subprocess_env,
    lint_tool_is_optional,
    matches_skip_path,
    resolve_lint_executable,
    resolve_wrapped_tool,
    session_path_from_hook_input,
    unavailable_reason,
)
from claude_code_hooks_daemon.strategies.lint.edit_comparison import (
    introduced_findings,
    text_before_edit,
)
from claude_code_hooks_daemon.strategies.lint.module_context import (
    GoverningConfigError,
    missing_config_note,
    resolve_module_context,
)
from claude_code_hooks_daemon.strategies.lint.protocol import (
    ClassifiesMidEditOutput,
    ClassifiesToolUnavailable,
    GradesFindings,
    HasPrecheckCommands,
    LintFinding,
    LintStrategy,
    ListsFindingsOfText,
)
from claude_code_hooks_daemon.strategies.lint.registry import LintStrategyRegistry
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.path_exclusion import (
    handler_excludes_path,
    resolve_project_root,
)
from claude_code_hooks_daemon.utils.path_predicates import path_exists
from claude_code_hooks_daemon.utils.scratch_dir_creation import scratch_roots

logger = logging.getLogger(__name__)

# Single rule (Plan 00116): the language dimension lives in the strategy
# registry, not in a per-language RuleID -- every language's lint failure is
# the same concept, "a written/authored file fails its language's lint check".
# This is a POST-hoc failure report, not a rollback -- the dynamic lint tool
# output itself must stay fully present in BOTH verbose and terse forms; only
# the surrounding "the write already landed, fix with Edit" prose goes terse.
_LINT_FAILURE_RULE = Rule(
    rule_id=RuleID.LINT_FAILURE,
    blocked="a written/authored file that fails its language's lint check",
    why="The write has already landed on disk; this is a failure report, not a rollback",
    fix="Fix the reported problems with Edit — do not re-Write the file from scratch",
    verbose=(
        "The write has ALREADY landed on disk. This is a failure report, not a "
        "rollback — the file exists, with your content in it. Fix the reported "
        "problems with Edit. Do NOT re-Write the file from scratch: that rewrites "
        "content already on disk from memory, and loses anything you no longer "
        "have in hand.\n\n"
        "Sibling tool calls batched in the same turn are answered independently "
        "and may already have run, so check their results before re-issuing them."
    ),
)

#: The opening of the advisory a linter timeout produces. Exported because the
#: acceptance harnesses recognise a timed-out probe by THIS template rather
#: than by a copy of its prose (N455): a timeout is an environment fact, so a
#: probe that hit one reached no verdict to score. `{budget}` is in seconds.
LINT_TIMEOUT_NOTICE: Final[str] = (
    "⚠️ {language} lint check timed out after {budget}s for {file_name}"
)


#: What the top folder of a clone (a folder) or a linked worktree (a file) holds.
_GIT_MARKER: Final = ".git"


def _is_scratch(file_path: str) -> bool:
    """True for a file that lies, links followed, in a scratch folder of the project.

    A copy there often lacks the files it stands beside in the project, and the same
    text is checked again once it is written to a project path. A file of a worktree or
    clone below the folder is no such copy: it reaches the project by a commit.
    """
    project_root = resolve_project_root()
    if not project_root:
        return False
    try:
        real = Path(file_path).resolve()
        for root in (found.resolve() for found in scratch_roots(Path(project_root))):
            if path_is_relative_to(real, root):
                between = [parent for parent in real.parents if path_is_relative_to(parent, root)]
                return not any(
                    path_exists(parent / _GIT_MARKER, unreadable_means=True) for parent in between
                )
    except (OSError, RuntimeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{file_path} could not be placed, so it is judged as a project file",
            level=logging.WARNING,
        )
    return False


class LintOnEditHandler(LazyLanguageFilterMixin[LintStrategyRegistry], PostToolUseHandlerBase):
    """Run language-aware lint validation on files after Write/Edit.

    Uses Strategy Pattern: delegates ALL language-specific decisions to LintStrategy
    implementations registered in the LintStrategyRegistry. The handler orchestrates
    the workflow without any knowledge of specific languages.

    Each language defines a default lint command (e.g., bash -n, python -m py_compile)
    and an optional extended lint command (e.g., shellcheck, ruff). Commands are
    overridable at project level via config.

    Configuration options (set via config YAML):
        languages: list[str] | None - Restrict to specific languages.
            If not set or empty, ALL registered languages are enforced (default).
        command_overrides: dict[str, dict] | None - Override lint commands per language.
            Example: {"Python": {"default": "ruff check {file}", "extended": null}}
    """

    # PROJECT-scoped: resolves the file's toolchain via resolve_workspace()
    # (see CLAUDE/Code/WorkspaceResolution.md).
    workspace_scope: ClassVar[WorkspaceScope] = WorkspaceScope.PROJECT

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.LINT_ON_EDIT,
            priority=Priority.LINT_ON_EDIT,
            terminal=False,
            tags=[
                HandlerTag.VALIDATION,
                HandlerTag.MULTI_LANGUAGE,
                HandlerTag.QA_ENFORCEMENT,
                # BLOCKING despite terminal=False: a lint failure returns
                # Decision.DENY. The two are independent -- `terminal` controls
                # whether dispatch continues, not whether the call is denied --
                # and rendering this as NON-TERMINAL contradicted this handler's
                # own resident guidance, which states plainly that it DENIES.
                HandlerTag.BLOCKING,
                HandlerTag.NON_TERMINAL,
            ],
        )
        self._registry = LintStrategyRegistry.create_default()
        # Full language universe, captured BEFORE any `languages` filter narrows
        # the registry in place -- a `timeouts` key must validate against every
        # language this handler could ever check, not just the ones a project
        # chose to keep enabled (Plan 00309).
        self._all_language_names: tuple[str, ...] = tuple(self._registry.registered_languages)
        # Config options: set via setattr AFTER __init__
        self._languages: list[str] | None = None
        self._command_overrides: dict[str, dict[str, str | None]] | None = None
        self._language_gate = ApplyOnce()
        # Per-language extended-lint timeout override in seconds (Plan 00309):
        # `options.timeouts.<Language>: <seconds>`. Unconfigured languages keep
        # `Timeout.LINT_CHECK`. Raw option value; validated lazily into
        # `_resolved_timeouts` on first use since options are set via setattr
        # AFTER __init__.
        self._timeouts: dict[str, object] | None = None
        self._timeouts_gate = ApplyOnce()
        self._resolved_timeouts: dict[str, float] = {}
        # Glob patterns exempted from linting entirely. Unions with the
        # project-wide daemon.exclude_paths the registry injects (Plan 00251,
        # the other half of the follow-up Plan 00150's Non-Goals deferred).
        self._exclude_paths: list[str] | None = None
        # Lint files a Bash command AUTHORED -- a redirect, `tee`, a heredoc
        # (Plan 00260 Task 3.5). Before this, `cat > x.py <<EOF` reached disk
        # unlinted while the identical content via `Write` was denied, so the
        # safest-looking route was the unguarded one. Relocation (`cp`/`mv`/
        # `dd`) is never linted -- see `get_written_file_paths`.
        self._lint_bash_writes: bool = True
        self._formatter = RuleFormatter()

    def _apply_timeouts(self) -> None:
        """Validate `options.timeouts` into `_resolved_timeouts` on first use (lazy).

        Plan 00309. A positive int/float per known language name (matched
        case-insensitively against `_all_language_names`) is accepted;
        anything else -- an unknown language, a non-positive or non-numeric
        value -- is logged and skipped, never crashes, and that language
        falls back to `Timeout.LINT_CHECK`.
        """
        self._timeouts_gate.run(self._resolve_timeouts)

    def _resolve_timeouts(self) -> None:
        """Build the resolved map, publishing it only once complete."""
        if not self._timeouts:
            return

        known_by_lower = {name.lower(): name for name in self._all_language_names}
        resolved: dict[str, float] = {}
        for raw_key, raw_value in self._timeouts.items():
            canonical = known_by_lower.get(str(raw_key).lower())
            if canonical is None:
                logger.warning(
                    "lint_on_edit: unknown language %r in options.timeouts - ignoring "
                    "(known languages: %s)",
                    raw_key,
                    ", ".join(sorted(self._all_language_names)),
                )
                continue
            if (
                isinstance(raw_value, bool)
                or not isinstance(raw_value, (int, float))
                or raw_value <= 0
            ):
                logger.warning(
                    "lint_on_edit: options.timeouts.%s must be a positive number, got %r "
                    "- using default %ss",
                    raw_key,
                    raw_value,
                    Timeout.LINT_CHECK,
                )
                continue
            resolved[canonical] = float(raw_value)

        self._resolved_timeouts = resolved

    def _timeout_for(self, language_name: str) -> float:
        """The extended-lint timeout (seconds) for one language."""
        self._apply_timeouts()
        return self._resolved_timeouts.get(language_name, float(Timeout.LINT_CHECK))

    @staticmethod
    def _format_timeout(seconds: float) -> str:
        """Render a whole-number timeout without a spurious `.0` suffix."""
        if seconds == int(seconds):
            return str(int(seconds))
        return str(seconds)

    def _lintable_paths(self, hook_input: dict[str, Any]) -> list[str]:
        """Files this event authored that this handler should actually lint.

        A Bash command can author several files at once (`tee a.py b.py`), so
        this is a LIST where the Write/Edit path was always a single file.
        """
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name == ToolName.BASH and not self._lint_bash_writes:
            return []
        if tool_name not in (ToolName.WRITE, ToolName.EDIT, ToolName.BASH):
            return []
        return [path for path in get_written_file_paths(hook_input) if self._is_lintable(path)]

    def _is_lintable(self, file_path: str) -> bool:
        """Whether one authored path is in scope for linting."""
        # A protected file (secret_file_guard's globs) must never surface in a
        # lint diagnostic -- a syntax-error message can quote the offending
        # source line verbatim (Plan 00272 Task 4-5). Checked first: a
        # protected path is never lintable, whatever its extension.
        if sfm.path_is_protected(file_path, sfm.resolve_configured_patterns()):
            return False

        # A project may exempt a path from linting entirely (Plan 00251). Checked
        # before the strategy lookup and before the exists() stat: an exclusion is
        # the project declaring this path out of scope, which should not depend on
        # a strategy existing for the extension.
        if handler_excludes_path(
            file_path,
            handler_patterns=self._exclude_paths,
            project_patterns=self._project_exclude_paths,
            layout=self.layout_for(file_path),
        ):
            return False

        # Find strategy for this file's language
        strategy = self._registry.get_strategy(file_path)
        if strategy is None:
            return False  # Unknown language - allow through

        # Check skip paths
        if matches_skip_path(file_path, strategy.skip_paths):
            return False

        # A strategy's `skip_paths` is per-LANGUAGE and built from the
        # canonical constant, so a project's declared `layout.vendor_dirs`
        # cannot reach it (Plan 00331). Applied here rather than threaded
        # through all 13 strategies: the per-language literals are correct
        # as they stand, and this plan does not touch them.
        if self.layout_for(file_path).is_vendored_path(file_path):
            return False

        # File must exist. For Write/Edit this is a formality -- PostToolUse runs
        # after the write. For Bash it is load-bearing: the target is PREDICTED
        # from the command text, and a command that failed (or was never going to
        # write) leaves nothing on disk. Linting a path that does not exist would
        # manufacture an error the agent cannot act on -- and so would linting
        # one the daemon cannot read, which is why an unstattable path takes the
        # same answer rather than being reported as lintable.
        return path_exists(file_path, unreadable_means=False)

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if this event authored a lintable file, via any write route."""
        self._apply_language_filter()
        return bool(self._lintable_paths(hook_input))

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Run lint commands and deny if errors found."""
        paths = self._lintable_paths(hook_input)
        if not paths:
            return BlockingResult(decision=Decision.ALLOW, reason="No file path found")

        shown: list[str] = []
        for file_path in paths:
            result = self._lint_one(hook_input, file_path)
            if result is None:
                continue
            if result.decision == Decision.DENY:
                return result
            shown.extend(result.context)

        return BlockingResult(decision=Decision.ALLOW, context=shown)

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [_LINT_FAILURE_RULE]

    def _lint_one(self, hook_input: dict[str, Any], file_path: str) -> BlockingResult | None:
        """Lint a single file; a BlockingResult means it failed, None means it passed."""
        strategy = self._registry.get_strategy(file_path)
        if strategy is None:
            return None

        # Get lint commands (config overrides take priority)
        default_cmd, extended_cmd = self._get_lint_commands(strategy)

        # Prechecks are the strategy's cheap per-file floor (Go: gofmt syntax).
        # Only a DENY ends the run here: a precheck that merely advises (its
        # tool is absent) must not skip the default and extended tiers.
        if isinstance(strategy, HasPrecheckCommands):
            for precheck_cmd in strategy.precheck_lint_commands:
                precheck_result = self._run_lint_command(
                    hook_input, precheck_cmd, file_path, strategy.language_name, strategy
                )
                if precheck_result is not None and precheck_result.decision == Decision.DENY:
                    return precheck_result

        # Run default lint command
        default_result = self._run_lint_command(
            hook_input, default_cmd, file_path, strategy.language_name, strategy
        )
        if default_result is not None:
            return default_result

        # Run extended lint command if configured and default passed
        if extended_cmd:
            return self._run_lint_command(
                hook_input,
                extended_cmd,
                file_path,
                strategy.language_name,
                strategy,
                compares_edit=True,
            )

        return None

    def _get_lint_commands(self, strategy: LintStrategy) -> tuple[str, str | None]:
        """Get lint commands, checking config overrides first."""
        default_cmd = strategy.default_lint_command
        extended_cmd = strategy.extended_lint_command

        if self._command_overrides and strategy.language_name in self._command_overrides:
            overrides = self._command_overrides[strategy.language_name]
            if "default" in overrides:
                override_default = overrides["default"]
                if override_default is not None:
                    default_cmd = override_default
            if "extended" in overrides:
                extended_cmd = overrides.get("extended")

        return default_cmd, extended_cmd

    def _workspace_for(self, file_path: str) -> Workspace:
        """The declared project containing ``file_path``.

        Falls back to the file's own directory as the notional root when no
        ``ProjectContext`` is initialised, so a unit test exercising this
        handler directly neither raises nor resolves against an unrelated
        repository.
        """
        resolved = resolve_project_root()
        project_root = Path(resolved) if resolved else Path(file_path).parent
        return resolve_workspace(self._project_registry, Path(file_path), project_root)

    def _resolve_executable(
        self,
        executable: str,
        workspace_bin_dirs: tuple[Path, ...] = (),
        session_path: str | None = None,
    ) -> str | None:
        """Resolve a lint tool name to a runnable path, or None if absent.

        ``subprocess.run`` without a shell resolves a bare name against ``PATH``
        only. A Python project keeps its tooling in a virtualenv, so ``ruff``
        lives in ``<venv>/bin/ruff`` and is NOT on ``PATH`` — the daemon's own
        repo included. Every ``.py`` edit therefore raised ``FileNotFoundError``
        and degraded to "lint tool not found (ruff) - install to enable lint
        checking": the guard silently inert, and the advice wrong, because ruff
        was already installed.

        Delegates to :func:`resolve_lint_executable`, the resolver
        `staged_lint_gate` also uses, so both gates launch the same binary
        (workspace bin dirs, the interpreter's ``bin``, the daemon's ``PATH``,
        the session's ``PATH`` stamped on the payload, then the standard
        per-user tool directories; GitHub #825).

        Returning None rather than guessing is deliberate: the caller turns it
        into an advisory ALLOW. Invoking a missing tool some other way — e.g.
        rewriting the command to ``python -m ruff`` — would exit NON-ZERO
        instead of raising, and a non-zero lint result DENIES the user's edit.
        A tool that is not installed must never block anyone.
        """
        return resolve_lint_executable(executable, workspace_bin_dirs, session_path)

    def _run_lint_command(
        self,
        hook_input: dict[str, Any],
        command_template: str,
        file_path: str,
        language_name: str,
        strategy: LintStrategy | None = None,
        *,
        compares_edit: bool = False,
    ) -> BlockingResult | None:
        """Run a lint command and return BlockingResult if it fails, None if it passes.

        With ``compares_edit`` a failure whose findings were all in the file before this
        ``Edit`` is an advisory (GitHub #1095). The syntax tier is not compared: a file that
        does not parse is broken as a whole.

        Returns:
            BlockingResult with DENY if lint fails, None if lint passes.
            BlockingResult with ALLOW if linter not found or times out (graceful degradation).
        """
        # The language's own marker wins where it declares one. `ansible.cfg`
        # is NOT a manifest, so the workspace resolver cannot find it -- going
        # resolver-only here would silently drop Ansible's working directory
        # and make the linter fail for the WRONG reason (see the comment on
        # MODULE_ROOT_MARKERS). Every other language falls through to the
        # file's own workspace, which is where its config actually lives.
        workspace = self._workspace_for(file_path)
        resolved_root = resolve_project_root()
        try:
            module_context = resolve_module_context(
                file_path,
                language_name,
                project_root=Path(resolved_root) if resolved_root else workspace.root,
                ansible_configs=self.layout_for(file_path).ansible_configs,
            )
        except GoverningConfigError as exc:
            # A declared config that is not there is a configuration defect,
            # reported loudly rather than linted around.
            return BlockingResult(decision=Decision.DENY, reason=str(exc))
        working_dir = module_context.working_dir(workspace)
        effective_path = module_context.effective_path

        # SECURITY: the PATH is whatever the agent just wrote, so the template
        # is split first and the path substituted as ONE element -- see
        # build_lint_argv, which every strategy template goes through.
        command_parts = build_lint_argv(
            command_template, file_path, strategy, effective_path=effective_path
        )
        # Display only — never re-parsed. `shlex.join` quotes a path containing
        # a space, so the reported command is one someone could actually paste.
        command = shlex.join(command_parts)

        # Resolve the executable BEFORE running it. Strategies name their tools
        # bare (``ruff check {file}``) so they stay environment-independent; it
        # is this handler's job to find that name in the project venv or on
        # PATH. Without this the guard is inert wherever tooling lives in a
        # venv, which is the normal case for a Python project.
        # Looks through a leading `env NAME=VALUE` to the real tool (#526).
        session_path = session_path_from_hook_input(hook_input)
        wrapped = resolve_wrapped_tool(
            command_parts,
            lambda name: self._resolve_executable(name, workspace.bin_dirs, session_path),
        )
        if wrapped is None:
            if lint_tool_is_optional(strategy):
                # An optional linter most projects never adopt: an "install
                # it" line on every edit of its files would be noise (Plan 00621).
                return None
            searched = ", ".join(
                str(directory) for directory in lint_search_dirs(workspace.bin_dirs, session_path)
            )
            session_note = "" if session_path else " (the session's PATH was not available)"
            return BlockingResult(
                decision=Decision.ALLOW,
                context=[
                    f"⚠️ {language_name} lint tool not found ({command_parts[0]}) "
                    f"- looked in, in order: {searched}{session_note}. "
                    f"Install it in one of those directories to enable lint checking."
                ],
            )
        command_parts = wrapped
        timeout_seconds = self._timeout_for(language_name)

        try:
            result = subprocess.run(  # nosec B603 - lint tools are trusted, file path from hook
                command_parts,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                cwd=working_dir,
                env=lint_subprocess_env(module_context.env, session_path),
            )

            if result.returncode != 0:
                error_output = result.stdout
                if result.stderr:
                    error_output = (
                        error_output + "\n" + result.stderr if error_output else result.stderr
                    )

                if not is_findings_exit(strategy, result.returncode):
                    # Not a findings exit (the strategy names its findings codes
                    # and this is not one, or it is 126/127, cannot execute or
                    # command not found): the tool faulted, so the file was
                    # never judged.
                    first_line = (
                        error_output.strip().splitlines()[0] if error_output.strip() else ""
                    )
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {language_name} lint did not reach a verdict "
                            f"({command_parts[0]} exit {result.returncode}), so "
                            f"{Path(file_path).name} was NOT checked"
                            + (f" - {first_line}" if first_line else "")
                        ],
                    )

                if isinstance(strategy, ClassifiesToolUnavailable) and (
                    strategy.is_tool_unavailable_output(error_output)
                ):
                    # The resolved executable ran (no FileNotFoundError) but its
                    # own output says it could not analyse the file -- a missing
                    # component behind a shim (rustup's clippy-driver), or a
                    # missing module context (`go vet` outside a go.mod). Either
                    # way it is not a finding about the file's content, so the
                    # write is ALLOWED unlinted.
                    #
                    # The reason is quoted rather than named: this branch serves
                    # more than one cause, and telling a Go user to "install go"
                    # when go is installed sends them somewhere there is nothing
                    # to find.
                    reason = unavailable_reason(strategy, error_output)
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {language_name} lint did not run ({command_parts[0]} could "
                            f"not analyse this file), so it was NOT checked"
                            + (f" - {reason}" if reason else "")
                        ],
                    )

                if isinstance(strategy, ClassifiesMidEditOutput) and (
                    strategy.is_mid_edit_output(error_output, file_path)
                ):
                    # The tool analysed the file and every finding is expected
                    # while a change spans several edits (an unresolved name
                    # whose declaration is the NEXT edit) or sits in a sibling
                    # file this write did not touch. Show it, do not deny it.
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {language_name} lint reported findings that are expected "
                            f"while a change is half made, or that sit in other files; "
                            f"{Path(file_path).name} was NOT denied. Re-check once the "
                            f"change is complete:\n{error_output.strip()}"
                        ],
                    )

                # A command the project chose has the level the project wants.
                is_own_command = (
                    strategy is not None and command_template == strategy.extended_lint_command
                )
                if (
                    is_own_command
                    and isinstance(strategy, GradesFindings)
                    and strategy.is_advice_only(error_output)
                ):
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {language_name} lint has only notes and style remarks on "
                            f"{Path(file_path).name}, so it was NOT denied:\n"
                            f"{error_output.strip()}"
                        ],
                    )

                introduced: list[LintFinding] | None = None
                if compares_edit and isinstance(strategy, ListsFindingsOfText):

                    def lint_text(argv: list[str], text: str, budget: float) -> str:
                        return subprocess.run(  # nosec B603 - the same trusted lint tool
                            argv,
                            input=text,
                            capture_output=True,
                            text=True,
                            timeout=budget,
                            cwd=working_dir,
                            env=lint_subprocess_env(module_context.env, session_path),
                        ).stdout

                    listing: list[list[str]] = []
                    for of_file in (True, False):
                        listing_command = strategy.text_lint_command(
                            command_template, of_file=of_file
                        )
                        argv = listing_command and resolve_wrapped_tool(
                            build_lint_argv(
                                listing_command, file_path, strategy, effective_path=effective_path
                            ),
                            lambda name: self._resolve_executable(
                                name, workspace.bin_dirs, session_path
                            ),
                        )
                        if argv:
                            listing.append(argv)
                    if len(listing) == 2:
                        introduced = self._introduced_by_edit(
                            hook_input,
                            file_path,
                            strategy,
                            (listing[0], listing[1]),
                            lint_text,
                            timeout_seconds,
                        )
                if introduced is not None and all(
                    is_own_command and finding.is_advice for finding in introduced
                ):
                    besides = " or is only a note" if introduced else ""
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {language_name} lint: every finding in {Path(file_path).name} "
                            f"was there before this edit{besides}, so the edit was NOT "
                            f"denied:\n"
                            f"{error_output.strip()}"
                        ],
                    )

                new_here = ""
                if introduced:
                    listed = "\n".join(
                        f"  line {finding.line}: {finding.rule} {finding.message}"
                        for finding in introduced
                    )
                    new_here = (
                        f"New in this edit (fix these; anything else below was there "
                        f"before):\n{listed}\n\n"
                    )
                dynamic_detail = (
                    f"{language_name} lint FAILED for {Path(file_path).name}\n\n"
                    f"{new_here}{error_output}\n\n"
                    f"Command: {command}"
                )
                config_note = missing_config_note(language_name, module_context)
                if config_note:
                    dynamic_detail = f"{dynamic_detail}\n\n{config_note}"
                if _is_scratch(file_path):
                    return BlockingResult(
                        decision=Decision.ALLOW,
                        context=[
                            f"⚠️ {Path(file_path).name} is a scratch file, so it was NOT "
                            f"denied for this:\n{dynamic_detail}"
                        ],
                    )
                return BlockingResult(
                    decision=Decision.DENY,
                    reason=self._deny_reason(hook_input, dynamic_detail),
                )

        except FileNotFoundError:
            if lint_tool_is_optional(strategy):
                return None
            # Linter not installed - advisory allow (visible in system-reminders)
            return BlockingResult(
                decision=Decision.ALLOW,
                context=[
                    f"⚠️ {language_name} lint tool not found ({command_parts[0]}) "
                    f"- install to enable lint checking"
                ],
            )
        except subprocess.TimeoutExpired:
            # Plan 00309: name the language, the budget spent, and the exact
            # config key that raises it -- a timeout still ALLOWs (fail-open
            # is unchanged), but "silently allows" stops being fully silent.
            budget = self._format_timeout(timeout_seconds)
            config_key = f"handlers.post_tool_use.lint_on_edit.options.timeouts.{language_name}"
            notice = LINT_TIMEOUT_NOTICE.format(
                language=language_name, budget=budget, file_name=Path(file_path).name
            )
            message = (
                f"{notice} - the write was ALLOWED without this check "
                f"passing. Raise the budget via {config_key}: <seconds> if this "
                f"language's linter is genuinely slower than {budget}s."
            )
            logger.warning(
                "lint_on_edit: %s lint timed out after %ss for %s (config key: %s)",
                language_name,
                budget,
                file_path,
                config_key,
            )
            return BlockingResult(decision=Decision.ALLOW, context=[message])

        return None

    @staticmethod
    def _introduced_by_edit(
        hook_input: dict[str, Any],
        file_path: str,
        strategy: ListsFindingsOfText,
        listing: tuple[list[str], list[str]],
        lint_text: Callable[[list[str], str, float], str],
        budget: float,
    ) -> list[LintFinding] | None:
        """The findings this edit brought into the file, or None when that cannot be told.

        ``listing`` holds the command that lists the findings of the file and the one for a
        text, all run within ``budget`` seconds. A finding that only the file shows, for the
        settings or a script beside it, cannot be looked for in the text before the edit. So
        it settles nothing, and neither does a run that lists no finding at all.
        """
        of_file, of_text = listing
        introduced: list[LintFinding] | None = None
        deadline = time.monotonic() + budget
        try:
            after = Path(file_path).read_text(encoding="utf-8")
            before = text_before_edit(hook_input, after)
            if before is not None:
                lists: list[list[LintFinding]] = []
                for argv, text in ((of_file, ""), (of_text, after), (of_text, before)):
                    left = deadline - time.monotonic()
                    listed = (
                        strategy.read_findings(lint_text(argv, text, left)) if left > 0 else None
                    )
                    if listed is None:
                        break
                    lists.append(listed)
                if len(lists) == 3 and lists[0] and not Counter(lists[0]) - Counter(lists[1]):
                    introduced = introduced_findings(before, lists[2], after, lists[0])
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="the findings of an edit that cannot be compared all count as its own",
            )
        return introduced

    def _deny_reason(self, hook_input: dict[str, Any], dynamic_detail: str) -> str:
        """Build a DENY reason, verbose-first/terse-after per (transcript_path, rule_id).

        Plan 00116, Decision G. The dynamic lint tool output is a POST-hoc
        failure report -- it must stay fully present in BOTH the verbose and
        terse forms; only the surrounding "write already landed, fix with
        Edit" teaching prose goes terse on repeat fires.
        """
        rule = _LINT_FAILURE_RULE
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, rule.rule_id):
            message = self._formatter.terse(rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, rule.rule_id)
            message = self._formatter.verbose(rule)

        hint = ownership.hint_once(
            OwnershipHint.QA_FAILURE, hook_input.get(HookInputField.SESSION_ID)
        )
        suffix = f"\n\n{hint}" if hint else ""
        return f"{message}\n\n{dynamic_detail}{suffix}"

    def get_enforcement_status(self, project_root: Path) -> list[str]:
        """Advisory when an active strategy's extended linter is unresolvable.

        Plan 00296 Task 4.1. Only the EXTENDED tool is probed -- the built-in
        default command (``bash -n``, ``python -m py_compile``) is always
        available, so its absence is not a meaningful degradation to report.
        Cheap: reuses `_resolve_executable`'s own filesystem checks
        (`lint_search_dirs` with `is_file` and `X_OK`), no subprocess is run.
        The session's PATH is only known at hook time, so it is not searched
        here; the message says so.
        """
        self._apply_language_filter()
        workspace = resolve_workspace(self._project_registry, project_root, project_root)
        statuses: list[str] = []
        for strategy in self._registry.strategies():
            extended = strategy.extended_lint_command
            if not extended:
                continue
            executable = extended.split()[0]
            if self._resolve_executable(executable, workspace.bin_dirs) is None:
                searched = ", ".join(str(d) for d in lint_search_dirs(workspace.bin_dirs))
                statuses.append(
                    f"lint_on_edit: {strategy.language_name} extended linter "
                    f"'{executable}' not found at {project_root} (looked in, in order: "
                    f"{searched}; the session's own PATH is only known at hook time and "
                    "is also searched then) — falls back to the built-in default "
                    "lint command only."
                )
        return statuses

    def get_claude_md(self) -> str | None:
        return """## lint_on_edit — source writes are linted, and a failure DENIES

Every `Write`/`Edit` to a Python, Shell, Go, PHP, Ruby, Rust, Swift, Kotlin or
Dart file is linted immediately. A lint failure DENIES the tool call.

**YAML is linted in two cases only: Ansible plays and GitHub workflows.** A
`.yml`/`.yaml` file is linted as Ansible when it is plausibly a playbook or a
role task file — by Ansible's own conventions (`playbooks/`, `roles/`, `tasks/`,
`handlers/`, `site.yml`, `play-*`, `playbook-*`) or by carrying a top-level
`- hosts:` / `- import_playbook:` line wherever it sits. A file directly inside a
`.github/workflows/` directory is linted as a GitHub workflow (below). Everything
else sharing the extension is not linted: `hooks-daemon.yaml`, `docker-compose*`,
`.github/dependabot.yml`, `group_vars/`, `host_vars/`, inventories, and any vault
file (never read — it is encrypted). The Ansible cheap tier is `ansible-playbook --syntax-check`, which is what catches a
play that will not LOAD: an unbalanced quote inside a `shell:` block aborts the
whole play at parse time, before `#` means comment. Full `ansible-lint` runs at
the `extended` tier. The linter runs from the nearest directory containing
`ansible.cfg`, because roles and collections resolve relative to it.

**GitHub workflows go to the optional `actions-qa` linter.** A file directly
inside `.github/workflows/` is run through `actions-qa check --file <path>` (the
`actions-qa-ci` project), which owns the rule set. Only exit 1 (findings)
DENIES, with the linter's output. Any other non-zero exit (a wrong command line,
a failed toolchain, no verdict, a file outside a repository root's workflows) is
not a finding: the write is ALLOWED with an advisory that the file was
NOT checked, quoting the linter's first line. When `actions-qa` is not installed the
edit is allowed and lint_on_edit prints nothing; suggesting the linter is
`workflow_linter_advisor`'s job, at session start. Its budget is
`options.timeouts."GitHub Workflow"` (15s by default).

**Rust is checked as a module of its crate, without building the crate.** `rustc`
runs from the directory of the nearest `Cargo.toml`, with that crate's edition
(`package.edition`, the workspace's `[workspace.package].edition` when the package
inherits it, or `2015` when none is set; a file with no `Cargo.toml` keeps
edition 2021). Each file is still compiled alone, so an error that only means it
cannot be resolved outside its crate (`E0432`, `E0433`, `E0463`, `E0583`: a
sibling `use crate::…`, a dependency, the crate imported by an integration test)
is NOT a finding: the write is ALLOWED with an advisory that the file was not
checked. Syntax errors and other compiler errors still DENY.

**Bash-authored files are linted too.** A file a command writes with `>`, `>>`,
`tee` or a `cat <<EOF` heredoc gets the same treatment — so the heredoc route is
no longer the quiet way to land unparseable source. A command can author several
files at once (`tee a.py b.py`); each is linted and the first failure is
reported. Two boundaries are deliberate:

- **Relocation is NOT linted.** `cp`, `mv`, `install` and `dd` move bytes that
  were already on disk, so denying them would report a defect the command did
  not introduce and leave you repairing a file you never wrote.
- **A target that does not exist is NOT linted.** The path is inferred from the
  command text, so a command that failed leaves nothing to check.

Opt out with `handlers.post_tool_use.lint_on_edit.options.lint_bash_writes:
false`, which leaves `Write`/`Edit` linting untouched.

**The write has ALREADY landed on disk.** A PostToolUse denial is a failure
report, not a rollback — the file exists, with your content in it. Fix the
reported problems with `Edit`. Do NOT re-`Write` the file from scratch: that
rewrites content already on disk from memory, and loses anything you no longer
have in hand.

**An `Edit` answers only for the `shellcheck` and `ruff` findings it brought in.** The text
before the edit is linted too, and a finding is old when the same rule said the same
about an equal line. If all are old the edit is ALLOWED and they are listed as an advisory;
otherwise the denial names the new ones first. A `Write`, a file a command writes, the
syntax check, another linter and a `command_overrides` command with its own output format are
judged as a whole file.

Sibling tool calls batched in the same turn are answered independently and
may already have run, so check their results before re-issuing them.

Each language runs a cheap syntax check first (`python -m py_compile`, `bash
-n`, `go vet`, `php -l`, …) and then an optional deeper linter (`ruff`,
`shellcheck`, `golangci-lint`, `rubocop`, …). Tools are resolved from the
file's workspace bin dirs, the daemon's venv, the daemon's `PATH`, the SESSION's
`PATH` (read from the connected hook process) and the existing `~/.local/bin`,
`~/.cargo/bin` and `~/go/bin`, in that order; relative `PATH` entries are never used.

**A linter that is not installed never blocks.** You get an advisory listing
every directory it looked in, in order, saying it
was not found and the write stands — so that message means the check was
SKIPPED, not that it passed. The one exception is the optional workflow linter
above, which is silent when missing. Likewise an advisory saying a file was NOT
checked (the tool could not analyse it, or exited with a code that is not a
finding) means skipped, not passed. That leniency is specific to THIS handler:
`.ts`/`.tsx` files are handled by `validate_eslint_on_write`, which denies on
a timeout and on any failure to run ESLint.

Narrow it under `handlers.post_tool_use.lint_on_edit.options`: `languages`
restricts which languages are checked, `command_overrides` replaces a
language's `default`/`extended` command (set `extended: null` to run only the
syntax check), and `exclude_paths` exempts paths entirely via gitignore-style
globs. The project-wide `daemon.exclude_paths` applies here too; the two are
additive and neither overrides the other.

**In a scratch folder findings are shown and refuse nothing.** The same text is
judged again when it is written to a project path.

**Ansible needs its `ansible.cfg` in effect.** The nearest `ansible.cfg` above
a play is used automatically. A play kept OUTSIDE that config's tree is declared
once, project-wide, under `layout.ansible_configs` (play glob -> repo-relative
`ansible.cfg`, e.g. `{"plays/**": "infra/ansible.cfg"}`); this handler and
`staged_lint_gate` then both run the check from the config's directory with
`ANSIBLE_CONFIG` set. A declared file that does not exist is denied as a
configuration error. A failed Ansible check that ran with no config says so.

**The extended-lint timeout is 15s by default, and configurable per
language.** `options.timeouts.<Language>: <seconds>` (language name matches
the strategy registry, case-insensitive) raises or lowers the budget for one
language without touching the rest — e.g. `timeouts.PHP: 30` for a
cold/lock-contended extended-lint wrapper that is fine warm but exceeds 15s
cold. Fail-open is unchanged: a timeout still ALLOWs, but is now logged and
surfaced as advisory context naming the language, the budget spent, and this
exact config key. An unconfigured language keeps the 15s default; an unknown
language key or a non-positive/non-numeric value is ignored with a logged
warning, never crashes the handler."""

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests aggregated from all registered strategies."""
        tests: list[Any] = []
        seen_languages: set[str] = set()
        for strategy in self._registry.strategies():
            if strategy.language_name in seen_languages:
                continue
            seen_languages.add(strategy.language_name)
            tests.extend(strategy.get_acceptance_tests())
        tests.extend(self._bash_route_acceptance_tests())
        return tests

    def _bash_route_acceptance_tests(self) -> list[Any]:
        """Tests for the Bash write route, which is handler-level, not per-language.

        The per-strategy tests above all drive the `Write` TOOL and are therefore
        English prose -- no shell command can express "use the Write tool". The
        Bash route is the opposite: it IS a shell command, so these are literal
        and machine-executable, which is what `CLAUDE/CodeLifecycle/Features.md`
        asks for wherever a test can be expressed that way.

        Both directions are covered on purpose. A test that only proves the
        denial would pass just as well against a handler that denied every Bash
        command, so the relocation case is what shows the boundary is real.
        """
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        # Plan 00333: inside the gitignored acceptance directory, not /tmp --
        # project_containment denies a Bash write named outside the repo root,
        # and this fixture is authored via a heredoc redirect.
        directory = "untracked/acceptance/acceptance-test-lint-bash"
        return [
            AcceptanceTest(
                title="Bash heredoc authoring invalid Python is DENIED",
                command=(f"cat > {directory}/authored.py <<'EOF'\ndef broken(\nEOF"),
                dispatch_as_bash=True,
                description=(
                    "Plan 00260 Task 3.5. Before this, a heredoc put unparseable Python on "
                    "disk in silence while identical content through Write was denied -- so "
                    "the route that looked safest, because nothing complained, was the only "
                    "unguarded one. The write lands first, so the denial is a failure report "
                    "to repair with Edit, not a rollback."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"authored\.py"],
                safety_notes=(
                    "Writes a temporary Python file inside the gitignored acceptance "
                    "directory; removed by cleanup"
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[
                    f"mkdir -p {directory}",
                    # The heredoc in `command` is what authors this file when a
                    # HUMAN runs the test. A harness never executes the command
                    # -- probes are inert -- so the file has to be established
                    # the same way its sibling below establishes `source.py`.
                    # Without it `_is_lintable` ends at `Path(file_path).
                    # exists()` and the handler correctly declines, which reads
                    # as this test failing when nothing is wrong.
                    f"printf 'def broken(\\n' > {directory}/authored.py",
                ],
                cleanup_commands=[f"rm -rf {directory}"],
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Copying an already-broken file is NOT denied",
                command=(f"cp {directory}/source.py {directory}/copied.py"),
                dispatch_as_bash=True,
                description=(
                    "The boundary that makes the Bash route safe to enable by default. "
                    "`cp` writes a file, and the memory-path guard must see it -- copying "
                    "INTO a guarded directory is a real bypass. A LINTER must not: the bytes "
                    "were already on disk, so denying the copy would report a defect the "
                    "command did not introduce and leave the agent repairing a file it never "
                    "chose to write. The source here is deliberately invalid Python."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Copies a temporary file inside the gitignored acceptance directory; "
                    "removed by cleanup"
                ),
                test_type=TestType.ADVISORY,
                setup_commands=[
                    f"mkdir -p {directory}",
                    f"printf 'def broken(\\n' > {directory}/source.py",
                ],
                cleanup_commands=[f"rm -rf {directory}"],
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
        ]
