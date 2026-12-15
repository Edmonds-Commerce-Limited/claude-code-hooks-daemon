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
def worktree_record_holds_no_unique_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every canned worktree's own record as holding no commit another ref lacks.

    The unique-commit check asks git about the registration's admin directory, which a
    fake-git test (a made-up ``/repo``) does not have. Its real behaviour is tested in
    ``test_worktree_side`` and in the real-git reap tests.
    """
    from claude_code_hooks_daemon.core import worktree_reaping

    monkeypatch.setattr(worktree_reaping, "unique_commit_reason", lambda *_a, **_k: None)


@pytest.fixture
def default_branch_is_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve the default branch to ``main`` for tests that fake git behind a made-up path.

    ``worktree-reap`` validates ``--base-branch`` against the resolved default, which
    needs a real repository; a fake-git test has none.
    """
    monkeypatch.setattr(git_sync, "resolve_default_branch", lambda _config, _repo: "main")
