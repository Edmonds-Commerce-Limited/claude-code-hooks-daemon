"""Arithmetic and the text of a program are no pathname globs (GitHub #1132, #1133, #631).

The project root holds protected files, so any word read as a glob that may match them is
refused. Bash expands no pathname in `$(( … ))` or `(( … ))`, and a quoted program handed to
`awk` or `jq` is text. What bash does expand there stays refused.
"""

from pathlib import Path

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index

_ = project

_ARITHMETIC = [
    "echo $((2 * 3))",
    "y=$((2 * 3)); echo $y",
    "(( y = 2 * 3 ))",
    'echo "$(( n * 2 ))"',
    "for ((i = 0; i * 2 < 9; i++)); do echo $i; done",
    "echo $(( (2 * 3) * 4 ))",
    "x=$(( a ? b : c ))",
]
_PROGRAMS = [
    "awk '{if(!(t in first)) first[t]=1}' j.txt",
    "awk '{if(!($1 in seen)) seen[$1]=1}' \"$F\" | sort",
    "gh api repos/o/r/contents/docs --jq '.[] | select(.name|test(\"docs/[a-z]+/.*\\\\.md\"))'",
    "gh api x --jq '.files[].filename | select(test(\"tests/helpers/.*\\\\.py\"))' | sort",
]


@pytest.fixture
def top_level(project: Path) -> Path:
    """The project with protected files, one of them a dotfile, in the working directory."""
    for name in (_PROTECTED, ".va" + "ult_pass"):
        (project / name).write_bytes(b"DUMMY\n")
    (project / "lnk").symlink_to(project / _PROTECTED)
    link_index.reset_link_indexes()
    index_project(project, SecretFileGuardHandler()._patterns())
    return project


def _wrote(content: str, root: Path) -> tuple[Decision, str]:
    handler = SecretFileGuardHandler()
    hook_input = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(root / "tool.sh"), "content": content},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


@pytest.mark.parametrize("command", [*_ARITHMETIC, *_PROGRAMS])
def test_the_text_is_allowed_in_a_command(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize("command", [*_ARITHMETIC, *_PROGRAMS])
def test_the_text_is_allowed_in_a_script(top_level: Path, command: str) -> None:
    decision, said = _wrote(f"#!/bin/bash\n{command}\n", top_level)
    assert decision is Decision.ALLOW, said


@pytest.mark.parametrize(
    "command",
    [
        "cat *",
        "((cat *) )",
        "$((cat *) )",
        "echo $(( $(cat *) * 2 ))",
        f"echo $(( $(cat {_PROTECTED}) * 2 ))",
        "sh -c '((cat *))'",
        "echo $((2 * 3)); cat *",
        "shopt -s extglob\ncat !(a)",
        "shopt -s extglob\ncat ?($y)*",
        f"P='{_PROTECTED[0]}*'; cat $P",
        "bash -c 'cat *'",
        "eval 'cat *'",
        f"awk '{{print}}' {_PROTECTED}",
    ],
)
def test_what_bash_expands_is_refused(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.DENY, said
