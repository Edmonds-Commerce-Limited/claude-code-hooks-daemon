"""Shared fixtures for the daemon CLI tests."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.constants.protocol import (
    TEAMCHAT_KIT_ENV_VAR,
    TEAMCHAT_RUNTIME_ENV_VAR,
)
from claude_code_hooks_daemon.utils import git_sync


@pytest.fixture(autouse=True)
def no_team_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every CLI test as a session in no team, whatever seat the host session holds.

    ``branch-reject request`` reads the caller's seat from the environment (Plan 00665 A7);
    a test that needs a seat sets its own.
    """
    monkeypatch.delenv(TEAMCHAT_RUNTIME_ENV_VAR, raising=False)
    monkeypatch.delenv(TEAMCHAT_KIT_ENV_VAR, raising=False)


@pytest.fixture
def default_branch_is_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve the default branch to ``main`` for tests that fake git behind a made-up path.

    ``worktree-reap`` validates ``--base-branch`` against the resolved default, which
    needs a real repository; a fake-git test has none.
    """
    monkeypatch.setattr(git_sync, "resolve_default_branch", lambda _config, _repo: "main")
