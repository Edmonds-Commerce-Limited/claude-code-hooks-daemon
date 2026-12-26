"""``setup_worktree.sh --here`` builds the venv of a worktree that exists already (#781).

Run to the first step that needs an interpreter: an override that is none stops it there,
past every check of a new worktree and before anything is built.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from tests.source_tree_guard import SETUP_WORKTREE_REMEDY
from tests.support.git_fixtures import run_git

_ROOT = Path(__file__).resolve().parents[2]
_NO_PYTHON = "no Python >="


@pytest.fixture
def linked(tmp_path: Path) -> Path:
    """A linked worktree, on a branch of any name, that holds the scripts."""
    main = tmp_path / "main"
    main.mkdir()
    run_git(main, "init", "-q")
    shutil.copytree(_ROOT / "scripts", main / "scripts")
    shutil.copy(_ROOT / "pyproject.toml", main)
    run_git(main, "add", "-A")
    run_git(main, "commit", "-q", "-m", "scripts")
    run_git(main, "worktree", "add", "-q", "-b", "fix/any-name", str(tmp_path / "wt"))
    return tmp_path / "wt"


def _run(linked: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["bash", "scripts/setup_worktree.sh", *arguments],
        cwd=linked,
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        env={**os.environ, "HOOKS_DAEMON_PYTHON": "/no/such/python"},
    )
    assert done.returncode != 0
    return done.stdout + done.stderr


def test_an_existing_worktree_is_set_up_where_it_is(linked: Path) -> None:
    said = _run(linked, "--here")
    assert _NO_PYTHON in said
    assert f"Directory: {linked}" in said
    assert "fix/any-name" in said
    assert "itself a git worktree" not in said


def test_a_new_worktree_is_still_not_made_inside_another(linked: Path) -> None:
    said = _run(linked, "worktree-x")
    assert "itself a git worktree" in said
    assert "--here" in said


def test_here_takes_no_branch(linked: Path) -> None:
    assert "Usage" in _run(linked, "--here", "worktree-x")


def test_the_refusal_of_a_wrong_source_names_the_command_that_works() -> None:
    assert SETUP_WORKTREE_REMEDY == "./scripts/setup_worktree.sh --here"
