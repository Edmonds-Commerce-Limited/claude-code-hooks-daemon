"""A quote in a shell comment opens no string, so it changes nothing after it (GitHub #842)."""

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
_SHEBANG = "#!/usr/bin/env bash\n"
_OLD = "# first\n"

_COMMENTS = {
    "an apostrophe": "# the case's own stage\n",
    "an apostrophe after a command": "true  # it isn't used\n",
    "a double quote": '# 5" wide\n',
    "a backtick": "# the ` sign\n",
    "two comments with one each": "# the case's stage\n# a user's own\n",
}
_HARMLESS = {
    "a class in a string with escapes": "x=$'a \\'[a-z]* b\\''\necho \"$x\"\n",
    "a class in a plain string": "x='a [^,]* b'\n",
    "a class in double quotes": 'x="a [^,]* b"\n',
}
_READS = {
    "a class": "cat [^,]*\n",
    "a star": "cat *\n",
    "the name": f"cat {_NAME}\n",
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


def _write(project: Path, text: str) -> bool:
    return _is_denied(
        project, "Write", {"file_path": str(project / "run.sh"), "content": _SHEBANG + text}
    )


def _edit(project: Path, text: str, before: str = "") -> bool:
    """Whether an Edit is refused that puts ``text`` below ``before`` in a file."""
    script = project / "run.sh"
    script.write_text(_SHEBANG + before + _OLD)
    return _is_denied(
        project,
        "Edit",
        {"file_path": str(script), "old_string": _OLD, "new_string": text},
    )


@pytest.mark.parametrize("comment", _COMMENTS.values(), ids=_COMMENTS.keys())
@pytest.mark.parametrize("text", _HARMLESS.values(), ids=_HARMLESS.keys())
def test_a_string_after_the_comment_stays_a_string(project: Path, comment: str, text: str) -> None:
    assert not _write(project, comment + text)
    assert not _edit(project, comment + text)
    assert not _edit(project, text, before=comment)
    assert not _is_denied(project, "Bash", {"command": comment + text})


@pytest.mark.parametrize("comment", _COMMENTS.values(), ids=_COMMENTS.keys())
@pytest.mark.parametrize("text", _READS.values(), ids=_READS.keys())
def test_a_read_after_the_comment_is_refused(project: Path, comment: str, text: str) -> None:
    assert _write(project, comment + text)
    assert _edit(project, comment + text)
    assert _edit(project, text, before=comment)
    assert _is_denied(project, "Bash", {"command": comment + text})


@pytest.mark.parametrize("quote", ["'", '"'])
def test_a_name_in_quotes_in_a_comment_is_refused_as_before(project: Path, quote: str) -> None:
    text = f"# reads {quote}{_NAME}{quote}\n"
    assert _write(project, text)
    assert _edit(project, text)
    assert _is_denied(project, "Bash", {"command": text})


def test_a_hash_that_is_no_comment_keeps_its_quotes(project: Path) -> None:
    """The quote closes the string that holds the hash, so the pattern after it is read."""
    assert _write(project, "x='a # b'; cat [^,]*\n")
    assert not _write(project, "x='a # b'; y='[^,]*'\n")


def test_an_edit_inside_a_string_that_is_run_is_refused(project: Path) -> None:
    """The fragment looks like a comment and a read; the file runs it as one string."""
    script = project / "run.sh"
    script.write_text(f'{_SHEBANG}bash -c "true\n{_OLD}"\n')
    new = "# it's\ncat *\n"
    assert _is_denied(
        project, "Edit", {"file_path": str(script), "old_string": _OLD, "new_string": new}
    )
