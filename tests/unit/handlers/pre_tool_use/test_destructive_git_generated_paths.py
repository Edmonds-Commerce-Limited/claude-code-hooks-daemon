"""A per-file discard of a project-declared generated file loses nothing (GitHub #465).

A framework rewrites a tracked file on every debug run. `git restore <file>` and
`git checkout -- <file>` of exactly such a file are allowed when the project lists it in the
`generated_paths` option; every other file, glob, directory and multi-path form stays denied.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_IDENTITY = ("-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Tracked generated `config/ref.md`, hand-written `src/a.py`, and `untracked/scratch/n.md`."""
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(root))
    for name in ("config/ref.md", "config/other.md", "src/a.py", "untracked/scratch/n.md"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("committed\n")
        _git(root, "add", "-f", name)
    _git(root, "commit", "-m", "base")
    for name in ("config/ref.md", "config/other.md", "src/a.py", "untracked/scratch/n.md"):
        (root / name).write_text("locally changed\n")
    return root


def _handler(generated: list[str]) -> DestructiveGitHandler:
    handler = DestructiveGitHandler()
    handler._generated_paths = generated
    return handler


def _decision(handler: DestructiveGitHandler, command: str, cwd: Path) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input).decision


class TestRestoreOfGeneratedFile:
    def test_declared_file_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git restore config/ref.md", repo) == Decision.ALLOW

    def test_glob_declaration_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/*.md"])
        assert _decision(handler, "git restore config/ref.md config/other.md", repo) == Decision.ALLOW

    def test_undeclared_file_stays_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git restore src/a.py", repo) == Decision.DENY

    def test_one_undeclared_among_several_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git restore config/ref.md src/a.py"
        assert _decision(handler, cmd, repo) == Decision.DENY

    def test_no_declaration_is_denied(self, repo: Path) -> None:
        assert _decision(_handler([]), "git restore config/ref.md", repo) == Decision.DENY

    def test_directory_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git restore config", repo) == Decision.DENY

    def test_glob_operand_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git restore 'config/*.md'", repo) == Decision.DENY

    def test_scratch_notes_are_never_generated(self, repo: Path) -> None:
        handler = _handler(["untracked/*"])
        assert _decision(handler, "git restore untracked/scratch/n.md", repo) == Decision.DENY

    def test_staged_restore_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git restore --source=HEAD~1 config/ref.md"
        assert _decision(handler, cmd, repo) == Decision.DENY


class TestCheckoutDashDashOfGeneratedFile:
    def test_declared_file_is_allowed(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git checkout -- config/ref.md", repo) == Decision.ALLOW

    def test_undeclared_file_stays_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        assert _decision(handler, "git checkout -- src/a.py", repo) == Decision.DENY

    def test_no_declaration_is_denied(self, repo: Path) -> None:
        assert _decision(_handler([]), "git checkout -- config/ref.md", repo) == Decision.DENY

    def test_directory_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/*"])
        assert _decision(handler, "git checkout -- config", repo) == Decision.DENY

    def test_dot_is_denied(self, repo: Path) -> None:
        handler = _handler(["*"])
        assert _decision(handler, "git checkout -- .", repo) == Decision.DENY

    def test_chained_command_is_denied(self, repo: Path) -> None:
        handler = _handler(["config/ref.md"])
        cmd = "git checkout -- config/ref.md && git checkout -- src/a.py"
        assert _decision(handler, cmd, repo) == Decision.DENY

    def test_untracked_declared_file_is_denied(self, repo: Path) -> None:
        (repo / "config" / "new.md").write_text("x\n")
        handler = _handler(["config/*.md"])
        assert _decision(handler, "git checkout -- config/new.md", repo) == Decision.DENY
