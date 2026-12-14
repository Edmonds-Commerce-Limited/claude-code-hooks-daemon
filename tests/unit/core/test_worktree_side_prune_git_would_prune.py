"""The prune judges every registration git itself would prune, not only missing folders.

Git also prunes a registration whose folder exists but whose ``.git`` file is
gone, and one whose ``gitdir`` file is missing, empty or invalid. Each is checked
for commits only it keeps reachable, on the files and the reftable ref backends
alike, and a registration that becomes prunable after the check stops the prune.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.worktree_side import (
    _would_prune,
    mark_origin,
    prune_sparing_other_side,
)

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


def _worktree_with_unique_commit(repo: Path, name: str) -> tuple[Path, str]:
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(wt))
    mark_origin(wt, repo)
    _git(wt, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "only the worktree holds this")
    return wt, _git(wt, "rev-parse", "HEAD").strip()


class TestFolderKeptButRegistrationPrunable:
    def test_a_missing_dot_git_file_spares_the_registration(self, repo: Path) -> None:
        wt, sha = _worktree_with_unique_commit(repo, "nodotgit")
        (wt / ".git").unlink()
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert (repo / ".git" / "worktrees" / "nodotgit").is_dir()
        assert _git(repo, "rev-parse", "--verify", sha).strip() == sha
        assert any("nodotgit" in str(path) for path in outcome.unheld)

    def test_an_empty_gitdir_file_spares_the_registration(self, repo: Path) -> None:
        wt, sha = _worktree_with_unique_commit(repo, "emptylink")
        (repo / ".git" / "worktrees" / "emptylink" / "gitdir").write_text("")
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert (repo / ".git" / "worktrees" / "emptylink").is_dir()
        assert _git(repo, "rev-parse", "--verify", sha).strip() == sha
        assert any("emptylink" in str(path) for path in outcome.unheld)
        assert wt.is_dir()

    def test_a_missing_dot_git_file_without_unique_commits_is_pruned(self, repo: Path) -> None:
        wt = repo / "wts" / "plain"
        _git(repo, "worktree", "add", "-q", "--detach", str(wt))
        (wt / ".git").unlink()
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert outcome.pruned
        assert not (repo / ".git" / "worktrees" / "plain").exists()

    def test_a_spare_lock_is_lifted_after_the_run(self, repo: Path) -> None:
        _worktree_with_unique_commit(repo, "lifted")
        (repo / ".git" / "worktrees" / "lifted" / "gitdir").write_text("")
        prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert not (repo / ".git" / "worktrees" / "lifted" / "locked").exists()


class TestBecomesPrunableAfterTheCheck:
    def test_a_registration_not_checked_in_this_run_stops_the_prune(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt, sha = _worktree_with_unique_commit(repo, "late")
        real = worktree_side._would_prune
        calls: list[int] = []

        def late(repo_arg: Path, timeout: float) -> tuple[str, ...]:
            calls.append(1)
            if len(calls) == 1:
                return real(repo_arg, timeout)
            (wt / ".git").unlink()
            return real(repo_arg, timeout)

        monkeypatch.setattr(worktree_side, "_would_prune", late)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert not outcome.pruned
        assert (repo / ".git" / "worktrees" / "late").is_dir()
        assert _git(repo, "rev-parse", "--verify", sha).strip() == sha
        assert any("late" in problem for problem in outcome.problems)

    def test_an_unparseable_dry_run_prunes_nothing(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = repo / "wts" / "gone"
        _git(repo, "worktree", "add", "-q", "--detach", str(wt))
        (wt / ".git").unlink()

        def broken(repo_arg: Path, timeout: float) -> tuple[str, ...]:
            raise RuntimeError("unparseable")

        monkeypatch.setattr(worktree_side, "_would_prune", broken)
        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)
        assert not outcome.pruned
        assert (repo / ".git" / "worktrees" / "gone").is_dir()


class TestWouldPruneParsing:
    def test_names_are_read_from_the_verbose_lines(self, repo: Path) -> None:
        wt = repo / "wts" / "a"
        _git(repo, "worktree", "add", "-q", "--detach", str(wt))
        (wt / ".git").unlink()
        assert _would_prune(repo, TIMEOUT) == ("a",)

    def test_nothing_prunable_gives_an_empty_tuple(self, repo: Path) -> None:
        assert _would_prune(repo, TIMEOUT) == ()

    def test_an_unrecognised_line_raises(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        class _Out:
            returncode = 0
            stdout = ""
            stderr = "something unexpected\n"

        monkeypatch.setattr(worktree_side, "run_git", lambda *a, **k: _Out())
        with pytest.raises(RuntimeError, match="unexpected"):
            _would_prune(repo, TIMEOUT)

    def test_a_failing_git_raises(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        class _Out:
            returncode = 1
            stdout = ""
            stderr = "boom"

        monkeypatch.setattr(worktree_side, "run_git", lambda *a, **k: _Out())
        with pytest.raises(RuntimeError, match="boom"):
            _would_prune(repo, TIMEOUT)
