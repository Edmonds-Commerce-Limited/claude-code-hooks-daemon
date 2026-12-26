"""A remote-tracking ref no configured remote owns is stale, and no remote is asked (#803)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side import stale_tracking_refs
from tests.support.git_fixtures import run_git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "-q")
    run_git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    for name in ("origin", "team", "team/a"):
        # Not by `git remote add`: a newer git refuses `team/a` beside `team`, which a
        # config written by an older one may still hold.
        run_git(tmp_path, "config", f"remote.{name}.url", str(tmp_path / "nowhere"))
    for ref in ("origin/main", "pr/7", "team/a/main"):
        run_git(tmp_path, "update-ref", f"refs/remotes/{ref}", "HEAD")
    return tmp_path


def test_only_configured_remotes_are_asked(repo: Path) -> None:
    tip = (repo / ".git" / "refs" / "remotes" / "pr" / "7").read_text().strip()
    asked: list[str] = []

    def heads(remote: str) -> dict[str, str]:
        asked.append(remote)
        return {"main": tip}

    assert stale_tracking_refs(repo, 30.0, heads) == ("refs/remotes/pr/7",)
    assert sorted(asked) == ["origin", "team/a"]


def test_an_unlisted_set_of_remotes_is_a_reason(tmp_path: Path) -> None:
    said = stale_tracking_refs(tmp_path / "missing", 30.0, lambda _remote: {})
    assert isinstance(said, str)
