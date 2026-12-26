"""Refuse a commit that puts the config ahead of the release the project pins (Plan 00645).

``daemon.expected_version`` names the release every checkout of the project
installs. A key that release does not know stops its daemon from starting, so a
config committed ahead of its pin breaks every other checkout, while the one
that wrote it (running a newer daemon) sees nothing wrong.

The pin and the keys are read from the SAME text, the one the commit records,
so a commit that raises the pin and sets the new key together passes.

Only a key the pinned release refuses is denied, and only when the commit
brings it in: a config that was ahead already must stay editable, or a commit
that takes one of two such keys out could not be made. Everything else is said
and allowed. A project without a pin is never judged.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.pin_check import PinFinding
from claude_code_hooks_daemon.config.pin_report import (
    PinState,
    ahead_lines,
    listed,
    note_lines,
    report_on,
)
from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.handlers.pre_tool_use.guard_config_commit_gate import (
    CONFIG_RELATIVE_PATH,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.commit_location import (
    ALTERNATE_LOCATION_REPHRASE,
    alternate_git_location,
    alternate_location_cause,
    commit_checkout,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    is_git_commit,
    read_commit_form,
    tokenise_command,
    with_plumbing_commit,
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

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.CONFIG_AHEAD_OF_PIN,
    blocked="a commit whose hooks-daemon.yaml sets a key the release in its own `daemon.expected_version` refuses",
    why=(
        "Every other checkout installs the pinned release, and its daemon does not "
        "start on a config with a key it does not know"
    ),
    fix="Take the key out, or upgrade the project's daemon so the pin moves in the same commit",
    verbose=(
        "`daemon.expected_version` in `.claude/hooks-daemon.yaml` is the release every "
        "checkout of the project installs. This gate compares the config the commit "
        "records with what that release accepts, whatever version runs here.\n\n"
        "Two ways on:\n"
        "  - take the named keys out of the commit; or\n"
        "  - upgrade the project's daemon (`/hooks-daemon upgrade`), which moves "
        "`expected_version`, and commit the new pin and the keys together.\n\n"
        "Do not raise `expected_version` by hand to pass: the pin has to name a "
        "release the project was really upgraded to.\n\n"
        "A key the config already had before the commit is mentioned, not refused. A "
        "key or handler the pinned release accepts but does not know is mentioned "
        "too. A project without a pin is not judged."
    ),
)


@dataclass(frozen=True)
class _Recorded:
    """The config a commit records, and the one it replaces."""

    text: str
    before: str | None


class ExpectedVersionCommitGateHandler(PreToolUseHandlerBase):
    """Deny a commit that sets a config key the pinned release refuses."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.EXPECTED_VERSION_COMMIT_GATE,
            priority=Priority.EXPECTED_VERSION_COMMIT_GATE,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.TERMINAL, HandlerTag.GIT],
        )
        #: Injected in tests; production asks the running project.
        self.project_root_reader: Callable[[], Path] = ProjectContext.project_root

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for a git commit; what it records decides the verdict."""
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        return bool(command) and is_git_commit(tokenise_command(command))

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Judge the config the commit records against the pin in that same config."""
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        cwd = hook_input.get(HookInputField.CWD)
        try:
            recorded = self._recorded(command, cwd if isinstance(cwd, str) else None)
        except SimulationIncompleteError as incomplete:
            return _cannot_tell(str(incomplete), INCOMPLETE_SIMULATION_REPHRASE)
        if recorded is None:
            return GatingResult(decision=Decision.ALLOW)
        result = _judge(recorded)
        alternate = alternate_git_location(command)
        if alternate is None:
            return result
        return with_unknown_verdict(
            result,
            HandlerID.EXPECTED_VERSION_COMMIT_GATE.config_key,
            alternate_location_cause(alternate, "checked"),
            ALTERNATE_LOCATION_REPHRASE,
        )

    def _recorded(self, command: str, cwd: str | None) -> _Recorded | None:
        """The config the commit records, or None when it leaves the config as it was."""
        reading = read_commit_form(command)
        checkout = commit_checkout(reading, cwd, self.project_root_reader())
        if checkout is None:
            return None
        with simulated_staging(reading, cwd, checkout, include_tracked_changes=True) as env:
            facts = commit_facts(reading, checkout, cwd, index_env=env)
            if all(change.path != CONFIG_RELATIVE_PATH for change in facts.staged_changes()):
                return None
            text = facts.recorded_text(CONFIG_RELATIVE_PATH)
            if text is None:
                return None
            return _Recorded(text=text, before=facts.head_file_text(CONFIG_RELATIVE_PATH))

    def get_rules(self) -> list[Rule]:
        """The Rule backing this handler's denial."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        """What to look at before a config key is set."""
        return (
            "## expected_version_commit_gate — the config stays within the pinned release\n\n"
            "`daemon.expected_version` in `.claude/hooks-daemon.yaml` is the release every "
            "checkout installs. A commit that brings in a key that release does not start "
            "with is denied, even when the daemon running here knows the key. Before you "
            "commit a new key, run "
            f"`{daemon_cli_command_for_docs('config-pin-check')}`; it names such keys and "
            "changes nothing. Ways on: take the key out, or upgrade the project's daemon and "
            "commit the new pin together with the key. Never raise the pin by hand to pass."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance tests rendered into the release playbook."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="a config key the pinned release refuses",
                command="git commit with a config key newer than daemon.expected_version staged",
                harness_cannot_produce=(
                    "The gate reads the config a commit records, so the precondition is a "
                    "staged file in a repository whose config carries a pin; the harness "
                    "has no `git add`, and staging the daemon's own config in the checkout "
                    "under test would change what the running session uses. Covered against "
                    "real repositories by "
                    "tests/unit/handlers/pre_tool_use/test_expected_version_commit_gate.py."
                ),
                description="The commit is denied, naming the key, the pin and both ways on",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"expected_version", r"upgrade"],
                safety_notes="Nothing is written; what the commit would record is only read",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="a commit that leaves the config alone",
                command="git commit with no config change staged",
                dispatch_as_bash=True,
                description="A commit without a config change is never judged",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Only what the commit would record is read",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]


def _cannot_tell(cause: str, rephrase: str) -> GatingResult:
    return unknown_verdict_allow(HandlerID.EXPECTED_VERSION_COMMIT_GATE.config_key, cause, rephrase)


def _judge(recorded: _Recorded) -> GatingResult:
    report = report_on(recorded.text)
    if report.state is PinState.UNREADABLE:
        return _cannot_tell(
            f"{CONFIG_RELATIVE_PATH} as this commit records it is not a YAML mapping",
            "Correct the file, then commit again.",
        )
    if report.state is PinState.UNJUDGED:
        return _cannot_tell(
            f"the config against `daemon.expected_version: {report.pin}`, because this daemon "
            "does not know what that release accepts",
            "Make sure that release knows every key this commit sets.",
        )
    if not report.findings:
        return GatingResult(decision=Decision.ALLOW)

    before = _known_before(recorded.before)
    refused = _new(report.fatal, before)
    if refused:
        return GatingResult(
            decision=Decision.DENY,
            reason=(
                "CONFIG AHEAD OF THE PINNED RELEASE\n\n"
                f"This commit records `daemon.expected_version: {report.pin}`, and the daemon of "
                f"{report.pin} does not start with:\n\n{listed(refused)}\n\n"
                "Every other checkout installs that release. Either take these keys out, or "
                "upgrade the project's daemon (`/hooks-daemon upgrade`) and commit the new "
                "pin together with them."
            ),
        ).under_rule(_RULE)
    notes = ["\n".join(ahead_lines(report))] if report.fatal else []
    notes += note_lines(report.pin, _new(report.degraded, before), _new(report.ignored, before))
    return GatingResult(decision=Decision.ALLOW, context=notes)


def _known_before(before: str | None) -> frozenset[str]:
    """Paths the replaced config already had ahead of its own pin."""
    findings = () if before is None else report_on(before).findings
    return frozenset(finding.path for finding in findings)


def _new(findings: Sequence[PinFinding], before: frozenset[str]) -> list[PinFinding]:
    return [finding for finding in findings if finding.path not in before]
