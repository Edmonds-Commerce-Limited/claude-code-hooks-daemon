"""Text that restores the committed lines is not new error hiding (GitHub #1076).

``git restore`` and ``git checkout -- <file>`` are refused by their own guards, so an edit that
puts a line back is an agent's one way to undo its change to a tracked file.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.error_hiding_blocker import (
    ErrorHidingBlockerHandler,
)

_HIDING = "rm -f lock || true"
_COMMITTED = f"#!/bin/bash\nfirst\n{_HIDING}\nlast\n"
_PYTHON = "try:\n    first()\nexcept Exception:\n    pass\nlast()\n"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def script(tmp_path: Path) -> Path:
    """A tracked script whose committed version hides an error; the file on disk has it changed."""
    _git(tmp_path, "init", "-q")
    file = tmp_path / "tool.sh"
    file.write_text(_COMMITTED)
    (tmp_path / "mod.py").write_text(_PYTHON)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "x")
    file.write_text(_COMMITTED.replace(_HIDING, "rm lock"))
    return file


def _edit(file: Path, old: str, new: str, replace_all: bool = False) -> dict[str, Any]:
    tool_input = {"file_path": str(file), "old_string": old, "new_string": new}
    return {"tool_name": "Edit", "tool_input": {**tool_input, "replace_all": replace_all}}


def _write(file: Path, content: str) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": str(file), "content": content}}


def _is_refused(event: dict[str, Any]) -> bool:
    handler = ErrorHidingBlockerHandler()
    refused = handler.matches(event)
    assert (handler.handle(event).decision.value == "deny") is refused
    return refused


def test_an_edit_that_restores_the_line_is_allowed(script: Path) -> None:
    assert not _is_refused(_edit(script, "rm lock", _HIDING))


def test_a_write_of_the_committed_text_is_allowed(script: Path) -> None:
    assert not _is_refused(_write(script, _COMMITTED))
    assert not _is_refused(_write(script, _COMMITTED.replace("last", "other")))


def test_a_construct_over_two_lines_is_restored(script: Path) -> None:
    module = script.with_name("mod.py")
    module.write_text(_PYTHON.replace("    pass", "    raise"))
    assert not _is_refused(_edit(module, "    raise", "    pass"))
    assert not _is_refused(
        _edit(module, "except Exception:\n    raise", "except Exception:\n    pass")
    )


def test_a_second_copy_of_the_line_is_refused(script: Path) -> None:
    script.write_text(_COMMITTED)
    assert _is_refused(_edit(script, "last", f"last\n{_HIDING}"))
    assert _is_refused(_write(script, f"{_COMMITTED}{_HIDING}\n"))


def test_new_hiding_beside_the_restored_line_is_refused(script: Path) -> None:
    assert _is_refused(_edit(script, "rm lock", f"{_HIDING}\nrm other || true"))
    assert _is_refused(_edit(script, "rm lock", "rm other || true"))


def test_every_replaced_place_counts(script: Path) -> None:
    script.write_text("#!/bin/bash\nfirst\nrm lock\nlast\nrm lock\n")
    assert _is_refused(_edit(script, "rm lock", _HIDING, replace_all=True))


def test_an_edit_that_cannot_apply_is_judged_by_its_text(script: Path) -> None:
    assert _is_refused(_edit(script, "not there", _HIDING))
    script.write_text("rm lock\nrm lock\n")
    assert _is_refused(_edit(script, "rm lock", _HIDING))


def test_an_untracked_file_is_judged_in_full(script: Path) -> None:
    other = script.with_name("other.sh")
    other.write_text("rm lock\n")
    assert _is_refused(_edit(other, "rm lock", _HIDING))
    assert _is_refused(_write(script.with_name("new.sh"), _COMMITTED))
