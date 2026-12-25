"""`git init` writes only `.git`, and a refusal says when the path is not in the command (#1101)."""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_write_protected_paths_working_directory_options import (
    _decision,
    guard,
    root,
)

from claude_code_hooks_daemon.constants import HookInputField, ToolName
from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)

__all__ = ["guard", "root"]

_NOT_WRITTEN_OUT = "does not write this path out"


def _reason(guard: WriteProtectedPathsHandler, root: Path, command: str) -> str:
    hook_input = {
        HookInputField.TOOL_NAME: ToolName.BASH,
        HookInputField.TOOL_INPUT: {"command": command},
        HookInputField.CWD: str(root),
    }
    assert guard.matches(hook_input)
    return guard.handle(hook_input).reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "git init .",
        "git init -q .",
        "a=$(date); git init -q .",
        "git -C other init .",
        "bash -c 'mkdir -p s/r; cd s/r; git init -q .; a=$(stat -c %y .git/index); git diff --quiet HEAD'",
    ],
)
def test_a_new_repository_is_allowed(
    guard: WriteProtectedPathsHandler, root: Path, command: str
) -> None:
    assert _decision(guard, root, command) == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "git init qa/record.toml",
        "git init . && rm qa/record.toml",
        "git init . > qa/record.toml",
        "git init --separate-git-dir qa/record.toml .",
        "git init --separate-git-dir=qa/record.toml .",
        "git clean -fdx .",
        "git rm -r .",
    ],
)
def test_a_write_stays_refused(guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
    assert _decision(guard, root, command) == "deny"


def test_a_repository_inside_a_protected_tree_is_refused(
    guard: WriteProtectedPathsHandler, root: Path
) -> None:
    guard._paths = ["qa/**"]
    assert _decision(guard, root, "git init qa") == "deny"


def test_the_refusal_says_when_the_path_is_not_in_the_command(
    guard: WriteProtectedPathsHandler, root: Path
) -> None:
    assert _NOT_WRITTEN_OUT in _reason(guard, root, "git rm -r .")


def test_the_refusal_of_a_named_path_is_as_before(
    guard: WriteProtectedPathsHandler, root: Path
) -> None:
    assert _NOT_WRITTEN_OUT not in _reason(guard, root, "rm qa/record.toml")
