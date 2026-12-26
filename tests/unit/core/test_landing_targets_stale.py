"""``landing_targets`` drops remote-tracking refs the live remote does not confirm.

A tracking ref is a memory of the remote: a later pruning fetch deletes one the remote
dropped, and whatever only it held. It must not save a commit from the stop guard's
lost-commit warning or from rescue check C, exactly as on the removal path.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_rescue import landing_targets
from tests.support.git_fixtures import git_setup_timeout

_LOCAL = "refs/heads/main"
_TRACKING = "refs/remotes/origin/main"


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    (root / "f.txt").write_text("base\n")
    git(root, "add", "f.txt")
    git(root, "commit", "-q", "-m", "base")
    git(root, "remote", "add", "origin", str(tmp_path / "nowhere"))
    git(root, "update-ref", _TRACKING, "HEAD")
    return root


def _config() -> BranchesConfig:
    return BranchesConfig(default="main")


def test_a_tracking_ref_at_the_live_tip_is_a_target(repo: Path) -> None:
    tip = git(repo, "rev-parse", "HEAD")
    targets = landing_targets(repo, _config(), live_heads=lambda _remote: {"main": tip})
    assert targets is not None
    assert set(targets) == {_LOCAL, _TRACKING}


@pytest.mark.parametrize(
    "live",
    [{}, {"main": "0" * 40}, None],
    ids=["branch gone", "tip moved", "remote unreadable"],
)
def test_a_tracking_ref_the_live_remote_does_not_confirm_is_dropped(
    repo: Path, live: Mapping[str, str] | None
) -> None:
    assert landing_targets(repo, _config(), live_heads=lambda _remote: live) == [_LOCAL]


def test_without_a_tracking_target_the_remote_is_not_asked(repo: Path) -> None:
    git(repo, "update-ref", "-d", _TRACKING)

    def never(_remote: str) -> Mapping[str, str] | None:
        raise AssertionError("no remote-tracking target, so no live read")

    assert landing_targets(repo, _config(), live_heads=never) == [_LOCAL]
