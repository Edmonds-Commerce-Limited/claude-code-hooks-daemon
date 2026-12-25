"""A play that could not be checked names the missing file, not a warning above it (#1068)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.post_tool_use import lint_on_edit
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
from claude_code_hooks_daemon.handlers.pre_tool_use import staged_lint_gate
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler
from claude_code_hooks_daemon.strategies.lint.ansible_strategy import AnsibleLintStrategy
from claude_code_hooks_daemon.strategies.lint.common import unavailable_reason

_KEY_FILE = "/work/keys/absent"
_CAUSE = f"ERROR! The vault password file {_KEY_FILE} was not found"
_WARNING = "/usr/lib/ssh.py:12: CryptographyDeprecationWarning: DSA is deprecated"
_OUTPUT = f"{_WARNING}\n  from old import DSA\n\x1b[0;31m{_CAUSE}\x1b[0m\n"


def test_the_cause_is_the_error_line_without_its_colour() -> None:
    reason = unavailable_reason(AnsibleLintStrategy(), _OUTPUT)
    assert reason.startswith(_CAUSE)
    assert "no play is checked in this checkout until that file is there" in reason
    assert _WARNING not in reason


def test_a_strategy_that_names_no_cause_keeps_its_first_line() -> None:
    assert unavailable_reason(object(), "\nerror: 'x' is not installed\nmore\n") == (
        "error: 'x' is not installed"
    )
    assert unavailable_reason(object(), " \n") == ""


@pytest.fixture
def play(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A playbook in a repository, and an ``ansible-playbook`` that stops on the key file."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "out.txt").write_text(_OUTPUT)
    tool = tools / "ansible-playbook"
    tool.write_text(f"#!/bin/sh\ncat {tools}/out.txt >&2\nexit 1\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=Timeout.GIT_WORKTREE)
    path = repo / "playbooks" / "site.yml"
    path.parent.mkdir()
    path.write_text("---\n- hosts: all\n  tasks: []\n")
    return path


def test_the_edit_advisory_names_the_missing_file(
    play: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lint_on_edit, "resolve_project_root", lambda *_a, **_k: play.parents[1])
    event = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(play), "content": play.read_text()},
        "cwd": str(play.parents[1]),
    }
    result = LintOnEditHandler().handle(event)
    said = "\n".join(result.context)
    assert result.decision is Decision.ALLOW
    assert _CAUSE in said
    assert _WARNING not in said


def test_the_commit_log_line_names_it_too(play: Path, caplog: pytest.LogCaptureFixture) -> None:
    repo = play.parents[1]
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, timeout=Timeout.GIT_WORKTREE)
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m x"},
        "cwd": str(repo),
    }
    gate = StagedLintGateHandler()
    with (
        patch.object(staged_lint_gate.ProjectContext, "project_root", return_value=repo),
        caplog.at_level(logging.WARNING),
    ):
        assert not gate.matches(event) or gate.handle(event).decision is Decision.ALLOW
    assert any(_CAUSE in record.getMessage() for record in caplog.records)
