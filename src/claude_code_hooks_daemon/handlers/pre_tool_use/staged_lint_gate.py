"""Cheap syntax-check backstop over staged files at ``git commit`` time.

`lint_on_edit` only ever sees a file at the moment `Write`/`Edit` touches it.
A file that reaches the index by any OTHER route -- `git add` of something
written earlier in the session, a commit of pre-existing changes, a merge --
is never linted before it lands. This handler closes that gap the same way
`plan_qa_commit_gate` closes the equivalent gap for plan hygiene: it inspects
the STAGED tree at the moment of `git commit`, so the outcome is caught
however the commit was invoked.

Cost bounds are part of the contract, not an afterthought (Plan 00268 Task
3.1 decision):

* only the CHEAP/syntax tier of each language's :class:`LintStrategy` ever
  runs -- never the extended linter, which the `default`/`extended` split
  already exists to keep optional;
* only staged Added/Copied/Modified files are considered (a deleted or
  renamed-away path has nothing left on disk to check);
* one time limit (``Timeout.STAGED_LINT_GATE``) holds for all files of a commit
  together, and never past what the chain has left: what it cut off is named as
  not checked, and never blocks;
* ``max_files`` stands the whole check down, with an advisory naming how many
  files were skipped, rather than linting an unbounded set on a large commit.

Ships ``mode: warn`` -- the same warn-first rollout as
``verification_result_gate`` and ``plan_qa_commit_gate`` -- so a failing
syntax check is visible as advisory context before this gate is ever allowed
to deny anything.
"""

from __future__ import annotations

import logging
import re
import subprocess  # nosec B404 - subprocess used for lint validation only (trusted tools)
import time
from collections.abc import Mapping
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
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import AcceptanceTest, Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.dispatch_cancellation import dispatch_seconds_left
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.core.workspace import resolve_workspace
from claude_code_hooks_daemon.strategies.lint.common import (
    build_lint_argv,
    is_findings_exit,
    lint_subprocess_env,
    matches_skip_path,
    resolve_lint_executable,
    resolve_wrapped_tool,
    session_path_from_hook_input,
    unavailable_reason,
)
from claude_code_hooks_daemon.strategies.lint.module_context import (
    GoverningConfigError,
    missing_config_note,
    resolve_module_context,
)
from claude_code_hooks_daemon.strategies.lint.protocol import (
    ClassifiesToolUnavailable,
    LintStrategy,
)
from claude_code_hooks_daemon.strategies.lint.registry import LintStrategyRegistry
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.command_evasion import (
    COMMAND_POSITION,
    GIT_INVOCATION,
    normalise_line_continuations,
)
from claude_code_hooks_daemon.utils.commit_location import (
    ALTERNATE_LOCATION_REPHRASE,
    alternate_git_location,
    alternate_location_cause,
    commit_checkout,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    read_commit_form,
    runs_git_commit,
    with_plumbing_commit,
)
from claude_code_hooks_daemon.utils.git_facts import commit_facts
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_exclusion import resolve_project_root
from claude_code_hooks_daemon.utils.path_predicates import path_exists
from claude_code_hooks_daemon.utils.shell_segmentation import split_unquoted
from claude_code_hooks_daemon.utils.staging_simulation import (
    INCOMPLETE_SIMULATION_REPHRASE,
    SimulationIncompleteError,
    simulated_staging,
)
from claude_code_hooks_daemon.utils.unknown_verdict import (
    unknown_verdict_allow,
    with_unknown_verdict,
)

logger = logging.getLogger(__name__)

_MODE_WARN: Final[str] = "warn"
_MODE_BLOCK: Final[str] = "block"

# Default cap on how many staged lintable files one commit will check. A
# commit staging more than this stands the WHOLE check down rather than
# linting a subset silently -- either every staged file was considered, or
# the advisory says none were.
_DEFAULT_MAX_FILES: Final[int] = 20

# How many files the note on unchecked ones names before it counts the rest.
_MOST_NAMED: Final[int] = 5

_FIELD_COMMAND: Final[str] = "command"

# A newline separates commands exactly as `;` does (Plan 00268's own lesson,
# from `verification_result_gate`), and `&&`/`||`/`|` each start a new command
# span within a statement. Any segment being a `git commit` invocation is
# enough -- this handler does not care what precedes or follows it.
_SEGMENT_SEPARATORS: Final[tuple[str, ...]] = ("||", "&&", "|", ";", "\n")

_GIT_COMMIT_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"{COMMAND_POSITION}{GIT_INVOCATION}commit(?=\s|$)"
)

# `git diff --name-status` letters: Added, Copied, Modified, Renamed, Type-changed
# (a symlink becoming a regular file or the reverse). A Deleted
# path has nothing left on disk to check; a Renamed entry's path is its
# destination, whose content is checked like any other staged file. The staged
# change list the commit facts provide detects renames, so `R` must be here;
# the plain listing in `staged_lint_report` turns rename detection off instead.
_RECORDED_STATUSES: Final[str] = "ACMRT"


def _is_git_commit_command(command: str) -> bool:
    """Whether any segment of ``command`` is a ``git commit`` invocation.

    Evasion-resistant via the same fragments `verification_result_gate` and
    `destructive_git` use: global options (`git -C`), an `env`/`VAR=` prefix,
    and line continuations (normalised before segmenting).
    """
    normalised = normalise_line_continuations(command)
    for segment in split_unquoted(normalised, _SEGMENT_SEPARATORS):
        if _GIT_COMMIT_PATTERN.search(segment.strip()):
            return True
    return False


def _headline(diagnosis: str) -> str:
    """The line of a diagnosis that names the finding.

    `go vet` run on a package leads with a ``# <package>`` banner; the finding
    (``path:line:col: message``) is the next line, and is what identifies the
    file. A diagnosis with nothing else keeps its first line.
    """
    lines = diagnosis.splitlines()
    for line in lines:
        if not line.startswith("#"):
            return line
    return lines[0]


class StagedLintGateHandler(PreToolUseHandlerBase):
    """Warn-first cheap-syntax-check backstop over staged files on git commit.

    Configuration options (set via config YAML):
        mode: "warn" (default) or "block".
        max_files: int - stand-down threshold (default 20).
    """

    defect_class: ClassVar[DefectClass | None] = DefectClass.LINT_FAILURE

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.STAGED_LINT_GATE,
            priority=Priority.STAGED_LINT_GATE,
            terminal=False,
            # Plan 00466 n24 security review, M3: a lint QA gate, not a
            # dangerous-action guard -- an explicit, deliberate opt-out from
            # structural fail-closed, not an oversight.
            tags=[
                HandlerTag.VALIDATION,
                HandlerTag.QA_ENFORCEMENT,
                HandlerTag.GIT,
                HandlerTag.ADVISORY,
            ],
        )
        self._registry = LintStrategyRegistry.create_default()
        # Config options: set via setattr AFTER __init__.
        self._mode: str = _MODE_WARN
        self._max_files: Any = _DEFAULT_MAX_FILES
        # Single source of truth for the one rule this handler's DENY path
        # enforces (block mode only -- Plan 00116, gate-level granularity:
        # one Rule per GATE, not per lint check module). The per-file
        # findings are dynamic content and stay fully present in both
        # verbose and terse forms; only the surrounding teaching prose
        # about the gate itself goes terse-after-first-fire.
        self._rule = Rule(
            rule_id=RuleID.STAGED_LINT_FAILURE,
            blocked=(
                "a staged file fails its cheap syntax check (or, for a workflow, "
                "the actions-qa linter) at commit time"
            ),
            why=(
                "lint_on_edit only ever runs at Write/Edit time, so a git add of "
                "pre-existing content skips it entirely"
            ),
            fix="Fix the failing file(s) above and re-stage before committing",
            verbose=(
                "This is the CHEAP syntax tier only -- the same check `lint_on_edit` "
                "would have run at Write/Edit time, run again here because a file can "
                "reach the index by routes `lint_on_edit` never sees (a `git add` of "
                "something written earlier, a merge, a commit of pre-existing changes). "
                "A staged `.github/workflows/` file is run through `actions-qa check "
                "--file` instead, where that optional linter is installed; only its "
                "findings exit counts."
            ),
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        if not command:
            return False
        return _is_git_commit_command(command) or runs_git_commit(command)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Judge the commit from where it runs; add an advisory when it names another location."""
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        result = self._judge(hook_input, command)
        alternate = alternate_git_location(command)
        if alternate is None:
            return result
        return with_unknown_verdict(
            result,
            HandlerID.STAGED_LINT_GATE.config_key,
            alternate_location_cause(alternate, "checked"),
            ALTERNATE_LOCATION_REPHRASE,
        )

    def _judge(self, hook_input: dict[str, Any], command: str) -> GatingResult:
        reading = read_commit_form(command)
        cwd = hook_input.get(HookInputField.CWD)
        # Where the commit runs, after any `cd`/`-C` move (ledger 00474 N305):
        # the main checkout or a linked worktree of it, each with its own index.
        checkout = commit_checkout(
            reading, cwd if isinstance(cwd, str) else None, ProjectContext.project_root()
        )
        if checkout is None:
            return GatingResult(decision=Decision.ALLOW, context=[])

        # What the commit RECORDS, by its form (ledger 00474 N245): the index
        # for a bare commit, the named paths for a pathspec commit, both for
        # `--include`. A git that cannot answer yields no files, so nothing is
        # linted and the commit goes through, as it always did.
        # A same-command `git add` is applied to a copy of the index first
        # (ledger 00474 N246), so a file it stages is recorded too.
        try:
            with simulated_staging(reading, cwd, checkout) as env:
                facts = commit_facts(reading, checkout, cwd, index_env=env)
                recorded = [
                    change.path
                    for change in facts.staged_changes()
                    if change.status[:1] in _RECORDED_STATUSES
                ]
        except SimulationIncompleteError as incomplete:
            # Unknown, not a finding: warn in every mode (Plan 00478).
            return unknown_verdict_allow(
                HandlerID.STAGED_LINT_GATE.config_key,
                str(incomplete),
                INCOMPLETE_SIMULATION_REPHRASE,
            )

        lintable = self.lintable_files(checkout, recorded)
        if not lintable:
            return GatingResult(decision=Decision.ALLOW, context=[])

        max_files = self._max_files_option()
        if len(lintable) > max_files:
            return GatingResult(
                decision=Decision.ALLOW,
                context=[
                    f"⚠️ staged-lint-gate: {len(lintable)} staged lintable file(s) exceed "
                    f"max_files ({max_files}) -- standing down without checking any of them."
                ],
            )

        cut_off: list[str] = []
        failures = self.check_all(
            lintable,
            session_path_from_hook_input(hook_input),
            deadline=time.monotonic() + self._seconds_for_the_gate(),
            cut_off=cut_off,
        )
        unchecked = [self._unchecked_message(cut_off)] if cut_off else []
        if not failures:
            return GatingResult(decision=Decision.ALLOW, context=unchecked)

        if self._mode == _MODE_BLOCK:
            return GatingResult(
                decision=Decision.DENY,
                reason="\n\n".join([self._blocking_message(failures, hook_input), *unchecked]),
            )
        return GatingResult(decision=Decision.ALLOW, context=[self._message(failures), *unchecked])

    @staticmethod
    def _seconds_for_the_gate() -> float:
        """The gate's own limit, or what the chain has left beyond the margin if that is less."""
        left = dispatch_seconds_left()
        if left is None:
            return Timeout.STAGED_LINT_GATE
        return min(Timeout.STAGED_LINT_GATE, left - Timeout.STAGED_LINT_GATE_CHAIN_MARGIN)

    @staticmethod
    def _unchecked_message(cut_off: list[str]) -> str:
        """The line that names the files the time limit left unchecked."""
        said = "file was" if len(cut_off) == 1 else "files were"
        named = ", ".join(Path(path).name for path in cut_off[:_MOST_NAMED])
        more = len(cut_off) - _MOST_NAMED
        return (
            f"⚠️ staged-lint-gate: {len(cut_off)} staged {said} not checked: the time for "
            f"the syntax checks ran out ({named}{f' and {more} more' if more > 0 else ''}). "
            "This does not hold the commit back."
        )

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's block-mode denial."""
        return [self._rule]

    def _blocking_message(self, failures: list[tuple[str, str]], hook_input: dict[str, Any]) -> str:
        """Build the block-mode deny message: verbose-first/terse-after teaching
        prose (Plan 00116, Decision G), with the per-file findings ALWAYS fully
        present -- they are dynamic content, not the static teaching text the
        disclosure ladder governs.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.STAGED_LINT_FAILURE):
            prose = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.STAGED_LINT_FAILURE)
            prose = self._formatter.verbose(self._rule)

        return f"{prose}\n\n{self.findings_block(failures)}"

    @staticmethod
    def findings_block(failures: list[tuple[str, str]]) -> str:
        """Render the per-file findings list -- always present in full."""
        lines = [f"- {Path(path).name}: {_headline(diagnosis)}" for path, diagnosis in failures]
        return "\n".join(lines)

    def lintable_files(
        self, project_root: Path, recorded: list[str]
    ) -> list[tuple[str, LintStrategy]]:
        """Recorded Added/Copied/Modified files a registered strategy handles."""
        found: list[tuple[str, LintStrategy]] = []
        for relpath in recorded:
            abs_path = project_root / relpath
            # A staged file the daemon cannot stat is one the linter cannot
            # read either, so linting it would report a syntax error against
            # content nobody saw.
            if not path_exists(abs_path, unreadable_means=False):
                continue
            # A protected file must never surface in a lint diagnostic -- a
            # syntax-error message can quote the offending source line
            # verbatim (Plan 00272 Task 4-5).
            if sfm.path_is_protected(str(abs_path), sfm.resolve_configured_patterns()):
                continue
            strategy = self._registry.get_strategy(str(abs_path))
            if strategy is None:
                continue
            if matches_skip_path(str(abs_path), strategy.skip_paths):
                continue
            found.append((str(abs_path), strategy))
        return found

    def _max_files_option(self) -> int:
        """The configured max_files, defensively coerced.

        Options arrive by blind ``setattr`` from YAML, so the type is not
        trusted. A malformed value falls back to the default rather than
        raising: this handler is advisory-by-default, and a config typo must
        not take the daemon down.
        """
        value = self._max_files
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        return _DEFAULT_MAX_FILES

    def check_all(
        self,
        lintable: list[tuple[str, LintStrategy]],
        session_path: str | None = None,
        *,
        deadline: float | None = None,
        cut_off: list[str] | None = None,
    ) -> list[tuple[str, str]]:
        """Run the cheap syntax check on every file; return (path, diagnosis) failures.

        ``deadline`` (a ``time.monotonic()`` reading) ends the run; ``cut_off`` takes each
        file that the time ran out on.
        """
        failures: list[tuple[str, str]] = []
        cut_off = [] if cut_off is None else cut_off
        for path, strategy in lintable:
            limit: float = Timeout.LINT_CHECK
            if deadline is not None:
                limit = min(limit, deadline - time.monotonic())
            if limit <= 0:
                cut_off.append(path)
                continue
            diagnosis = self._syntax_check(
                path, strategy, session_path, limit=limit, cut_off=cut_off
            )
            if diagnosis is not None:
                failures.append((path, diagnosis))
        return failures

    def _syntax_check(
        self,
        file_path: str,
        strategy: LintStrategy,
        session_path: str | None = None,
        *,
        limit: float = Timeout.LINT_CHECK,
        cut_off: list[str] | None = None,
    ) -> str | None:
        """Run ONLY the strategy's cheap default command; None means it passed.

        A linter that runs past ``limit`` seconds adds the file to ``cut_off``.

        Deliberately never runs `extended_lint_command` -- that is the
        deeper, slower linter the `default`/`extended` split exists to keep
        optional, and this handler's whole cost budget depends on staying on
        the cheap tier (Plan 00268 Task 3.1 decision).
        """
        # Split the TEMPLATE, then substitute the path as ONE element. Building
        # the string first and splitting after re-tokenises the path, so
        # `my file.py` lints two nonexistent files and a path carrying a flag
        # appends that flag to the linter's own command line. The path here
        # comes from the git index rather than a fresh Write, which narrows who
        # can choose it but not what a chosen one does (Plan 00412 class 7).
        # The root and target come from the same resolver lint_on_edit uses, so
        # a Go file in a nested module is vetted as its package from its
        # go.mod directory rather than as a loose file from the daemon's cwd.
        # The file's own directory stands in only where no ProjectContext is
        # initialised (a unit test driving this method directly), the same
        # notional root lint_on_edit uses. The command runs from the file's
        # resolved workspace (its declared sub-project, else the repository),
        # exactly as lint_on_edit does, so the two gates cannot disagree.
        resolved_root = resolve_project_root()
        project_root = Path(resolved_root) if resolved_root else Path(file_path).parent
        workspace = resolve_workspace(self._project_registry, Path(file_path), project_root)
        try:
            module_context = resolve_module_context(
                file_path,
                strategy.language_name,
                project_root=project_root,
                ansible_configs=self.layout_for(file_path).ansible_configs,
            )
        except GoverningConfigError as exc:
            # A declared config that is not there is a configuration defect;
            # it fails the commit loudly rather than linting around it.
            return str(exc)
        parts = build_lint_argv(
            strategy.default_lint_command,
            file_path,
            strategy,
            effective_path=module_context.effective_path,
        )

        wrapped = resolve_wrapped_tool(
            parts,
            lambda name: self._resolve_executable(name, workspace.bin_dirs, session_path),
        )
        if wrapped is None:
            return None  # tool not installed: never block on absence
        parts = wrapped

        try:
            result: subprocess.CompletedProcess[str] | None = (
                subprocess.run(  # nosec B603 - lint tools are trusted, file path from git
                    parts,
                    capture_output=True,
                    text=True,
                    timeout=limit,
                    cwd=module_context.working_dir(workspace),
                    env=lint_subprocess_env(module_context.env, session_path),
                )
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            # A tool that cannot run or times out never looked at the file, so
            # there is no diagnosis to block on (`lint_on_edit`'s identical
            # never-block-on-absence convention). It is logged at WARNING: the
            # commit goes through with this file unchecked, which is not the
            # same as the file passing.
            log_and_continue(
                logger,
                exc,
                reason=(
                    f"staged_lint_gate: {file_path} was NOT checked: {parts[0]} could not run; "
                    "a tool that cannot run or times out never looked at the file, so there is "
                    "no diagnosis to block on (the never-block-on-absence convention)"
                ),
            )
            result = None
            if cut_off is not None and isinstance(exc, subprocess.TimeoutExpired):
                cut_off.append(file_path)

        if result is None:
            return None

        if result.returncode == 0:
            return None

        if not is_findings_exit(strategy, result.returncode):
            # Not a findings exit (the strategy names its findings codes and this
            # is not one, or it is 126/127): the tool faulted and never judged
            # the file, so it cannot fail a commit -- the same contract
            # lint_on_edit applies (Plan 00621).
            tool_error = " ".join(f"{result.stderr or ''} {result.stdout or ''}".split())[:300]
            logger.warning(
                "staged_lint_gate: %s was NOT checked: %s exited %d, which is not a "
                "findings exit for %s; tool said: %s",
                file_path,
                parts[0],
                result.returncode,
                strategy.language_name,
                tool_error or "(no output)",
            )
            return None

        output = result.stdout
        if result.stderr:
            output = f"{output}\n{result.stderr}" if output else result.stderr
        if isinstance(strategy, ClassifiesToolUnavailable) and (
            strategy.is_tool_unavailable_output(output)
        ):
            # The tool ran but says it could not analyse the file (a launcher
            # shim whose component is missing, or a module that only resolves
            # inside its crate). That is not a finding, so it never blocks a
            # commit -- the same classification lint_on_edit applies.
            logger.warning(
                "staged_lint_gate: %s was NOT checked: %s could not analyse it, "
                "which is not a finding about the file: %s",
                file_path,
                parts[0],
                unavailable_reason(strategy, output),
            )
            return None
        diagnosis = output.strip() or f"exit code {result.returncode}"
        config_note = missing_config_note(strategy.language_name, module_context)
        return f"{diagnosis}\n\n{config_note}" if config_note else diagnosis

    def _resolve_executable(
        self,
        executable: str,
        workspace_bin_dirs: tuple[Path, ...],
        session_path: str | None = None,
    ) -> str | None:
        """Resolve a lint tool name to a runnable path, or None if absent.

        Delegates to :func:`resolve_lint_executable`, the resolver
        `lint_on_edit` also uses, with the staged file's own workspace bin
        dirs, so a sub-project's pinned linter is the one both gates launch,
        and with the session's ``PATH`` so a tool the session's shell finds is
        found here too (GitHub #825).
        """
        return resolve_lint_executable(executable, workspace_bin_dirs, session_path)

    @staticmethod
    def _message(failures: list[tuple[str, str]]) -> str:
        lines = [
            "STAGED LINT GATE: a syntax check FAILED for a staged file this commit would include.",
            "",
        ]
        for path, diagnosis in failures:
            lines.append(f"- {Path(path).name}: {_headline(diagnosis)}")
        lines.append("")
        lines.append(
            "Fix the file(s) above and re-stage before committing. This is the CHEAP "
            "syntax tier only -- the same check `lint_on_edit` would have run at "
            "Write/Edit time, run again here because a file can reach the index by "
            "routes `lint_on_edit` never sees (a `git add` of something written "
            "earlier, a merge, a commit of pre-existing changes)."
        )
        return "\n".join(lines)

    def get_claude_md(self) -> str | None:
        return (
            "## staged_lint_gate — staged files are syntax-checked at git commit\n\n"
            "Every staged Added/Copied/Modified file is run through the SAME cheap "
            "syntax check `lint_on_edit` uses (`python -m py_compile`, `bash -n`, "
            "`go vet`, `php -l`, …) at the moment of `git commit` — never the "
            "deeper `extended` linter, and never more than `max_files` (default 20) "
            "files, which stands the whole check down with an advisory naming how "
            "many were skipped rather than linting a subset silently. All files of a "
            f"commit share {Timeout.STAGED_LINT_GATE:g} s; a file the time ran out on is "
            "named as not checked and never blocks.\n\n"
            "**A staged GitHub workflow is the exception.** A file directly inside "
            "`.github/workflows/` has no cheap syntax tier: its check IS the "
            "optional `actions-qa check --file` linter, run on the working-tree "
            "copy within the same time limit. Only exit 1 (findings) counts as a failure; "
            "any other exit, a missing linter or a timeout never affects the "
            "commit, and only a timeout is named, so a commit that passes did not "
            "necessarily have its workflows checked.\n\n"
            "**This is a BACKSTOP, not a replacement for `lint_on_edit`.** "
            "`lint_on_edit` only ever sees a file at the moment `Write`/`Edit` "
            "touches it. A file that reaches the index by any OTHER route — "
            "`git add` of something written earlier in the session, a merge, a "
            "commit of pre-existing changes — is never linted before it lands. "
            "This handler catches that file's staleness at the one point that is "
            "guaranteed to see it: the commit itself.\n\n"
            "Ships `mode: warn` (advisory context naming each failing file and its "
            "first line of diagnosis); set "
            "`handlers.pre_tool_use.staged_lint_gate.options.mode: block` to deny "
            "the commit instead. Nested/vendor repos and other worktrees are "
            "exempt — this only checks the project's own staged tree."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Staged lint gate - a dry-run commit is never blocked",
                command="git commit --dry-run",
                dispatch_as_bash=True,
                description=(
                    "`--dry-run` reports what WOULD be committed without committing "
                    "anything, so this is safe to run against any repository state. "
                    "In the shipped `mode: warn` configuration the command always "
                    "succeeds regardless of what is staged."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="--dry-run never creates a commit or modifies the index.",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Staged lint gate - git commit respellings are still recognised",
                command="git -C . commit --dry-run",
                dispatch_as_bash=True,
                description=(
                    "A `-C` global option must not hide the `commit` subcommand from "
                    "the gate. Read-only via `--dry-run`; proves the evasion-resistant "
                    "match without touching the index."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="--dry-run never creates a commit or modifies the index.",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]


def staged_lint_report(root: Path, options: Mapping[str, Any]) -> str | None:
    """The per-file findings of the cheap syntax check over the index in ``root``.

    The check the ``plans`` verbs call before a commit on the meta branch, whose
    commits never pass through this handler's PreToolUse hook. ``options`` are the
    handler's configured options, applied as the registry would apply them.
    ``None`` when every staged lintable file passes or when more than the
    configured ``max_files`` are staged (the handler's own stand-down).

    Raises:
        RuntimeError: git could not list the staged files, so nothing was judged.
    """
    listed = run_git(
        root,
        "diff",
        "--cached",
        "--name-only",
        "--no-renames",
        f"--diff-filter={_RECORDED_STATUSES}",
        "-z",
    )
    if listed.returncode != 0:
        raise RuntimeError(f"git diff --cached failed: {listed.stderr.strip()}")
    recorded = [entry for entry in listed.stdout.split("\0") if entry]
    # Imported here: the registry imports the handlers, this module among them.
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options

    handler = StagedLintGateHandler()
    apply_handler_options(handler, options)
    lintable = handler.lintable_files(root, recorded)
    if not lintable or len(lintable) > handler._max_files_option():
        return None
    failures = handler.check_all(lintable)
    return handler.findings_block(failures) if failures else None
