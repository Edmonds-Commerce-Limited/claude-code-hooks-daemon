"""The read-only report of a pre-push landing hook that nothing will run (issue 919).

Real temporary git repositories: what matters is what git itself says the effective
hooks directory is.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.pre_push_guard import PRE_PUSH_VERB, pre_push_hook_gap
from tests.support.git_fixtures import git_setup_timeout


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=git_setup_timeout(),
    )


def _executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    return root


@pytest.fixture
def shared_hooks(repo: Path, tmp_path: Path) -> Path:
    """A hooks directory outside the clone, which ``core.hooksPath`` points at."""
    shared = tmp_path / "shared-hooks"
    shared.mkdir()
    _git(repo, "config", "core.hooksPath", str(shared))
    return shared


class TestPrePushHookGap:
    def test_the_clones_own_hooks_directory_has_no_gap(self, repo: Path) -> None:
        assert pre_push_hook_gap(repo) is None

    def test_hooks_path_elsewhere_without_a_pre_push_is_a_gap(
        self, repo: Path, shared_hooks: Path
    ) -> None:
        message = pre_push_hook_gap(repo)
        assert message is not None
        assert str(shared_hooks) in message
        assert "pre-push" in message

    def test_a_chained_pre_push_naming_the_verb_has_no_gap(
        self, repo: Path, shared_hooks: Path
    ) -> None:
        _executable(
            shared_hooks / "pre-push", f"#!/bin/sh\nexec bin/hooks-daemon {PRE_PUSH_VERB}\n"
        )
        assert pre_push_hook_gap(repo) is None

    def test_the_daemons_own_hook_in_that_directory_has_no_gap(
        self, repo: Path, shared_hooks: Path
    ) -> None:
        _executable(shared_hooks / "pre-push", "#!/bin/sh\n# hooks-daemon pre-push (Plan 00655)\n")
        assert pre_push_hook_gap(repo) is None

    def test_a_chained_pre_push_git_will_not_run_is_a_gap(
        self, repo: Path, shared_hooks: Path
    ) -> None:
        """git skips a hook without the execute bit, so naming the verb is not enough."""
        (shared_hooks / "pre-push").write_text(
            f"#!/bin/sh\nexec bin/hooks-daemon {PRE_PUSH_VERB}\n"
        )
        assert pre_push_hook_gap(repo) is not None

    def test_husky_user_hook_that_chains_the_daemon_has_no_gap(self, repo: Path) -> None:
        """Husky points core.hooksPath at .husky/_, whose stub runs .husky/<hook>."""
        stub_dir = repo / ".husky" / "_"
        stub_dir.mkdir(parents=True)
        _executable(stub_dir / "pre-push", '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n')
        _executable(repo / ".husky" / "pre-push", f'bin/hooks-daemon {PRE_PUSH_VERB} "$@"\n')
        _git(repo, "config", "core.hooksPath", ".husky/_")
        assert pre_push_hook_gap(repo) is None

    def test_husky_never_installed_is_a_gap_even_if_the_user_hook_chains(self, repo: Path) -> None:
        """Without husky's .husky/_/pre-push stub git runs nothing, whatever .husky/pre-push says."""
        (repo / ".husky" / "_").mkdir(parents=True)
        _executable(repo / ".husky" / "pre-push", f'bin/hooks-daemon {PRE_PUSH_VERB} "$@"\n')
        _git(repo, "config", "core.hooksPath", ".husky/_")
        assert pre_push_hook_gap(repo) is not None

    def test_husky_without_the_daemon_points_at_the_user_hook(self, repo: Path) -> None:
        stub_dir = repo / ".husky" / "_"
        stub_dir.mkdir(parents=True)
        _executable(stub_dir / "pre-push", '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n')
        _git(repo, "config", "core.hooksPath", ".husky/_")
        message = pre_push_hook_gap(repo)
        assert message is not None
        assert str(repo / ".husky" / "pre-push") in message

    def test_the_fix_names_the_pushing_repository_not_this_clone(
        self, repo: Path, shared_hooks: Path
    ) -> None:
        """A shared hooks directory serves every repository, so the root is resolved at push."""
        message = pre_push_hook_gap(repo)
        assert message is not None
        assert '--project-root "$(git rev-parse --show-toplevel)"' in message
        assert "git config --unset core.hooksPath" in message

    def test_a_linked_worktree_using_the_clones_own_hooks_has_no_gap(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _git(repo, "commit", "--quiet", "--allow-empty", "-m", "init")
        linked = tmp_path / "linked"
        _git(repo, "worktree", "add", "--quiet", "-b", "side", str(linked))
        assert pre_push_hook_gap(linked) is None

    def test_an_unrelated_pre_push_is_a_gap(self, repo: Path, shared_hooks: Path) -> None:
        (shared_hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n")
        message = pre_push_hook_gap(repo)
        assert message is not None
        assert str(shared_hooks) in message

    def test_writes_nothing(self, repo: Path, shared_hooks: Path) -> None:
        pre_push_hook_gap(repo)
        assert list(shared_hooks.iterdir()) == []
        assert not (repo / ".git" / "hooks" / "pre-push").exists()

    def test_not_a_repository_is_none(self, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        assert pre_push_hook_gap(plain) is None

    def test_a_git_failure_is_none_and_never_raises(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        failed = subprocess.CompletedProcess(args=[], returncode=128, stdout="", stderr="boom")
        with (
            patch("claude_code_hooks_daemon.pre_push_guard.run_git", return_value=failed),
            caplog.at_level("DEBUG"),
        ):
            assert pre_push_hook_gap(repo) is None
        assert any(record.levelname == "DEBUG" for record in caplog.records)

    def test_an_unreadable_hook_is_none_and_warns(
        self, repo: Path, shared_hooks: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An unreadable hook leaves the gap unjudged: say so at warning, never stay silent."""
        _executable(shared_hooks / "pre-push", "#!/bin/sh\nexit 0\n")
        with (
            patch.object(Path, "read_text", side_effect=PermissionError("denied")),
            caplog.at_level("DEBUG"),
        ):
            assert pre_push_hook_gap(repo) is None
        assert any(record.levelno >= logging.WARNING for record in caplog.records)
