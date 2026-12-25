"""A search that names a protected file only to leave it out is not a mention (GitHub #842)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_PATTERN = f"*.{_SUFFIX}"
_NAME = f"demo.{_SUFFIX}"

_LEAVES_IT_OUT = [
    f"grep -rn foo sub --exclude='{_PATTERN}'",
    f"grep -rn foo sub --exclude={_NAME}",
    f"grep -rn foo sub --exclude '{_PATTERN}'",
    f"rg foo sub --glob='!{_PATTERN}'",
    f"rg foo sub -g '!{_PATTERN}'",
    f"git grep foo -- sub ':!{_PATTERN}'",
    f"find sub -type f -not -name '{_PATTERN}' -print",
    f"find sub -name '{_PATTERN}' -prune -o -type f -print",
    # The folder holds protected files, and the exclusion leaves out every one.
    f"grep -rn foo . --exclude='{_PATTERN}'",
    f"rg foo -g '!{_PATTERN}'",
]

_STILL_READS_IT = [
    f"grep -rn foo . --include='{_PATTERN}'",
    f"rg foo -g '{_PATTERN}'",
    f"find . -name '{_PATTERN}' -exec cat {{}} +",
    f"find . -not -not -name '{_PATTERN}' -exec cat {{}} +",
    f"grep -n foo {_NAME} --exclude='{_PATTERN}'",
    f"grep -rn foo sub --exclude='{_PATTERN}'; cat {_NAME}",
    f"cat --exclude={_NAME}",
    # The search still reaches a protected file that the exclusion does not leave out.
    "grep -rn foo . --exclude='*.md'",
    "rg foo -g '!*.md'",
    "grep -rn foo . --exclude='demo.*'",
    "rg foo -g '!demo.*'",
    f"rg foo -g '!{_PATTERN}' -g '{_PATTERN}'",
    f"rg foo -g '!{_PATTERN}' -g 'demo.*'",
    f"grep -rn foo . --exclude='{_PATTERN}' --include='{_PATTERN}'",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with protected files at its root and in ``deep``, and none in ``sub``."""
    root = tmp_path / "project"
    for name in (_NAME, f"deep/key.{_SUFFIX}", "sub/plain.txt"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"not-a-real-secret\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


@pytest.mark.parametrize("command", _LEAVES_IT_OUT)
def test_what_a_search_leaves_out_is_no_mention(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.ALLOW


@pytest.mark.parametrize("command", _STILL_READS_IT)
def test_what_reaches_the_file_is_still_denied(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.DENY
