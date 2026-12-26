"""Every commit gate sees a commit whose command line is a string another shell runs.

``bash -c 'git commit -am x'`` records what ``git commit -am x`` records, so a gate
that judges the second judges the first (ledger 00474 N999). So does the text a shell
reads as its input (``bash <<'EOF'``).
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.handlers.pre_tool_use import sensitive_content
from claude_code_hooks_daemon.handlers.pre_tool_use.conflict_marker_commit_gate import (
    ConflictMarkerCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.docs_qa_commit_gate import (
    DocsQaCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.expected_version_commit_gate import (
    ExpectedVersionCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_qa_commit_gate import (
    PlanQaCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.remote_docs_commit_gate import (
    RemoteDocsCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler

_COMMITS = [
    "bash -c 'git commit -am x'",
    'sh -c "cd sub && git commit -a -m x"',
    "bash -lc 'git add a.txt && git commit -a -m x'",
    "eval 'git commit -am x'",
    "bash <<'EOF'\ngit add a.txt\ngit commit -am x\nEOF",
    "bash -euo pipefail <<-EOF\n\tgit commit -am x\n\tEOF",
    "timeout 60 bash -s -- one <<'EOF' && echo done\ngit commit -am x\nEOF",
    "bash <<< 'git commit -am x'",
]
_NO_COMMITS = [
    "echo 'git commit -am x'",
    "bash s.sh 'git commit -am x'",
    "bash -c 'git status'",
    "bash <<'EOF'\ngit status\nEOF",
]


def _docs_gate() -> DocsQaCommitGateHandler:
    handler = DocsQaCommitGateHandler()
    handler._documentation = DocumentationPolicy(enabled=True)
    return handler


def _plan_gate() -> PlanQaCommitGateHandler:
    handler = PlanQaCommitGateHandler()
    handler._track_plans_in_project = "CLAUDE/Plan"
    handler._plan_qa = PlanWorkflowQaConfig(commit_gate_mode="block")
    return handler


_GATES: list[Any] = [
    ConflictMarkerCommitGateHandler,
    ExpectedVersionCommitGateHandler,
    RemoteDocsCommitGateHandler,
    StagedLintGateHandler,
    _docs_gate,
    _plan_gate,
]


def _bash(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize("gate", _GATES)
class TestEachGate:
    @pytest.mark.parametrize("command", _COMMITS)
    def test_it_judges_the_commit(self, gate: Any, command: str) -> None:
        assert gate().matches(_bash(command)) is True

    @pytest.mark.parametrize("command", _NO_COMMITS)
    def test_it_leaves_a_mention_alone(self, gate: Any, command: str) -> None:
        assert gate().matches(_bash(command)) is False


class TestSensitiveContent:
    @pytest.mark.parametrize("command", _COMMITS)
    def test_the_staged_files_are_read(self, command: str) -> None:
        assert sensitive_content._is_git_commit(command) == (True, True)

    @pytest.mark.parametrize("command", _NO_COMMITS)
    def test_a_mention_is_no_commit(self, command: str) -> None:
        assert sensitive_content._is_git_commit(command) == (False, False)

    @pytest.mark.parametrize("command", [*_COMMITS, "bash -c 'git tag -a v1 -m x'"])
    def test_the_message_is_read(self, command: str) -> None:
        assert sensitive_content.SensitiveContentHandler._writes_git_metadata(command) is True

    @pytest.mark.parametrize("command", [*_NO_COMMITS, "bash -c 'git tag -l x'"])
    def test_a_reader_records_nothing(self, command: str) -> None:
        assert sensitive_content.SensitiveContentHandler._writes_git_metadata(command) is False
