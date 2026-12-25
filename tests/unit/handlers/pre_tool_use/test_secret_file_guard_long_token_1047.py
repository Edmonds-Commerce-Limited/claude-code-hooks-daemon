"""A refusal shows the end of a long matched word, where the match is (GitHub #1047).

The word was cut after its first 80 characters, so a reader could not see what in it had
matched. Both ends are shown now, and a term of the secret word list in neither.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import secret_redaction as sr

_TERM = "quokka-" + "fixture-term"
_FOLDERS = "start/" + "folder/" * 20


def _reason(root: Path, command: str) -> str:
    handler = SecretFileGuardHandler()
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    assert handler.matches(hook_input)
    reason = handler.handle(hook_input).reason
    assert reason is not None
    return reason


def test_the_refusal_shows_both_ends_of_a_long_word(project: Path) -> None:
    reason = _reason(project, f"cat {_FOLDERS}matched-here{_SUFFIX}")
    assert "`start/folder/" in reason
    assert f"matched-here{_SUFFIX}`" in reason
    assert _FOLDERS not in reason


def test_a_short_word_is_shown_whole(project: Path) -> None:
    assert f"`sub/short{_SUFFIX}`" in _reason(project, f"cat sub/short{_SUFFIX}")


@pytest.mark.parametrize("cut", range(30, 50))
def test_no_part_of_a_secret_term_is_left_at_a_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: int
) -> None:
    words = tmp_path / ("block-words." + "secret")
    words.write_text(f"{_TERM}\n")
    monkeypatch.setattr(sr, "_resolve_active_path", lambda: words)
    sr.reset_terms_cache()
    shown = guard_module._quoted_token("a" * cut + _TERM + "b" * 60 + _TERM + "c" * cut)
    assert "quokka" not in shown
    assert "term" not in shown
