"""A bracket stands for one character, also with a reversed range or a named class (GitHub #1192)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_REAL = f"app.{_SUFFIX}"


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project root holding one real protected file at its top level."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _REAL).write_bytes(b"not-a-real-value\n")
    (root / "suite.sh").write_text("#!/bin/bash\necho a\n")
    protected_file_index.reset_index_cache()
    with patch.object(guard_module, "resolve_project_root", return_value=str(root)):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, tool: str, tool_input: dict[str, str]) -> Decision:
    hook_input: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input, "cwd": str(root)}
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


@pytest.mark.parametrize("heading", ["[must-PASS] a", "[z-a] a", "[[:alpha:]] a", "[a-Z] a"])
def test_a_heading_in_a_script_is_allowed(project: Path, heading: str) -> None:
    line = f'run_case "{heading}"'
    edit = {"file_path": str(project / "suite.sh"), "old_string": "echo a", "new_string": line}
    assert _verdict(project, "Edit", edit) is Decision.ALLOW
    assert _verdict(project, "Bash", {"command": line}) is Decision.ALLOW


@pytest.mark.parametrize("word", ["[must-PASS]", "[[:alpha:]]", "[![:digit:]]", "[[=a=]]"])
def test_a_word_of_one_character_names_no_longer_file(project: Path, word: str) -> None:
    assert _verdict(project, "Bash", {"command": f"cat {word}"}) is Decision.ALLOW


@pytest.mark.parametrize(
    "word",
    [
        "*",
        f"[z-a]pp.{_SUFFIX}",
        f"[!z-a]pp.{_SUFFIX}",
        f"[t-P]pp.{_SUFFIX}",
        f"[!b]pp.{_SUFFIX}",
        f"[[:alpha:]]pp.{_SUFFIX}",
        f"[[:alpha:]_]pp.{_SUFFIX}",
        f"[[=a=]]pp.{_SUFFIX}",
        "[z-a]*",
        "[[:lower:]]*",
        "a[[:lower:]]*",
    ],
)
def test_a_pattern_the_protected_name_fits_is_refused(project: Path, word: str) -> None:
    assert _verdict(project, "Bash", {"command": f"cat {word}"}) is Decision.DENY
