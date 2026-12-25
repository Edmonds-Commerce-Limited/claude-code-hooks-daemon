"""``regenerate-docs`` in a linked worktree uses the main checkout's daemon (GitHub #1151).

A client project's daemon is a git-ignored folder of the main checkout, so a linked worktree has
none. A project that works only in worktrees could refresh its generated documents nowhere.
"""

import argparse
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import (
    cmd_generate_docs,
    cmd_init_config,
    cmd_regenerate_docs,
    get_project_path,
)

_BLOCK = "<hooksdaemon>"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _args(project_root: Path) -> argparse.Namespace:
    return argparse.Namespace(project_root=project_root, include_disabled=False, output=None)


def _project(root: Path) -> Path:
    """A client project on its home branch, its daemon folder git-ignored."""
    (root / ".claude" / "hooks-daemon").mkdir(parents=True)
    (root / ".claude" / ".gitignore").write_text("hooks-daemon/\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "remote", "add", "origin", "https://example.com/acme/demo-project.git")
    init = argparse.Namespace(project_root=root, minimal=False, force=False)
    assert cmd_init_config(init) == 0
    (root / "CLAUDE.md").write_text("# Demo\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def main(tmp_path: Path) -> Path:
    return _project(tmp_path / "main")


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    where = tmp_path / "work"
    _git(main, "worktree", "add", "-q", "-b", "work", str(where))
    assert not (where / ".claude" / "hooks-daemon").exists()
    return where


def test_both_documents_are_written_in_the_worktree_only(main: Path, worktree: Path) -> None:
    assert cmd_regenerate_docs(_args(worktree)) == 0
    assert _BLOCK in (worktree / "CLAUDE.md").read_text()
    assert (worktree / ".claude" / "HOOKS-DAEMON.md").is_file()
    assert not (worktree / ".claude" / "hooks-daemon").exists()
    assert _git(main, "status", "--porcelain") == ""
    assert _git(worktree, "log", "--oneline").count("\n") == 1


def test_generate_docs_works_there_too(worktree: Path) -> None:
    assert cmd_generate_docs(_args(worktree)) == 0


def test_a_project_in_a_subfolder_is_found_in_the_main_checkout(tmp_path: Path) -> None:
    top = tmp_path / "mono"
    project = _project(top)
    app = project / "app"
    shutil.copytree(project / ".claude", app / ".claude")
    _git(project, "add", ".")
    _git(project, "commit", "-q", "-m", "app")
    _git(project, "worktree", "add", "-q", "-b", "work", str(tmp_path / "work"))
    shutil.rmtree(project / ".claude" / "hooks-daemon")
    assert cmd_generate_docs(_args(tmp_path / "work" / "app")) == 0
    assert cmd_generate_docs(_args(tmp_path / "work")) == 1


def test_other_commands_still_need_an_installation(
    worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        get_project_path(worktree)
    assert "not installed at" in capsys.readouterr().err


def test_without_a_daemon_in_the_main_checkout_it_is_refused(main: Path, worktree: Path) -> None:
    shutil.rmtree(main / ".claude" / "hooks-daemon")
    assert cmd_regenerate_docs(_args(worktree)) == 1


def test_the_refusal_on_the_home_branch_names_the_way(
    main: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_regenerate_docs(_args(main)) == 1
    said = capsys.readouterr().err
    assert "linked worktree" in said
    assert "--project-root" in said
