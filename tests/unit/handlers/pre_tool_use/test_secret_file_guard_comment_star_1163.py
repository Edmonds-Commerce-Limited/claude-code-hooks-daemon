"""A star in a shell comment opens no file, so the guard does not refuse it (GitHub #1163)."""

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
_ENDING = ".sec" + "ret"
_NAME = f"demo{_ENDING}"
_SHEBANG = "#!/usr/bin/env bash\n"

_COMMENTS = {
    "a bullet": "#   * second case\n",
    "a product": "# a 2 * 3 b\n",
    "after a command": "echo a # * b\n",
    "a pattern that fits the file": f"# never reads *{_ENDING}\n",
}
_READS = {
    "a star that is read": "cat *\n",
    "a read after a comment": "# all of them\ncat *\n",
    "a read before a comment": "cat * # * all\n",
    "a trimmed variable before it": "cat ${x#y} *\n",
    "a hash in quotes before it": "cat '#' *\n",
    "the name written out in a comment": f"# reads {_NAME}\n",
}


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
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


def _is_denied(project: Path, tool: str, tool_input: dict[str, str]) -> bool:
    handler = SecretFileGuardHandler()
    event = {"tool_name": tool, "tool_input": tool_input, "cwd": str(project)}
    return bool(handler.matches(event)) and handler.handle(event).decision == Decision.DENY


def _write(project: Path, text: str, name: str = "run.sh") -> bool:
    return _is_denied(
        project, "Write", {"file_path": str(project / name), "content": _SHEBANG + text}
    )


def _edit(project: Path, text: str, around: str = "{}") -> bool:
    script = project / "run.sh"
    script.write_text(_SHEBANG + around.format("# first case\n"))
    return _is_denied(
        project,
        "Edit",
        {
            "file_path": str(script),
            "old_string": "# first case\n",
            "new_string": f"# first case\n{text}",
        },
    )


@pytest.mark.parametrize("text", _COMMENTS.values(), ids=_COMMENTS.keys())
def test_a_star_in_a_comment_is_allowed(project: Path, text: str) -> None:
    assert not _write(project, text)
    assert not _write(project, text, name="run")
    assert not _edit(project, text)
    assert not _is_denied(project, "Bash", {"command": text})


@pytest.mark.parametrize("text", _READS.values(), ids=_READS.keys())
def test_a_read_and_a_name_are_refused_as_before(project: Path, text: str) -> None:
    assert _write(project, text)
    assert _edit(project, text)
    assert _is_denied(project, "Bash", {"command": text})


def test_an_edit_inside_a_text_that_is_run_is_refused(project: Path) -> None:
    """The fragment looks like a comment line; in the file it stands in a string bash runs."""
    assert _edit(project, "# $(cat *)\n", around='bash -c "{}"\n')
