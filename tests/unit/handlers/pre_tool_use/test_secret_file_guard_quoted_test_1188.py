"""A quoted test or ``case`` item given to a command is read like one in the script (GitHub #1188).

Whatever runs the text compares the pattern with a string, as the script itself would. Text
beside the test in the same quotes, a value joined from parts, and text a second shell joins
with other words first are judged as before. Protected names are assembled at run time.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_SUFFIX = "." + "sec" + "ret"
_SHEBANG = "#!/usr/bin/env bash\n"

_TEXT = [
    "mutate '[[ $p == *\\$* ]]' '[[ 1 == 2 ]]'",
    "mutate '[[ $p == a\\$* ]]'",
    "mutate '[[ $p == * ]]'",
    "mutate '[[ $p != * ]] && echo y'",
    "mutate 'case $p in *\\$*) : ;; esac'",
    "mutate 'case $p in a) : ;; *) : ;; esac'",
    "mutate '(( a * b ))'",
    'mutate "[[ $p == * ]]"',
    "x='[[ $p == *\\$* ]]'",
    "local x='[[ $p == * ]]'",
    "bash -c '[[ $p == * ]]'",
    "bash run.bash\nmutate '[[ $p == * ]]'",
    "mutate \\\n  '[[ $p == * ]]'",
    "mutate '\n[[ $p == * ]]\n'",
]

_STILL_JUDGED = [
    "mutate 'cat *'",
    "mutate '[[ $p == a ]] && cat *'",
    "mutate '[[ $p == $(cat *) ]]'",
    "mutate '[ -f * ]'",
    "mutate 'case $p in a) cat * ;; esac'",
    "mutate '[[ $p == '* ']]'",
    "eval cat '[[ $p == * ]]'",
    "eval cat \\\n  '[[ $p == * ]]'",
    "ssh host cat '[[ $p == * ]]'",
    "echo cat '[[ $p == * ]]' | bash",
    "echo cat '[[ $p == * ]]' |\n  bash",
    "eval x='[[ $p == * ]]'",
    "eval cat bash -c '[[ $p == * ]]'",
    "mutate a'[[ $p == * ]]'",
    "mutate '[[ $p == * ]]'; cat *",
    "x='[[ $p == * ]]'; cat $x",
]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    (root / "sub").mkdir(parents=True)
    (root / ("demo" + _SUFFIX)).write_bytes(b"DUMMY\n")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _refused(root: Path, tool: str, tool_input: dict[str, str]) -> bool:
    handler = SecretFileGuardHandler()
    event: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input, "cwd": str(root)}
    event["transcript_path"] = str(root.parent / "transcript.jsonl")
    if not handler.matches(event):
        return False
    result = handler.handle(event)
    assert "could NOT" not in f"{result.reason} {result.context}"
    return result.decision is Decision.DENY


def _both(root: Path, text: str, shebang: str = _SHEBANG) -> tuple[bool, bool]:
    script = {"file_path": str(root / "sub" / "x.bash"), "content": f"{shebang}{text}\n"}
    return _refused(root, "Write", script), _refused(root, "Bash", {"command": text})


@pytest.mark.parametrize("text", _TEXT)
def test_a_quoted_pattern_matched_against_a_string_is_text(project: Path, text: str) -> None:
    assert _both(project, text) == (False, False)


@pytest.mark.parametrize("text", _STILL_JUDGED)
def test_a_pattern_a_shell_may_expand_stays_judged(project: Path, text: str) -> None:
    assert _both(project, text) == (True, True)


@pytest.mark.parametrize("text", ["mutate '[[ a || $p * ]]'", "sh -c '[[ a || $p * ]]'"])
def test_where_another_shell_may_read_it_a_term_that_names_a_command_is_judged(
    project: Path, text: str
) -> None:
    assert _both(project, text, "#!/bin/sh\n")[0]


def test_many_quoted_tests_on_one_line_are_read_in_time(project: Path) -> None:
    text = "mutate " + "'[[ $p == * ]]' " * 2000
    assert sfm.unexpanded_globs_masked(text).count("*") == 0
