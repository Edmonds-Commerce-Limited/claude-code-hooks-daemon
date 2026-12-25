"""write_protected_paths: a git listing with a quoted pattern writes no file (GitHub #819)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options


def _refused(root: Path, command: str) -> bool:
    (root / "docs" / "a" / "x-runs").mkdir(parents=True)
    guard = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(guard, {"paths": ["docs/**/*-runs/**"]})
    return guard.matches(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}
    )


@pytest.mark.parametrize(
    "command",
    [
        "git worktree list | grep x; git branch --list 'agent-a*' -v --no-abbrev | grep y",
        "git branch --list 'a*' --format='%(refname)'",
        "git tag -l 'v3*'",
        "git tag --list 'v3*' --sort=-creatordate",
        "git fetch origin 'refs/heads/*:refs/remotes/origin/*'",
        "git push origin 'refs/tags/v3*'",
        "git reflog show --grep-reflog='x*' main",
        "git show-branch 'a*'",
    ],
)
def test_a_command_on_refs_writes_no_listed_file(tmp_path: Path, command: str) -> None:
    assert not _refused(tmp_path, command)


@pytest.mark.parametrize(
    "command",
    [
        "git tag -l 'v3*' > docs/a/x-runs/tags",
        "git tag -l 'v3*' | tee docs/a/x-runs/tags",
        "git checkout -- 'docs/a/x-*'",
        "git rm 'docs/a/x-runs/*'",
    ],
)
def test_a_write_beside_it_stays_refused(tmp_path: Path, command: str) -> None:
    assert _refused(tmp_path, command)
