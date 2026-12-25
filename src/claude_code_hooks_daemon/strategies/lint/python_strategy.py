"""Python lint strategy implementation."""

import sys
from typing import Any

from claude_code_hooks_daemon.strategies.lint.common import COMMON_SKIP_PATHS
from claude_code_hooks_daemon.strategies.lint.edit_comparison import json_records
from claude_code_hooks_daemon.strategies.lint.protocol import LintFinding
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

# Language-specific constants
_LANGUAGE_NAME = "Python"
_EXTENSIONS: tuple[str, ...] = (".py",)
# Use the same Python interpreter running the daemon (works in any environment)
_DEFAULT_LINT_COMMAND = f"{sys.executable} -m py_compile {{file}}"
_EXTENDED_LINT_COMMAND = "ruff check {file}"
_RUFF_CHECK = ["ruff", "check"]
_FILE = "{file}"
#: Options that print another format, or change the file.
_OTHER_OUTPUT = ("--output-format", "--fix", "--unsafe-fixes", "--diff", "--stdin-filename")
#: Acceptance-test fixture directory, below the gitignored acceptance root.
_FIXTURE_DIR = "acceptance-test-lint-python"


class PythonLintStrategy:
    """Lint enforcement strategy for Python files.

    Default: python -m py_compile (syntax check)
    Extended: ruff check (style and error detection)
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
        """A ``ruff check`` command as one that lists the findings of a text."""
        parts = command.split()
        if parts[:2] != _RUFF_CHECK or parts[-1] != _FILE:
            return None
        if any(part.startswith(_OTHER_OUTPUT) for part in parts):
            return None
        source = [_FILE] if of_file else ["--stdin-filename", _FILE, "-"]
        return " ".join([*parts[:-1], "--output-format", "json", *source])

    def read_findings(self, output: str) -> list[LintFinding] | None:
        """The findings ``ruff check --output-format json`` printed."""
        findings: list[LintFinding] = []
        records = json_records(output)
        for record in records or []:
            location, message = record.get("location"), record.get("message")
            row = location.get("row") if isinstance(location, dict) else None
            if not isinstance(row, int) or not isinstance(message, str):
                return None
            findings.append(LintFinding(str(record.get("code") or ""), message, row))
        return None if records is None else findings

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Python lint strategy."""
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
                "file_path": acceptance_path(_FIXTURE_DIR, "valid.py"),
                "content": "def hello():\n    print('hello')\n",
            },
        )
        probe_invalid = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "invalid.py"),
                "content": "def hello(\n    print('hello')",
            },
        )

        return [
            AcceptanceTest(
                title="Python lint - valid code passes",
                command=probe_valid.as_instruction(),
                tool_payload=probe_valid,
                description="Valid Python code should pass lint validation",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. Creates temporary Python file."
                ),
                test_type=TestType.ADVISORY,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Python lint - invalid code blocked",
                command=probe_invalid.as_instruction(),
                tool_payload=probe_invalid,
                description="Invalid Python code (missing closing paren) should be blocked",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"Python lint FAILED", r"invalid.py", r"SyntaxError"],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. "
                    "Creates temporary Python file with syntax error."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
