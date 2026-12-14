"""A remote delete is proven against the repository it acts on.

Configuration or environment supplied on the judged command line changes where a push
goes without the proof seeing it, so every such command is refused while the plain
delete (and `-C <dir>`) stays allowed.
"""

from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    """The disclosure tracker is a process-wide singleton; isolate each test."""
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin whose `merged` branch is merged into `main`."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    run_git(work, "push", "origin", "main:refs/heads/merged")
    run_git(work, "fetch", "origin")
    return work


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_the_plain_delete_is_still_allowed(handler: DestructiveGitHandler, clone: Path) -> None:
    assert handler.handle(_input("git push origin --delete merged", clone)).decision == "allow"


def test_a_dash_c_directory_is_refused_naming_the_canonical_form(
    handler: DestructiveGitHandler, clone: Path, tmp_path: Path
) -> None:
    command = f"git -C {clone} push origin --delete merged"
    result = handler.handle(_input(command, tmp_path))
    assert result.decision == "deny"
    assert "git push <remote> --delete <branch>" in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        "git -c remote.origin.pushurl=/elsewhere push origin --delete merged",
        "git -c url./elsewhere/.pushInsteadOf=/x push origin :merged",
        "git -cremote.origin.pushurl=/elsewhere push origin --delete merged",
        "git --config-env=remote.origin.pushurl=PUSHURL push origin --delete merged",
        "git --config-env remote.origin.pushurl=PUSHURL push origin --delete merged",
        "GIT_CONFIG_COUNT=1 git push origin --delete merged",
        "GIT_CONFIG_KEY_0=remote.origin.pushurl git push origin --delete merged",
        "GIT_CONFIG_VALUE_0=/elsewhere git push origin --delete merged",
        "GIT_CONFIG_PARAMETERS=x git push origin --delete merged",
        "GIT_CONFIG_GLOBAL=/f git push origin --delete merged",
        "GIT_CONFIG_SYSTEM=/f git push origin --delete merged",
        "GIT_CONFIG=/f git push origin --delete merged",
        "GIT_DIR=/other git push origin --delete merged",
        "GIT_WORK_TREE=/other git push origin --delete merged",
        "GIT_COMMON_DIR=/other git push origin --delete merged",
        "env GIT_DIR=/other git push origin --delete merged",
        "timeout 5 git push origin --delete merged",
        "git push origin --delete merged | cat",
        "git push origin --delete merged > /dev/null",
        "(git push origin --delete merged)",
        "git push origin --delete merged && true",
    ],
)
def test_config_or_environment_on_the_command_is_refused(
    handler: DestructiveGitHandler, clone: Path, command: str
) -> None:
    result = handler.handle(_input(command, clone))
    assert result.decision == "deny"
    assert "git push <remote> --delete <branch>" in (result.reason or "")
