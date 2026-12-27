"""An apostrophe spliced into a quoted text does not make its words file names (GitHub #1216).

``'It'\\''s done'`` is one word for bash, the text ``It's done``. A name in the part behind the
apostrophe is read as in the same text without one: a word of a text that is only printed,
unless the file is there or the command may open it. Synthetic names only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_NAME = "zztok_rows.go"

PRINTED = {
    "printed-into-a-new-file": "printf '%s\\n' 'It'\\''s done: NAME is read.' > note.txt",
    "appended": "printf '%s\\n' 'It'\\''s done: NAME is read.' >> note.txt",
    "only-printed": "printf '%s\\n' 'It'\\''s done: NAME is read.'",
    "echoed": "echo 'It'\\''s done: NAME is read.' > note.txt",
    "two-apostrophes": "echo 'It'\\''s what the row'\\''s NAME is for' > note.txt",
    "two-side-by-side": "echo 'the rows'\\'''\\'' NAME is read' > note.txt",
    "in-front-of-the-apostrophe": "echo 'NAME isn'\\''t read' > note.txt",
}
OPENED = {
    "read-by-cat": "cat 'It'\\''s NAME here'",
    "run-by-a-shell": "bash -c 'echo '\\''a'\\''; cat NAME x'",
    "run-by-eval": "eval 'echo '\\''a'\\''; cat NAME x'",
    "read-by-a-word-of-its-own": "echo 'It'\\''s done' > note.txt; cat NAME",
    "a-redirection-behind-the-text": "echo 'It'\\''s done' < NAME",
    # The quote opens again in the middle of a word: bash hands on `It'NAME`, one name.
    "glued-to-the-apostrophe": "cat 'It'\\''NAME x'",
    "in-double-quotes-that-run-it": "echo 'It'\\''s'\"$(cat a NAME b)\"",
}


def _decide(folder: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> Decision:
    monkeypatch.chdir(folder)
    handler = SecretFileGuardHandler()
    monkeypatch.setattr(handler, "_protected_paths", ["*zztok*"])
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": command.replace("NAME", _NAME)},
        "cwd": str(folder),
    }
    return handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW


@pytest.mark.parametrize("command", PRINTED.values(), ids=PRINTED)
def test_a_name_in_a_printed_text_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.ALLOW


@pytest.mark.parametrize("command", PRINTED.values(), ids=PRINTED)
def test_with_and_without_the_apostrophe_the_verdict_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    plain = command.replace("'\\''", "")
    (tmp_path / _NAME).write_text("DUMMY\n")

    assert _decide(tmp_path, monkeypatch, command) == _decide(tmp_path, monkeypatch, plain)


@pytest.mark.parametrize("command", OPENED.values(), ids=OPENED)
def test_a_name_a_command_may_open_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY


def test_a_file_that_is_there_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / _NAME).write_text("DUMMY\n")

    command = PRINTED["printed-into-a-new-file"]

    assert _decide(tmp_path, monkeypatch, command) == Decision.DENY
