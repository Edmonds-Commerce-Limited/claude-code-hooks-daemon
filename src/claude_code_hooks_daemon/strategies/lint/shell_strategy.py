"""Shell/Bash lint strategy implementation."""

import re
from typing import Any, Final

from claude_code_hooks_daemon.strategies.lint.common import COMMON_SKIP_PATHS
from claude_code_hooks_daemon.strategies.lint.edit_comparison import json_records
from claude_code_hooks_daemon.strategies.lint.protocol import LintFinding
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

# Language-specific constants
_LANGUAGE_NAME = "Shell"
_EXTENSIONS: tuple[str, ...] = (".sh", ".bash")
_DEFAULT_LINT_COMMAND = "bash -n {file}"
_EXTENDED_LINT_COMMAND = "shellcheck -x {file}"
_SHELLCHECK = "shellcheck"
_FILE = "{file}"
_FORMAT_OPTIONS = ("-f", "--format")
#: The level shellcheck prints behind the code of each finding.
_LEVEL: Final[re.Pattern[str]] = re.compile(r"\bSC\d+ \((\w+)\):")
_ADVICE_LEVELS: Final[frozenset[str]] = frozenset({"info", "style"})
#: Acceptance-test fixture directory, below the gitignored acceptance root.
_FIXTURE_DIR = "acceptance-test-lint-shell"


class ShellLintStrategy:
    """Lint enforcement strategy for Shell/Bash scripts.

    Default: bash -n (syntax check)
    Extended: shellcheck (style and error detection)
    """

    @property
    def language_name(self) -> str:
        return _LANGUAGE_NAME

    @property
    def extensions(self) -> tuple[str, ...]:
        return _EXTENSIONS

    @property
    def default_lint_command(self) -> str:
        return _DEFAULT_LINT_COMMAND

    @property
    def extended_lint_command(self) -> str | None:
        return _EXTENDED_LINT_COMMAND

    @property
    def skip_paths(self) -> tuple[str, ...]:
        return COMMON_SKIP_PATHS

    def text_lint_command(self, command: str, *, of_file: bool = False) -> str | None:
        """A ``shellcheck`` command as one that lists the findings of a text."""
        parts = command.split()
        if parts[:1] != [_SHELLCHECK] or parts[-1] != _FILE:
            return None
        if any(part.startswith(_FORMAT_OPTIONS) for part in parts):
            return None
        return " ".join([*parts[:-1], "-f", "json", _FILE if of_file else "-"])

    def is_advice_only(self, output: str) -> bool:
        """Whether every finding ``shellcheck`` printed is a note or a remark on style."""
        levels = set(_LEVEL.findall(output))
        return bool(levels) and levels <= _ADVICE_LEVELS

    def read_findings(self, output: str) -> list[LintFinding] | None:
        """The findings ``shellcheck -f json`` printed."""
        findings: list[LintFinding] = []
        records = json_records(output)
        for record in records or []:
            line, code, message = record.get("line"), record.get("code"), record.get("message")
            if not isinstance(line, int) or code is None or not isinstance(message, str):
                return None
            is_advice = record.get("level") in _ADVICE_LEVELS
            findings.append(LintFinding(f"SC{code}", message, line, is_advice))
        return None if records is None else findings

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Shell lint strategy."""
        from claude_code_hooks_daemon.constants import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        fixture_root = acceptance_path(_FIXTURE_DIR)
        probe_valid = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "valid.sh"),
                "content": "#!/bin/bash\necho hello",
            },
        )
        probe_invalid = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "invalid.sh"),
                "content": "#!/bin/bash\nif [ -f file ]; then\necho missing fi",
            },
        )

        return [
            AcceptanceTest(
                title="Shell lint - valid code passes",
                command=probe_valid.as_instruction(),
                tool_payload=probe_valid,
                description="Valid Shell script should pass lint validation",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. "
                    "Creates temporary shell script."
                ),
                test_type=TestType.ADVISORY,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Shell lint - invalid code blocked",
                command=probe_invalid.as_instruction(),
                tool_payload=probe_invalid,
                description="Invalid Shell script (missing fi) should be blocked",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"Shell lint FAILED", r"invalid.sh", r"syntax error"],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. "
                    "Creates temporary shell script with syntax error."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
