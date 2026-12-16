"""The prune of gone worktree registrations judges commits through git, on any ref backend.

A registration's HEAD, HEAD reflog and per-worktree refs are asked of git
rather than read as files, so the check holds for the files and the reftable
backends alike (Plan 00665).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side import mark_origin, prune_sparing_other_side
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain

TIMEOUT = 30.0
_IDENTITY = ("-c", "user.email=t@example.com", "-c", "user.name=t")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


def _git_version() -> tuple[int, int]:
    out = subprocess.run(["git", "--version"], check=True, capture_output=True, text=True).stdout
    found = re.search(r"(\d+)\.(\d+)", out)
    assert found is not None
    return int(found.group(1)), int(found.group(2))


@pytest.fixture(params=["files", "reftable"])
def repo(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    backend: str = request.param
    if backend == "reftable" and _git_version() < (2, 45):
        pytest.skip("the local git is older than 2.45 and has no reftable ref backend")
    path = tmp_path / "main"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main", f"--ref-format={backend}")
    _git(path, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "init")
    return path


def _gone(repo: Path, name: str) -> tuple[Path, Path]:
    """A marked detached worktree (path, folder) still present."""
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(wt))
    mark_origin(wt, repo)
    return wt, wt


def _remove(wt: Path) -> None:
    shutil.rmtree(wt)


def _registered(repo: Path) -> set[Path]:
    listing = parse_worktree_porcelain(_git(repo, "worktree", "list", "--porcelain"))
    return {r.path for r in listing}


def _own_commit(wt: Path) -> str:
    """A commit parented on the worktree's HEAD, with HEAD left where it was."""
    tree = _git(wt, "rev-parse", "HEAD^{tree}").strip()
    return _git(
        wt, *_IDENTITY, "commit-tree", tree, "-p", "HEAD", "-m", "only the worktree holds this"
    ).strip()


def _is_reftable(repo: Path) -> bool:
    return (repo / ".git" / "reftable").is_dir()


#: What a registration with a multi-entry reflog is spared for where git prints no old id.
_UNREADABLE_HISTORY = "its reflog history cannot be fully read on this ref backend"


class TestDetachedHead:
    def test_an_unreachable_commit_spares_the_registration_and_names_the_recovery(
        self, repo: Path
    ) -> None:
        wt, _ = _gone(repo, "det")
        _git(wt, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "own")
        sha = _git(wt, "rev-parse", "HEAD").strip()
        _remove(wt)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt in _registered(repo)
        assert wt in outcome.unheld
        if _is_reftable(repo):
            assert any(
                _UNREADABLE_HISTORY in p and "git worktree prune" in p for p in outcome.problems
            )
        else:
            assert any(f"git branch <name> {sha}" in p and str(wt) in p for p in outcome.problems)

    def test_a_commit_only_the_head_reflog_holds_spares_it(self, repo: Path) -> None:
        wt, _ = _gone(repo, "moved")
        _git(wt, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "own")
        sha = _git(wt, "rev-parse", "HEAD").strip()
        _git(wt, "checkout", "-q", "--detach", "main")
        _remove(wt)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt in outcome.unheld
        named = _UNREADABLE_HISTORY if _is_reftable(repo) else sha
        assert any(named in p for p in outcome.problems)

    def test_nothing_unique_is_pruned(self, repo: Path) -> None:
        wt, _ = _gone(repo, "clean")
        _remove(wt)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt not in _registered(repo)
        assert outcome.unheld == ()

    def test_a_commit_a_branch_holds_is_pruned(self, repo: Path) -> None:
        wt, _ = _gone(repo, "saved")
        _git(wt, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "own")
        _git(repo, "branch", "saved", _git(wt, "rev-parse", "HEAD").strip())
        _remove(wt)
        prune_sparing_other_side(repo, timeout=TIMEOUT)
        # Where git prints no id an interior entry moved from, a two-entry HEAD reflog
        # is spared whatever holds its commits.
        assert (wt not in _registered(repo)) is (not _is_reftable(repo))


class TestPerWorktreeRefs:
    @pytest.mark.parametrize("ref", ["refs/worktree/keep", "refs/bisect/bad"])
    def test_a_commit_only_a_per_worktree_ref_holds_spares_it(self, repo: Path, ref: str) -> None:
        wt, _ = _gone(repo, "perwt")
        sha = _own_commit(wt)
        _git(wt, "update-ref", ref, sha)
        _remove(wt)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt in _registered(repo)
        assert wt in outcome.unheld
        assert any(f"git branch <name> {sha}" in p for p in outcome.problems)

    def test_the_same_commit_held_by_a_branch_is_pruned(self, repo: Path) -> None:
        wt, _ = _gone(repo, "perwt-held")
        sha = _own_commit(wt)
        _git(wt, "update-ref", "refs/worktree/keep", sha)
        _git(repo, "branch", "saved", sha)
        _remove(wt)
        prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt not in _registered(repo)

    def test_a_per_worktree_ref_on_a_held_commit_is_pruned(self, repo: Path) -> None:
        wt, _ = _gone(repo, "perwt-main")
        _git(wt, "update-ref", "refs/worktree/keep", "main")
        _remove(wt)
        prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt not in _registered(repo)


class TestGitErrorsSpare:
    def test_an_admin_dir_git_cannot_read_is_spared(self, repo: Path) -> None:
        wt, _ = _gone(repo, "broken")
        _remove(wt)
        admin = repo / ".git" / "worktrees" / "broken"
        (admin / "commondir").unlink()
        (admin / "HEAD").write_text("garbage\n")
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert wt in outcome.unheld
