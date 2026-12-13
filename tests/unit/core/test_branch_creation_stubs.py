"""A stub branch left at its dispatch base is not open work (Plan 00665 G9b).

An isolated agent's stub branch (``agent-<id>-<suffix>``) sits at the dispatch base
(an integration line's tip, say) while the agent works on a branch of its own. With
no commit of its own, past the unstarted grace window, and contained in the
integration line or another counted branch, it holds no work, so the open pool does
not count it. Real repositories throughout.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import age_branch_reflog

_CONFIG = BranchesConfig(default="main", unstarted_grace_hours=24, integration_lines=["release/*"])
_STUB = "agent-a1b2c3-x9"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _commit(root, "base")
    _git(root, "switch", "-q", "-c", "release/1")
    _commit(root, "c1")
    _commit(root, "c2")
    _git(root, "switch", "-q", "main")
    return root


def _open(repo: Path) -> set[str]:
    return {name for work in read_pools(repo, _CONFIG).groups[Pool.OPEN] for name in work.names}


def _stub_at(repo: Path, ref: str, *, hours: int = 25) -> None:
    _git(repo, "branch", _STUB, ref)
    age_branch_reflog(repo, _STUB, hours=hours)


class TestStubBranches:
    def test_an_aged_stub_inside_the_integration_line_is_not_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        assert _STUB not in _open(repo)

    def test_a_young_stub_is_still_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1", hours=1)
        assert _STUB in _open(repo)

    def test_a_branch_with_a_commit_of_its_own_is_open(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "-c", _STUB, "release/1")
        _commit(repo, "own")
        _git(repo, "branch", "-f", "release/1", _STUB)
        _git(repo, "switch", "-q", "main")
        age_branch_reflog(repo, _STUB, hours=25)
        assert _STUB in _open(repo)

    def test_a_stub_outside_every_counted_line_is_open(self, repo: Path) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}")
        loose = _git(repo, "commit-tree", tree, "-m", "elsewhere")
        _stub_at(repo, loose)
        assert _STUB in _open(repo)

    def test_a_stub_with_a_dirty_worktree_is_open(self, repo: Path, tmp_path: Path) -> None:
        _stub_at(repo, "release/1~1")
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(tree), _STUB)
        (tree / "scratch.txt").write_text("unsaved\n")
        assert _STUB in _open(repo)

    def test_a_stub_with_a_clean_worktree_is_not_open(self, repo: Path, tmp_path: Path) -> None:
        _stub_at(repo, "release/1~1")
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), _STUB)
        assert _STUB not in _open(repo)

    def test_a_stub_inside_another_counted_branch_is_not_open(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "-c", "feature", "main")
        _commit(repo, "f1")
        _stub_at(repo, "feature")
        _commit(repo, "f2")
        _git(repo, "switch", "-q", "main")
        open_names = _open(repo)
        assert "feature" in open_names
        assert _STUB not in open_names

    def test_two_stubs_at_one_tip_do_not_vouch_for_each_other(self, repo: Path) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}")
        loose = _git(repo, "commit-tree", tree, "-m", "elsewhere")
        _stub_at(repo, loose)
        _git(repo, "branch", "agent-d4e5f6-y1", loose)
        age_branch_reflog(repo, "agent-d4e5f6-y1", hours=25)
        assert {_STUB, "agent-d4e5f6-y1"} <= _open(repo)

    def test_a_branch_with_no_reflog_is_kept_open(self, repo: Path) -> None:
        _stub_at(repo, "release/1~1")
        (repo / ".git" / "logs" / "refs" / "heads" / _STUB).unlink()
        loose = repo / ".git" / "refs" / "heads" / _STUB
        loose.touch()
        old = loose.stat().st_mtime - 25 * 3600
        os.utime(loose, (old, old))
        assert _STUB in _open(repo)
