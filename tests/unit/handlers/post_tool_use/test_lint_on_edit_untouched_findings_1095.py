"""A finding that was in the file before an edit does not deny it (GitHub #1095).

The real linters run here: what matters is that the text before the edit and the text after it
are judged alike.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler

_SCRIPT = '#!/bin/bash\na=old\necho "$a"\n\ncd "$1"\n'

pytestmark = pytest.mark.skipif(
    shutil.which("shellcheck") is None, reason="shellcheck is not installed"
)


def _edit(
    path: Path, before: str, old: str, new: str, handler: LintOnEditHandler | None = None
) -> BlockingResult:
    assert before.count(old) == 1
    path.write_text(before.replace(old, new), encoding="utf-8")
    return (handler or LintOnEditHandler()).handle(
        {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(path), "old_string": old, "new_string": new},
        }
    )


class TestAnEditBesideAnOldFinding:
    def test_it_is_allowed_with_the_finding_named(self, tmp_path: Path) -> None:
        result = _edit(tmp_path / "s.bash", _SCRIPT, "a=old", "a=new")
        assert result.decision is Decision.ALLOW
        assert "SC2164" in "\n".join(result.context)
        assert "before this edit" in "\n".join(result.context)

    def test_it_is_allowed_when_the_edit_moves_the_line(self, tmp_path: Path) -> None:
        result = _edit(tmp_path / "s.bash", _SCRIPT, "a=old", "b=1\na=$b")
        assert result.decision is Decision.ALLOW

    def test_the_same_holds_for_python(self, tmp_path: Path) -> None:
        result = _edit(tmp_path / "m.py", "import os\n\nx = 1\n", "x = 1", "x = 2")
        assert result.decision is Decision.ALLOW
        assert "F401" in "\n".join(result.context)

    def test_a_severity_of_the_project_is_kept(self, tmp_path: Path) -> None:
        handler = LintOnEditHandler()
        handler._command_overrides = {"Shell": {"extended": "shellcheck -x -S info {file}"}}
        result = _edit(tmp_path / "s.bash", _SCRIPT, "a=old", "a=new", handler)
        assert result.decision is Decision.ALLOW
        assert result.context


class TestAFindingTheEditBringsIn:
    def test_it_is_denied_and_named_first(self, tmp_path: Path) -> None:
        result = _edit(tmp_path / "s.bash", _SCRIPT, 'echo "$a"', 'cd "$a"')
        assert result.decision is Decision.DENY
        assert result.reason is not None
        assert "New in this edit" in result.reason
        named = result.reason.split("New in this edit", 1)[1].split("\n\n", 1)[0]
        assert "line 3" in named
        assert "line 5" not in named

    def test_one_that_shows_on_another_line_is_denied(self, tmp_path: Path) -> None:
        before = "import os\n\nx = 1\nprint(x, os)\n"
        result = _edit(tmp_path / "m.py", before, "x = 1\n", "y = 1\n")
        assert result.decision is Decision.DENY
        assert result.reason is not None
        assert "F821" in result.reason

    def test_a_script_that_does_not_parse_is_denied(self, tmp_path: Path) -> None:
        result = _edit(tmp_path / "s.bash", "if true; then\na=1\n", "a=1", "a=2")
        assert result.decision is Decision.DENY


class TestWhatCannotBeCompared:
    def test_a_written_file_is_denied_as_before(self, tmp_path: Path) -> None:
        path = tmp_path / "s.bash"
        path.write_text(_SCRIPT, encoding="utf-8")
        result = LintOnEditHandler().handle(
            {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": _SCRIPT}}
        )
        assert result.decision is Decision.DENY

    def test_a_linter_that_times_out_on_the_text_leaves_the_denial(self, tmp_path: Path) -> None:
        run = subprocess.run

        def slow_on_a_text(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("input") is not None:
                raise subprocess.TimeoutExpired(args[0], 1)
            return run(*args, **kwargs)

        target = "claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit.subprocess.run"
        with patch(target, slow_on_a_text):
            result = _edit(tmp_path / "s.bash", _SCRIPT, "a=old", "a=new")
        assert result.decision is Decision.DENY

    def test_a_finding_only_the_file_itself_shows_leaves_the_denial(self, tmp_path: Path) -> None:
        """A settings file beside the script is not read for a text on standard input."""
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (scripts / ".shellcheckrc").write_text("enable=require-variable-braces\n")
        handler = LintOnEditHandler()
        handler._command_overrides = {"Shell": {"extended": "shellcheck {file}"}}
        root = "claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit.resolve_project_root"
        with patch(root, return_value=str(tmp_path)):
            result = _edit(scripts / "s.bash", _SCRIPT, "a=old", "a=$HOME", handler)
        assert result.decision is Decision.DENY
        assert result.reason is not None
        assert "SC2250" in result.reason
        assert "New in this edit" not in result.reason

    def test_a_linter_that_lists_nothing_leaves_the_denial(self, tmp_path: Path) -> None:
        handler = LintOnEditHandler()
        handler._command_overrides = {"Shell": {"extended": "shellcheck -f gcc {file}"}}
        result = _edit(tmp_path / "s.bash", _SCRIPT, "a=old", "a=new", handler)
        assert result.decision is Decision.DENY
