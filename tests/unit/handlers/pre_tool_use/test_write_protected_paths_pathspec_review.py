"""Pathspec precision and gaps: wildcards, whole-tree selectors, icase, locale quotes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options

MIXED = [".env.*.local", "config/*.key", "secrets/**"]


def _matches(root: Path, paths: list[str], command: str) -> bool:
    handler = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(handler, {"paths": paths})
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    return handler.matches(hook_input)


@pytest.mark.parametrize(
    "command",
    [
        "git rm '*.pyc'",
        "git checkout -- '*.md'",
        "git stash push -- '*.md'",
    ],
)
def test_an_unrelated_wildcard_pathspec_is_allowed(tmp_path: Path, command: str) -> None:
    assert _matches(tmp_path, MIXED, command) is False


def test_an_unrelated_wildcard_pathspec_is_allowed_against_a_recursive_glob(
    tmp_path: Path,
) -> None:
    assert _matches(tmp_path, ["**/.env"], "git restore 'src/*.py'") is False


def test_a_wildcard_pathspec_that_could_match_a_listed_file_is_denied(tmp_path: Path) -> None:
    assert _matches(tmp_path, MIXED, "git rm '.env*'") is True


@pytest.mark.parametrize(
    "command",
    [
        "git rm -r ':/'",
        "git checkout HEAD -- ':/'",
        "git checkout -- ':!docs'",
        "git checkout -- ':(exclude)docs'",
        "git rm -r ':(top)'",
    ],
)
def test_a_whole_tree_pathspec_is_denied(tmp_path: Path, command: str) -> None:
    assert _matches(tmp_path, MIXED, command) is True


@pytest.mark.parametrize(
    "command",
    [
        "git rm '*.pyc'",
        "git rm '*.py'",
        "git rm '*.txt'",
        "git rm 'docs/*.md'",
        "git rm 'src/*.py'",
        "git rm ':(glob)src/*.py'",
        "git restore -- src ':!src/gen'",
        "git -C sub restore src ':!src/gen'",
    ],
)
@pytest.mark.parametrize(
    "paths", [["**/.env"], ["**/.env", *MIXED]], ids=["recursive-only", "recursive-mixed"]
)
def test_an_unrelated_pathspec_is_allowed_with_a_recursive_env_glob(
    tmp_path: Path, paths: list[str], command: str
) -> None:
    assert _matches(tmp_path, paths, command) is False


@pytest.mark.parametrize(
    "command",
    ["git rm 'sub/.env'", "git rm '*/.env'", "git rm '**/.env'", "git rm '.env*'"],
)
def test_a_git_rm_pathspec_that_could_match_a_recursive_env_glob_is_denied(
    tmp_path: Path, command: str
) -> None:
    assert _matches(tmp_path, ["**/.env", *MIXED], command) is True


_DENIED_ENV_SPECS = [
    "git rm '*/.env'",
    "git rm '**/.env'",
    "git rm ':(glob)**/.env'",
    "git rm 'su?/.env'",
]


@pytest.mark.parametrize("command", _DENIED_ENV_SPECS)
@pytest.mark.parametrize(
    "paths",
    [["**/.env"], [".env.*.local", "config/*.key", "secrets/**", "**/.env"]],
    ids=["recursive-only", "all-four"],
)
def test_a_pathspec_wildcard_reaching_a_recursive_env_glob_is_denied(
    tmp_path: Path, paths: list[str], command: str
) -> None:
    assert _matches(tmp_path, paths, command) is True


def test_an_exclusion_alone_after_a_subcommand_is_still_the_whole_tree(tmp_path: Path) -> None:
    assert _matches(tmp_path, MIXED, "git restore -- ':!src/gen'") is True
    assert _matches(tmp_path, MIXED, "git -C sub restore ':!src/gen'") is True


def test_an_icase_pathspec_is_matched_without_regard_to_case(tmp_path: Path) -> None:
    assert _matches(tmp_path, MIXED, "git rm ':(icase).ENV.X.LOCAL'") is True


def test_an_icase_pathspec_naming_something_else_is_allowed(tmp_path: Path) -> None:
    assert _matches(tmp_path, MIXED, "git rm ':(icase)README.MD'") is False


def test_a_locale_quoted_operand_is_read_as_the_string_it_spells(tmp_path: Path) -> None:
    assert _matches(tmp_path, [".env.local"], 'rm $".env.local"') is True


def test_a_locale_quoted_unrelated_operand_is_allowed(tmp_path: Path) -> None:
    assert _matches(tmp_path, [".env.local"], 'rm $"notes.txt"') is False
