"""A ``.*`` glued behind a quoted text that begins the name reaches no hidden file (#1203)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)


def _is_denied(tmp_path: Path, tool: str, tool_input: dict[str, str]) -> bool:
    handler = SecretFileGuardHandler()
    handler._workspace_root = tmp_path
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


def _is_denied_in_both(tmp_path: Path, line: str) -> set[bool]:
    script = {"file_path": str(tmp_path / "a.sh"), "content": f"#!/usr/bin/env bash\n{line}\n"}
    return {_is_denied(tmp_path, "Bash", {"command": line}), _is_denied(tmp_path, "Write", script)}


@pytest.mark.parametrize(
    "word",
    [
        '"$d/a$n".*.tok',
        '"$d/a${n}".*.tok',
        '"$d/${n}b".*.tok',
        '"a$n".*.tok',
        '"$d/a".*.tok',
    ],
)
def test_a_name_that_begins_in_the_quotes_is_allowed(tmp_path: Path, word: str) -> None:
    line = f'for f in {word}; do cat "$f"; done'
    assert _is_denied_in_both(tmp_path, line) == {False}


@pytest.mark.parametrize(
    "words",
    [
        '"$d"/.*.tok',
        '"a$n"/.*.tok',
        '"$d/a/".*.tok',
        '"$d/$n".*.tok',
        '"$n".*.tok',
        '"".*.tok',
        '"$d/a$n" .*.tok',
        '"$d/a$n".*.tok .*.tok',
        '"$d/a$n"/../.*.tok',
        '"$d/.$n".*.tok',
        '"$d/a$(echo x/)".*.tok',
        '"$d/a${n%/*}".*.tok',
    ],
)
def test_a_name_that_may_be_hidden_is_refused(tmp_path: Path, words: str) -> None:
    line = f'for f in {words}; do cat "$f"; done'
    assert _is_denied_in_both(tmp_path, line) == {True}
