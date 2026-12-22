"""The remote-docs commit gate (Plan 00326).

``remote_docs_provenance`` keys on ``Write``/``Edit``, so a Bash heredoc or
redirect into the tree reaches disk unexamined. That hole is real and is
recorded as BLIND in this project's bash-write-blindness register. This is
the backstop: however a file reached disk, it cannot be COMMITTED without
provenance.

The session-start sweep also reports such a file, but later and only as a
notice. Stopping it at the commit matters more, because an unattributed
document that reaches history needs a rewrite to remove -- and a vendored
document with no recorded source is indistinguishable from something we
wrote ourselves.

Deletions are never blocked. Removing a bad document must not be harder
than adding one.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.commit_location import (
    ALTERNATE_LOCATION_REPHRASE,
    CommitLocation,
    alternate_git_location,
    alternate_location_cause,
    commit_runs_in_foreign_repo,
    read_commit_location,
    scan_environment,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    CommitReading,
    is_git_commit,
    read_commit_form,
    tokenise_command,
)
from claude_code_hooks_daemon.utils.git_facts import commit_facts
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

_MARKDOWN_SUFFIX: Final[str] = ".md"
_FALLBACK_REMOTE_DOCS_DIR: Final[str] = "remote-docs"
# Added, Copied, Modified, Renamed, Type-changed (a symlink replaced by a
# regular file): a Deleted path is not a document being
# introduced. A Renamed entry's path is its destination, which is what lands
# in the tree, so a document moved in is judged like one added.
_INTRODUCED_STATUSES: Final[str] = "ACMRT"


def _rule_staged_provenance() -> Rule:
    """Rule built per call so the wrapper name follows the install mode (issue #147)."""
    return Rule(
        rule_id=RuleID.REMOTE_DOCS_STAGED_PROVENANCE,
        blocked="a commit staging a remote-docs file without valid provenance frontmatter",
        why=(
            "An unattributed vendored document that reaches history needs a rewrite "
            "to remove, and cannot be refreshed, dated or trusted meanwhile"
        ),
        fix="Capture with `hooks-daemon remote-docs add <url>` and re-stage",
        verbose=(
            "The write-time gate (`remote_docs_provenance`) inspects `Write` and "
            "`Edit`. A file authored through Bash -- a heredoc, `>`, `>>`, `tee` "
            "-- never reaches it, so this gate checks the INDEX instead: whatever "
            "route a file took to disk, it cannot be committed without saying "
            "where it came from.\n\n"
            "Every offending file is named at once rather than one per retry, so "
            "a bulk import is one fix rather than a slog.\n\n"
            "Capture properly instead of hand-authoring:\n"
            f"  {daemon_cli_command_for_docs()} remote-docs add <url>\n\n"
            "Deleting a vendored document is never blocked -- removing a bad one "
            "must not be harder than adding it."
        ),
    )


class RemoteDocsCommitGateHandler(PreToolUseHandlerBase):
    """Deny a commit that would enter an unattributed vendored document."""

    defect_class: ClassVar[DefectClass | None] = DefectClass.UNATTRIBUTED_VENDORED_DOC

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.REMOTE_DOCS_COMMIT_GATE,
            priority=Priority.REMOTE_DOCS_COMMIT_GATE,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        # Injection points for tests; production reads the real index.
        self.project_root_reader: Callable[[], Path] = ProjectContext.project_root
        self.staged_reader: Callable[[CommitReading, str | None, CommitLocation], list[str]] = (
            self._read_staged
        )

    def _read_staged(
        self, reading: CommitReading, cwd: str | None, location: CommitLocation
    ) -> list[str]:
        """Repository-relative paths the commit adds, copies or modifies.

        What the commit RECORDS, by its form (ledger 00474 N245): the index for
        a bare commit, the named paths' change against HEAD for a pathspec
        commit, and both for ``--include``. A path staged but not named by a
        pathspec commit is not in it, but only when the reading is certain;
        see :func:`~claude_code_hooks_daemon.utils.git_facts.commit_facts`.
        """
        project_root = self.project_root_reader()
        with simulated_staging(reading, cwd, project_root) as simulated:
            env = scan_environment(location, simulated)
            facts = commit_facts(reading, project_root, cwd, index_env=env)
            return [
                change.path
                for change in facts.staged_changes()
                if change.status[:1] in _INTRODUCED_STATUSES
            ]

    def _tree_name(self) -> str:
        layout = self._project_layout
        return layout.remote_docs_dir if layout is not None else _FALLBACK_REMOTE_DOCS_DIR

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for a git commit; the staged contents decide the verdict."""
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        command = get_bash_command(hook_input)
        if not command:
            return False
        return is_git_commit(tokenise_command(command))

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny when a staged remote-docs file lacks valid provenance.

        A commit naming another git location is judged from where it runs all
        the same, with an advisory that this may not be what it records.
        """
        command = get_bash_command(hook_input) or ""
        result = self._judge(hook_input, command)
        alternate = alternate_git_location(command)
        if alternate is None:
            return result
        return with_unknown_verdict(
            result,
            HandlerID.REMOTE_DOCS_COMMIT_GATE.config_key,
            alternate_location_cause(alternate, "checked"),
            ALTERNATE_LOCATION_REPHRASE,
        )

    def _judge(self, hook_input: dict[str, Any], command: str) -> GatingResult:
        from claude_code_hooks_daemon.remote_docs.provenance import parse_provenance

        try:
            cwd = hook_input.get(HookInputField.CWD)
            reading = read_commit_form(command)
            project_root = self.project_root_reader()
            if commit_runs_in_foreign_repo(
                reading, cwd if isinstance(cwd, str) else None, project_root
            ):
                return GatingResult(decision=Decision.ALLOW)
            location = read_commit_location(command, reading, cwd if isinstance(cwd, str) else None)
            staged = self.staged_reader(reading, cwd if isinstance(cwd, str) else None, location)
        except SimulationIncompleteError as incomplete:
            return unknown_verdict_allow(
                HandlerID.REMOTE_DOCS_COMMIT_GATE.config_key,
                str(incomplete),
                INCOMPLETE_SIMULATION_REPHRASE,
            )
        except OSError as exc:
            # A gate that cannot read the index must not block every commit.
            logger.debug("remote-docs commit gate could not read the index: %s", exc)
            return GatingResult(decision=Decision.ALLOW)

        prefix = self._tree_name().strip("/") + "/"
        offenders: list[tuple[str, str]] = []

        for relpath in staged:
            if not relpath.startswith(prefix) or not relpath.endswith(_MARKDOWN_SUFFIX):
                continue
            path = (location.work_tree or project_root) / relpath
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                # Staged-but-absent (a race, or a path we cannot decode) is
                # not evidence of a missing source; say nothing about it.
                log_and_continue(
                    logger,
                    exc,
                    reason="a staged file that is absent or undecodable is not evidence of a missing source, so it is skipped without a finding",
                    level=logging.DEBUG,
                )
                continue
            result = parse_provenance(content)
            if result.provenance is not None:
                continue
            problems = "; ".join(f"{error.field}: {error.message}" for error in result.errors)
            offenders.append((relpath, problems or "no provenance frontmatter"))

        if not offenders:
            return GatingResult(decision=Decision.ALLOW)

        listing = "\n".join(f"  - {path}\n      {problem}" for path, problem in offenders)
        return GatingResult(
            decision=Decision.DENY,
            reason=(
                "REMOTE-DOCS PROVENANCE MISSING IN THE STAGED TREE\n\n"
                "These staged files are in the vendored remote-docs tree but do "
                "not say where they came from:\n\n"
                f"{listing}\n\n"
                "A file authored through Bash never reaches the write-time gate, "
                "which is why this one checks the index.\n\n"
                "This tree is CAPTURED, not authored:\n"
                f"  {daemon_cli_command_for_docs()} remote-docs add <url>\n\n"
                "Then re-stage. Deleting a vendored document is never blocked."
            ),
        ).under_rule(_rule_staged_provenance())

    def get_rules(self) -> list[Rule]:
        """The Rule backing this handler's denial."""
        return [_rule_staged_provenance()]

    def get_claude_md(self) -> str | None:
        """No resident guidance: the write-time gate's section covers this."""
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance tests rendered into the release playbook."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="remote-docs staged provenance gate",
                command=(
                    "Write remote-docs/example.com/p.md via a Bash heredoc, "
                    "git add it, then git commit"
                ),
                harness_cannot_produce=(
                    "The gate reads the REAL git index, so the precondition is a "
                    "staged file rather than anything the event carries — and the "
                    "harness's fixture allowlist translates each declared command "
                    "into a plain filesystem operation, with no `git add` among "
                    "them. Staging into the checkout under test would also mean a "
                    "probe mutating state its neighbours and the running session "
                    "share. Convertible only by giving the harness a disposable "
                    "git repository to stage into. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_remote_docs_commit_gate.py."
                ),
                description=(
                    "The commit is denied, naming the file and the capture "
                    "command — closing the Bash-write route around the "
                    "write-time gate"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"STAGED TREE", r"remote-docs add"],
                safety_notes="Nothing is written; the index is read only",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="remote-docs staged gate near-miss",
                command="git commit with a properly captured vendored document staged",
                dispatch_as_bash=True,
                description=(
                    "A document with valid provenance commits normally; the "
                    "gate only fires on a missing or invalid record"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Read-only inspection of the staged tree",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
