"""One spawn for every git the daemon runs, for a test that replaces ``subprocess.run``."""

import pytest

from claude_code_hooks_daemon.utils import git_repo


@pytest.fixture
def every_git_by_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send a git that may write through ``subprocess.run`` too, like one that only reads.

    How such a git is ended is tested in ``test_git_repo_diff_lock_1100.py``; the arguments,
    the environment and the time limit are the same on both ways.
    """
    monkeypatch.setattr(git_repo, "_spawn_ending_gently", git_repo._spawn)
