"""A search whose root only the running shell can place is a doubt, not a reach (GitHub #989)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _host_independent_deadlines,
)

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index

_ = _host_independent_deadlines


@pytest.fixture
def judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[str], GatingResult]]:
    for folder in ("reports", "src"):
        (tmp_path / folder).mkdir()
    (tmp_path / "src" / "a.py").write_text("word\n", encoding="utf-8")
    (tmp_path / "reports" / "x-opus-security-DETAIL.md").write_text("word\n", encoding="utf-8")
    protected_file_index.reset_index_cache()
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(guard, "resolve_project_root", lambda: tmp_path)
    index_project(tmp_path, handler._effective_globs())
    yield lambda command: handler.handle(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    )
    protected_file_index.reset_index_cache()


@pytest.mark.parametrize(
    "command",
    [
        'grep -r word "$D"',
        "rg word $D",
        "find $D -name x -exec cat {} +",
        "grep -r word $(cat where)",
        'cd "$D" && grep -r word .',
    ],
)
def test_an_unknown_root_is_allowed_with_a_warning(
    judge: Callable[[str], GatingResult], command: str
) -> None:
    result = judge(command)
    assert result.decision == Decision.ALLOW
    assert "could NOT fully judge" in "\n".join(result.context)


@pytest.mark.parametrize(
    "command", ["grep -r word $D .", 'grep -r word "$D" reports', "D=reports; grep -r word $D"]
)
def test_a_root_that_can_be_placed_and_reaches_one_is_refused(
    judge: Callable[[str], GatingResult], command: str
) -> None:
    assert judge(command).decision == Decision.DENY


@pytest.mark.parametrize("command", ["grep -r word src", "D=src; grep -r word $D"])
def test_a_root_that_can_be_placed_and_reaches_none_is_silent(
    judge: Callable[[str], GatingResult], command: str
) -> None:
    result = judge(command)
    assert result.decision == Decision.ALLOW
    assert not result.context
