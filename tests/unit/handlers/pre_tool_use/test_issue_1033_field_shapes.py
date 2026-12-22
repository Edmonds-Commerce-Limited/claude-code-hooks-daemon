"""The two #1033 commands, rebuilt from the field report with realistic paths (GitHub #1033).

Real directories in a project root: a gate clone in a session scratch directory that is
its own git repository with its own `.claude`, the venv python behind `timeout`, the
`2>&1`, and the `;`-joined grep. The tool's cwd is the project root, as in the field.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_SESSION = "s-20260101T000000Z-00000000"


def _field_tree(root: Path) -> Path:
    """The project as the report had it; returns the session scratch directory."""
    session = root / "untracked" / "scratch" / _SESSION
    clone = session / "gate" / "clone"
    (clone / "scripts" / "qa").mkdir(parents=True)
    (clone / "scripts" / "qa" / "llm_qa.py").write_text("print(1)\n")
    (clone / ".claude").mkdir()
    (clone / ".claude" / "hooks-daemon.yaml").write_text("version: 1\n")
    (clone / "CLAUDE" / "Plan" / "00001-topic").mkdir(parents=True)
    (clone / "CLAUDE" / "Plan" / "00001-topic" / "PLAN.md").write_text("# p\n")
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    venv = root / "untracked" / "venv-x" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    (venv / "python").chmod(0o755)
    (root / ".claude").mkdir(exist_ok=True)
    plan = root / "CLAUDE" / "Plan" / "00002-other"
    plan.mkdir(parents=True)
    (plan / "other-opus-security-DETAIL.md").write_text("raw")
    return session


def _containment_commands(root: Path, session: Path) -> list[str]:
    clone = session / "gate" / "clone"
    python = root / "untracked" / "venv-x" / "bin" / "python"
    return [
        f"cd {clone} && {python} scripts/qa/llm_qa.py --resume changed > ../changed2.txt 2>&1",
        f"cd {clone} && timeout 100 {python} scripts/qa/llm_qa.py --resume changed "
        "> ../changed2.txt 2>&1",
        f"cd {clone} && timeout 100 {python} scripts/qa/llm_qa.py --resume changed "
        '> ../changed2.txt 2>&1; grep -E "passed|failed" ../changed2.txt',
    ]


def _quarantine_commands(root: Path, session: Path) -> list[str]:
    gate = session / "gate"
    python = root / "untracked" / "venv-x" / "bin" / "python"
    return [
        f"G={gate} && cd $G/clone && {python} scripts/qa/llm_qa.py --resume changed "
        '> $G/changed2.txt 2>&1; grep -E "passed|failed" $G/changed2.txt',
        f"G={gate} && cd $G/clone && timeout 100 {python} scripts/qa/llm_qa.py --resume "
        'changed > $G/changed2.txt 2>&1; grep -aE "passed|failed|FAILED" $G/changed2.txt',
    ]


@pytest.mark.parametrize("which", [0, 1, 2])
def test_containment_field_shape(tmp_path: Path, which: int) -> None:
    session = _field_tree(tmp_path)
    command = _containment_commands(tmp_path, session)[which]
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(tmp_path),
    }
    with patch(
        "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root"
    ) as root:
        root.return_value = tmp_path
        guard = ProjectContainmentHandler()
        assert guard.matches(hook_input) is False, guard.handle(hook_input).reason


@pytest.mark.parametrize("which", [0, 1])
def test_quarantine_field_shape(
    tmp_path: Path,
    handler: QuarantineArtefactReadGuardHandler,
    monkeypatch: pytest.MonkeyPatch,
    which: int,
) -> None:
    session = _field_tree(tmp_path)
    _indexed(handler, tmp_path, monkeypatch)
    command = _quarantine_commands(tmp_path, session)[which]
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=tmp_path))
    assert result.decision == Decision.ALLOW, result.reason
