"""An Edit is judged by what the whole script does after it, not by its added text only (GitHub #1205)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_READ = 'cat "$d"/.*tok\n'
_NOTE = f"cat <<'EOF'\n{_READ}EOF\n"
_HEAD = "#!/usr/bin/env bash\n"


def _is_denied(tmp_path: Path, text: str, old: str, new: str) -> bool:
    script = tmp_path / "a.sh"
    script.write_text(text)
    handler = SecretFileGuardHandler()
    handler._workspace_root = tmp_path
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {"file_path": str(script), "old_string": old, "new_string": new},
        "cwd": str(tmp_path),
    }
    return handler.matches(hook_input) and handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize(
    ("text", "old", "new"),
    [
        (_HEAD + _NOTE, "cat <<'EOF'\n", ""),
        (_HEAD + _NOTE, "cat <<'EOF'\n", "echo start\n"),
        (_HEAD + "echo a \\\n" + _READ, "echo a \\\n", ""),
        (_HEAD + "# " + _READ, "# cat", "cat"),
        (_HEAD + _READ + _NOTE, "cat <<'EOF'\n", ""),
    ],
    ids=[
        "opening-line-gone",
        "opening-line-replaced",
        "line-no-longer-goes-on",
        "comment-opened",
        "another-read-was-there",
    ],
)
def test_an_edit_that_turns_text_into_a_read_is_denied(
    tmp_path: Path, text: str, old: str, new: str
) -> None:
    assert _is_denied(tmp_path, text, old, new)


@pytest.mark.parametrize(
    ("text", "old", "new"),
    [
        (_HEAD + _READ + "echo a\n", "echo a\n", "echo b\n"),
        (_HEAD + _READ + "echo a\n", _READ, ""),
        (_HEAD + _NOTE + "echo a\n", "echo a\n", "echo b\n"),
        (_HEAD + _NOTE, _NOTE, ""),
        (_HEAD + "echo a\n", "echo a\n", "echo b\n"),
        (_HEAD + "echo a \\\n  b\n" + _READ, "echo a \\\n", ""),
        (_HEAD + "# a note \\\n" + _READ, "a note", "another note"),
        (_HEAD + _READ + "echo a \\\n  b\n", "  b\n", "    c\n"),
    ],
    ids=[
        "read-was-there",
        "read-goes",
        "note-stays",
        "note-goes",
        "names-nothing",
        "another-line-no-longer-goes-on",
        "comment-with-a-backslash",
        "second-half-of-a-line",
    ],
)
def test_an_edit_that_adds_no_read_is_allowed(
    tmp_path: Path, text: str, old: str, new: str
) -> None:
    assert not _is_denied(tmp_path, text, old, new)
