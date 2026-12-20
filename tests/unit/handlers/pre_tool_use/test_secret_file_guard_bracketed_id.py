"""A dotted id wrapped in square brackets in source is an identifier, not a path (GitHub #969).

The third content shape from the reporting seat: a compiler-style diagnostic string
``error[<tool>.<word>.found]`` in a Go file. The brackets sent the token down the glob
route, which read the whole bracketed token as a path pattern. The unbracketed id was
already allowed; a real protected path in the content still denies.
"""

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
_WORD = f"{_SUFFIX}s"
_ID = f"gqaci.{_WORD}.found"
_REAL = f"app.{_SUFFIX}"


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project root holding one real protected file at its top level."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _REAL).write_bytes(b"not-a-real-value\n")
    protected_file_index.reset_index_cache()
    with patch.object(guard_module, "resolve_project_root", return_value=str(root)):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _write_go(root: Path, line: str) -> Decision:
    content = f"package lint\n\nconst want = {line}\n"
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(root / "rules_test.go"), "content": content},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestABracketedDottedIdIsAnIdentifier:
    @pytest.mark.parametrize(
        "line",
        [
            f'"error[{_ID}]"',
            f'"warning[{_ID}]: found one"',
            f'"[{_ID}]"',
            f'"error[{_ID}.]"',
            f'"{_ID}"',
            f'"error {_ID}"',
        ],
    )
    def test_the_diagnostic_string_is_allowed(self, project: Path, line: str) -> None:
        assert _write_go(project, line) == Decision.ALLOW


class TestARealProtectedPathStillDenies:
    @pytest.mark.parametrize(
        "line",
        [
            f'"error[{_REAL}]"',
            f'"error[conf/{_REAL}]"',
            f'os.ReadFile("{_REAL}")',
            f'"[{_REAL}]"',
        ],
    )
    def test_a_bracketed_real_file_name_denies(self, project: Path, line: str) -> None:
        assert _write_go(project, line) == Decision.DENY


class TestTheLabelNeverChangesTheVerdict:
    """Wrapping a token in a diagnostic label judges it exactly as the bare token."""

    @pytest.mark.parametrize(
        "token",
        [
            _ID,
            _REAL,
            f"gone.{_SUFFIX}",
            f".{_SUFFIX}",
            f"{_SUFFIX}.json",
            f"conf.{_SUFFIX}s.yaml",
            f"gqaci.{_WORD}.",
        ],
    )
    def test_labelled_and_bare_agree(self, project: Path, token: str) -> None:
        assert _write_go(project, f'"error[{token}]"') == _write_go(project, f'"{token}"')
