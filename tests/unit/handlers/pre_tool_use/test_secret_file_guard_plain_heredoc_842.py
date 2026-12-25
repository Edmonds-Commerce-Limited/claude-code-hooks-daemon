"""A heredoc that expands nothing is judged as its quoted form is (GitHub #842)."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_NAME = "demo.sec" + "ret"

_TEXT = [
    'cat > b <<EOF\ncase "\\$1" in --o=*) x=1 ;; esac\nEOF',
    'cat > b <<EOF\ncase "\\$1" in *.md) x=1 ;; dem*) y=1 ;; esac\nEOF',
    "cat <<EOF\nuse dem* here\nEOF",
    "git commit -F - <<EOF\nuse dem* here\nEOF",
]

_STILL_JUDGED = [
    "cat <<EOF\n$(cat dem*)\nEOF",
    "cat <<EOF\n`cat dem*`\nEOF",
    "cat <<EOF | bash\ncat dem*\nEOF",
    "bash <<EOF\ncat dem*\nEOF",
    "cat <<EOF\nuse this\nEOF\ncat dem*",
    f"bash <<EOF\ncat {_NAME}\nEOF",
    f"cat <<EOF\nuse this\nEOF\ncat {_NAME}",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with one protected file at its root."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _NAME).write_bytes(b"not-a-real-value\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _refused(project: Path, command: str) -> bool:
    handler = SecretFileGuardHandler()
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    return handler.matches(event) and handler.handle(event).decision is Decision.DENY


@pytest.mark.parametrize("command", _TEXT)
def test_a_pattern_in_text_no_shell_expands_is_no_mention(project: Path, command: str) -> None:
    assert not _refused(project, command)


@pytest.mark.parametrize("command", _STILL_JUDGED)
def test_what_a_shell_expands_or_runs_is_judged(project: Path, command: str) -> None:
    assert _refused(project, command)
