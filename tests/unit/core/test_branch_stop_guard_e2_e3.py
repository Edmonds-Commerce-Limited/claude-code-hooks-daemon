"""Plan 00665 E2 (#340) and E3 (ruling O8): the stop guard's keep and generated-block rules."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_keep import keep_branch
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck
from tests.unit.core.test_branch_stop_guard import (
    AGENT,
    _branch,
    _checks,
    _git,
    _judge,
    _touch,
)

_BLOCK = "<hooksdaemon>\nrules v1\n</hooksdaemon>\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


class TestPushedLevelKeptBranch:
    """#340: a pushed branch level with its remote and carrying a live keep is not abandoned."""

    def test_is_not_reported_on_any_stop(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _touch(repo, "work", AGENT)
        keep_branch(
            repo,
            [_git(repo, "rev-parse", "work").strip()],
            branch="work",
            reason="kept for the test",
            remote="origin",
            user="t",
            now=time.time(),
        )
        for _ in range(2):
            assert not {c for b, c in _checks(_judge(repo, agent=AGENT)) if b == "work"}


def _worktree(repo: Path, tmp_path: Path, text: str) -> Path:
    """A linked worktree on a pushed, touched branch whose CLAUDE.md holds ``text``."""
    _branch(repo, "work", push=True)
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt), "work")
    (wt / "CLAUDE.md").write_text(text)
    _git(wt, "add", "CLAUDE.md")
    _git(wt, "commit", "-q", "-m", "claude md")
    _git(wt, "push", "-q", "origin", "work")
    _touch(repo, "work")
    return wt


class TestGeneratedBlockIsNotWork:
    """Ruling O8: a diff wholly inside the generated block is not a dirty worktree."""

    def _dirty(self, repo: Path) -> bool:
        return ("work", StopCheck.DIRTY) in _checks(_judge(repo))

    def test_change_inside_the_block_is_not_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n\n" + _BLOCK + "\ntail\n")
        path = wt / "CLAUDE.md"
        path.write_text(path.read_text().replace("rules v1", "rules v2"))
        assert not self._dirty(repo)

    def test_one_character_outside_the_block_is_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n\n" + _BLOCK + "\ntail\n")
        path = wt / "CLAUDE.md"
        path.write_text(path.read_text().replace("rules v1", "rules v2").replace("tail", "tail!"))
        assert self._dirty(repo)

    def test_another_file_beside_a_block_change_is_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n\n" + _BLOCK)
        path = wt / "CLAUDE.md"
        path.write_text(path.read_text().replace("rules v1", "rules v2"))
        (wt / "other.txt").write_text("x")
        assert self._dirty(repo)

    def test_a_block_added_where_there_was_none_is_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n")
        (wt / "CLAUDE.md").write_text("# Title\n" + _BLOCK)
        assert self._dirty(repo)

    def test_a_removed_block_is_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n" + _BLOCK)
        (wt / "CLAUDE.md").write_text("# Title\n")
        assert self._dirty(repo)

    def test_a_staged_block_change_is_not_dirty(self, repo: Path, tmp_path: Path) -> None:
        wt = _worktree(repo, tmp_path, "# Title\n" + _BLOCK)
        path = wt / "CLAUDE.md"
        path.write_text(path.read_text().replace("rules v1", "rules v2"))
        _git(wt, "add", "CLAUDE.md")
        assert not self._dirty(repo)

    def test_single_branch_mode_main_checkout_block_change_is_not_dirty(self, repo: Path) -> None:
        path = repo / "CLAUDE.md"
        path.write_text("# Title\n" + _BLOCK)
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "claude md")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "main")
        config = BranchesConfig.model_validate({"mode": "single-branch"})
        path.write_text(path.read_text().replace("rules v1", "rules v2"))
        assert ("main", StopCheck.DIRTY) not in _checks(_judge(repo, config=config))
        path.write_text(path.read_text() + "more\n")
        assert ("main", StopCheck.DIRTY) in _checks(_judge(repo, config=config))
