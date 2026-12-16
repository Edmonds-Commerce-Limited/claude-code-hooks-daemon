"""The prune of gone worktree registrations also protects every id its reflogs name.

A reflog entry names two ids, the one it moved from and the one it moved to. The
oldest surviving entry of a reflog can name a commit only as the id it moved
from, and the reflogs of per-worktree refs are deleted with the registration just
as the HEAD reflog is, so both are read on the files and the reftable backends.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.worktree_side import mark_origin, prune_sparing_other_side
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain

TIMEOUT = 30.0
_IDENTITY = ("-c", "user.email=t@example.com", "-c", "user.name=t")
_UNREADABLE_HISTORY = "its reflog history cannot be fully read on this ref backend"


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
def backend(request: pytest.FixtureRequest) -> str:
    name: str = request.param
    if name == "reftable" and _git_version() < (2, 45):
        pytest.skip("the local git is older than 2.45 and has no reftable ref backend")
    return name


@pytest.fixture
def repo(backend: str, tmp_path: Path) -> Path:
    path = tmp_path / "main"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main", f"--ref-format={backend}")
    _git(path, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "init")
    _git(path, "config", "core.logAllRefUpdates", "always")
    return path


def _worktree(repo: Path, name: str) -> Path:
    wt = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(wt))
    mark_origin(wt, repo)
    return wt


def _own_commit(wt: Path) -> str:
    """A commit parented on the worktree's HEAD, with HEAD left where it was."""
    tree = _git(wt, "rev-parse", "HEAD^{tree}").strip()
    return _git(wt, *_IDENTITY, "commit-tree", tree, "-p", "HEAD", "-m", "only a reflog").strip()


def _registered(repo: Path) -> set[Path]:
    listing = parse_worktree_porcelain(_git(repo, "worktree", "list", "--porcelain"))
    return {r.path for r in listing}


def _drop_entries(wt: Path, ref: str, keep: int) -> None:
    """Delete the oldest entries of ``ref``'s reflog until ``keep`` entries remain."""
    while len(_git(wt, "reflog", "show", "--format=%H", ref).split()) > keep:
        _git(wt, "reflog", "delete", f"{ref}@{{{keep}}}")


def _prune_and_gone(repo: Path, wt: Path) -> worktree_side.PruneOutcome:
    shutil.rmtree(wt)
    return prune_sparing_other_side(repo, timeout=TIMEOUT)


class TestAnIdOnlyAnOldestEntryMovedFrom:
    def test_the_head_reflog_spares_the_registration(self, repo: Path) -> None:
        wt = _worktree(repo, "head-old")
        sha = _own_commit(wt)
        _git(wt, "checkout", "-q", "--detach", sha)
        _git(wt, "checkout", "-q", "--detach", "main")
        _drop_entries(wt, "HEAD", keep=1)
        assert sha not in _git(wt, "reflog", "show", "--format=%H", "HEAD").split()

        outcome = _prune_and_gone(repo, wt)

        assert wt in _registered(repo)
        assert wt in outcome.unheld
        assert any(sha in problem for problem in outcome.problems)

    def test_a_per_worktree_ref_reflog_spares_the_registration(self, repo: Path) -> None:
        wt = _worktree(repo, "ref-old")
        sha = _own_commit(wt)
        _git(wt, "update-ref", "refs/worktree/k", sha)
        _git(wt, "update-ref", "refs/worktree/k", "main")
        _drop_entries(wt, "refs/worktree/k", keep=1)

        outcome = _prune_and_gone(repo, wt)

        assert wt in _registered(repo)
        assert wt in outcome.unheld
        assert any(sha in problem for problem in outcome.problems)

    def test_a_branch_holding_the_id_lets_it_be_pruned(self, repo: Path) -> None:
        wt = _worktree(repo, "ref-old-held")
        sha = _own_commit(wt)
        _git(wt, "update-ref", "refs/worktree/k", sha)
        _git(wt, "update-ref", "refs/worktree/k", "main")
        _drop_entries(wt, "refs/worktree/k", keep=1)
        _git(repo, "branch", "saved", sha)

        _prune_and_gone(repo, wt)

        assert wt not in _registered(repo)


class TestPerWorktreeRefReflogs:
    @pytest.mark.parametrize("ref", ["refs/worktree/k", "refs/bisect/bad", "refs/rewritten/r"])
    def test_a_commit_only_the_reflog_of_a_moved_ref_holds_spares_it(
        self, repo: Path, backend: str, ref: str
    ) -> None:
        wt = _worktree(repo, "ref-new")
        sha = _own_commit(wt)
        _git(wt, "update-ref", ref, sha)
        _git(wt, "update-ref", ref, "main")

        outcome = _prune_and_gone(repo, wt)

        assert wt in _registered(repo)
        assert wt in outcome.unheld
        # On reftable the two-entry reflog is spared unread, so no commit is named.
        named = sha if backend == "files" else _UNREADABLE_HISTORY
        assert any(named in problem for problem in outcome.problems)

    def test_a_git_without_reflog_list_reads_the_refs_that_exist(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real: Callable[..., str] = worktree_side._admin_git

        def never_lists(repo_: Path, admin: Path, timeout: float, *args: str) -> str:
            assert args[:2] != ("reflog", "list")
            return real(repo_, admin, timeout, *args)

        monkeypatch.setattr(worktree_side, "_reflog_list_supported", lambda _repo, _timeout: False)
        monkeypatch.setattr(worktree_side, "_admin_git", never_lists)
        wt = _worktree(repo, "fallback")
        sha = _own_commit(wt)
        _git(wt, "update-ref", "refs/worktree/k", sha)

        outcome = _prune_and_gone(repo, wt)

        assert wt in outcome.unheld
        assert any(sha in problem for problem in outcome.problems)

    def test_the_listing_of_reflogs_failing_on_a_git_that_has_it_spares(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real: Callable[..., str] = worktree_side._admin_git

        def list_fails(repo_: Path, admin: Path, timeout: float, *args: str) -> str:
            if args[:2] == ("reflog", "list"):
                raise ValueError("git reflog failed (timed out)")
            return real(repo_, admin, timeout, *args)

        monkeypatch.setattr(worktree_side, "_reflog_list_supported", lambda _repo, _timeout: True)
        monkeypatch.setattr(worktree_side, "_admin_git", list_fails)
        wt = _worktree(repo, "list-fails")

        outcome = _prune_and_gone(repo, wt)

        assert wt in _registered(repo)
        assert wt in outcome.unheld

    def test_an_unreadable_git_version_spares(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(_repo: Path, _timeout: float) -> bool:
            raise ValueError("git --version failed")

        monkeypatch.setattr(worktree_side, "_reflog_list_supported", broken)
        wt = _worktree(repo, "no-version")

        outcome = _prune_and_gone(repo, wt)

        assert wt in outcome.unheld


class TestFailClosed:
    def test_a_reflog_git_cannot_read_spares_the_registration(
        self, repo: Path, backend: str
    ) -> None:
        wt = _worktree(repo, "unreadable")
        _git(wt, "update-ref", "refs/worktree/k", "main")
        admin = repo / ".git" / "worktrees" / "unreadable"
        shutil.rmtree(wt)
        if backend == "files":
            (admin / "logs" / "refs" / "worktree" / "k").write_text("not a reflog line\n")
        else:
            for table in (admin / "reftable").iterdir():
                if table.name != "tables.list":
                    table.write_bytes(b"corrupt")

        outcome = prune_sparing_other_side(repo, timeout=TIMEOUT)

        assert wt in outcome.unheld

    def test_more_reflogs_than_the_cap_spares_the_registration(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_side, "_MAX_REFLOGS", 2)
        wt = _worktree(repo, "many")
        for index in range(3):
            _git(wt, "update-ref", f"refs/worktree/r{index}", "main")

        outcome = _prune_and_gone(repo, wt)

        assert wt in outcome.unheld
        assert any("reflogs" in problem for problem in outcome.problems)

    def test_an_interior_old_id_on_the_files_backend_spares_it(
        self, repo: Path, backend: str
    ) -> None:
        if backend != "files":
            pytest.skip("the raw reflog is only read on the files backend")
        wt = _worktree(repo, "interior")
        sha = _own_commit(wt)
        tree = _git(wt, "rev-parse", "HEAD^{tree}").strip()
        other = _git(wt, *_IDENTITY, "commit-tree", tree, "-p", "HEAD", "-m", "other").strip()
        _git(wt, "checkout", "-q", "--detach", other)
        _git(wt, "checkout", "-q", "--detach", "main")
        log = repo / ".git" / "worktrees" / "interior" / "logs" / "HEAD"
        lines = log.read_text().splitlines()
        assert len(lines) >= 3
        _, rest = lines[-1].split(" ", 1)
        lines[-1] = f"{sha} {rest}"
        log.write_text("\n".join(lines) + "\n")
        assert sha not in _git(wt, "reflog", "show", "--format=%H", "HEAD").split()

        outcome = _prune_and_gone(repo, wt)

        assert wt in outcome.unheld
        assert any(sha in problem for problem in outcome.problems)


class TestNothingUniqueIsStillPruned:
    def test_a_fresh_gone_worktree_is_pruned(self, repo: Path) -> None:
        wt = _worktree(repo, "clean")

        outcome = _prune_and_gone(repo, wt)

        assert wt not in _registered(repo)
        assert outcome.unheld == ()

    def test_a_single_entry_reflog_on_a_held_commit_is_pruned(self, repo: Path) -> None:
        wt = _worktree(repo, "held")
        _git(wt, "update-ref", "refs/worktree/k", "main")

        _prune_and_gone(repo, wt)

        assert wt not in _registered(repo)

    def test_a_long_reflog_on_held_commits_is_pruned_only_where_it_is_fully_read(
        self, repo: Path, backend: str
    ) -> None:
        wt = _worktree(repo, "held-long")
        other = _git(wt, *_IDENTITY, "commit-tree", "main^{tree}", "-m", "held").strip()
        _git(repo, "branch", "keep", other)
        _git(wt, "update-ref", "refs/worktree/k", other)
        _git(wt, "update-ref", "refs/worktree/k", "main")

        _prune_and_gone(repo, wt)

        assert (wt not in _registered(repo)) is (backend == "files")


class TestReftableInteriorHistory:
    def test_a_gc_expired_interior_entry_spares_the_registration(
        self, repo: Path, backend: str
    ) -> None:
        if backend != "reftable":
            pytest.skip("files-backend reflogs are read in full")
        wt = _worktree(repo, "gc-gap")
        first = _own_commit(wt)
        tree = _git(wt, "rev-parse", "HEAD^{tree}").strip()
        second = _git(wt, *_IDENTITY, "commit-tree", tree, "-p", "HEAD", "-m", "two").strip()
        for target in (first, second, "main"):
            _git(wt, "checkout", "-q", "--detach", target)
        # A deleted interior entry leaves its neighbour naming an id the list no longer shows.
        _git(wt, "reflog", "delete", "HEAD@{1}")
        assert len(_git(wt, "reflog", "show", "--format=%H", "HEAD").split()) > 1

        outcome = _prune_and_gone(repo, wt)

        assert wt in _registered(repo)
        assert wt in outcome.unheld
        assert any(_UNREADABLE_HISTORY in problem for problem in outcome.problems)
        assert any("git worktree prune" in problem for problem in outcome.problems)
