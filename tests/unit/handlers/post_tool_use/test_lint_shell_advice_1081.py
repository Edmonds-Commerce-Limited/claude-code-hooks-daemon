"""A shell script with nothing but notes and style remarks is not refused (GitHub #1081)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.handlers.post_tool_use import lint_on_edit
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
from claude_code_hooks_daemon.strategies.lint.shell_strategy import ShellLintStrategy

_NOTE = "printf '%s\\n' 'Usage: set $PRICE before running'\n"
_WARNING = "for f in $(ls *.txt); do unused=1; done\ncd /nowhere\n"

needs_shellcheck = pytest.mark.skipif(
    shutil.which("shellcheck") is None, reason="shellcheck is not installed"
)


def _written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: str,
    command: str | None = None,
) -> BlockingResult:
    monkeypatch.setattr(lint_on_edit, "resolve_project_root", lambda *_a, **_k: tmp_path)
    script = tmp_path / "job.sh"
    script.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}")
    handler = LintOnEditHandler()
    if command is not None:
        handler._command_overrides = {"Shell": {"extended": command}}
    event = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(script), "content": script.read_text()},
        "cwd": str(tmp_path),
    }
    return handler.handle(event)


@needs_shellcheck
def test_a_note_alone_is_shown_and_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _written(tmp_path, monkeypatch, _NOTE)
    said = "\n".join(result.context)
    assert result.decision is Decision.ALLOW
    assert "SC2016" in said
    assert "NOT denied" in said


@needs_shellcheck
def test_a_warning_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _written(tmp_path, monkeypatch, _WARNING).decision is Decision.DENY


@needs_shellcheck
def test_a_note_beside_a_warning_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _written(tmp_path, monkeypatch, _NOTE + _WARNING).decision is Decision.DENY


def test_a_syntax_error_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _written(tmp_path, monkeypatch, "if true; then\n").decision is Decision.DENY


def _edited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new: str, command: str | None = None
) -> BlockingResult:
    """The answer to an edit in a script that already holds a warning."""
    monkeypatch.setattr(lint_on_edit, "resolve_project_root", lambda *_a, **_k: tmp_path)
    script = tmp_path / "job.sh"
    script.write_text(f"#!/usr/bin/env bash\n{new}cd /nowhere\n")
    handler = LintOnEditHandler()
    if command is not None:
        handler._command_overrides = {"Shell": {"extended": command}}
    return handler.handle(
        {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(script),
                "old_string": "echo a\n",
                "new_string": new,
            },
            "cwd": str(tmp_path),
        }
    )


@needs_shellcheck
def test_a_note_an_edit_adds_beside_an_old_warning_is_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _edited(tmp_path, monkeypatch, _NOTE)
    assert result.decision is Decision.ALLOW
    assert "SC2016" in "\n".join(result.context)


@needs_shellcheck
def test_a_warning_an_edit_adds_beside_an_old_one_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _edited(tmp_path, monkeypatch, _NOTE + _WARNING).decision is Decision.DENY


@needs_shellcheck
def test_a_note_an_edit_adds_counts_with_a_command_of_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _edited(tmp_path, monkeypatch, _NOTE, "shellcheck -x -S info {file}")
    assert result.decision is Decision.DENY


@needs_shellcheck
def test_a_command_the_project_chose_keeps_its_own_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _written(tmp_path, monkeypatch, _NOTE, "shellcheck -x -S info {file}")
    assert result.decision is Decision.DENY


@pytest.mark.parametrize(
    ("output", "advice"),
    [
        ("In a.sh line 3:\necho 'x'\n     ^-- SC2016 (info): text\n", True),
        ("     ^-- SC2006 (style): text\n     ^-- SC2016 (info): text\n", True),
        ("\x1b[32m     ^-- SC2016 (info): text\x1b[0m\n", True),
        ("     ^-- SC2016 (info): text\n     ^-- SC2164 (warning): text\n", False),
        ("     ^-- SC1009 (error): text\n", False),
        ("a.sh: line 3: syntax error near unexpected token\n", False),
        ("", False),
    ],
)
def test_the_levels_are_read_from_the_output(output: str, advice: bool) -> None:
    assert ShellLintStrategy().is_advice_only(output) is advice
