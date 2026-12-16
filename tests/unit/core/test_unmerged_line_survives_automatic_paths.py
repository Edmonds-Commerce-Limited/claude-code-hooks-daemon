"""An unmerged line another branch is built on is never removed by an automatic path.

A branch held by another BRANCH is not merged. Only the remote default (or an
integration line, judged against the default) proves a tip merged for the automatic
paths: the handed-over sweep, the bulk clean with the remote half, the post-merge
cleanup, and every remote delete (the proof and the hook-judged push).

The world is the incident: a release line, unmerged and checked out in its own
worktree with untracked leftovers, and a fix branch built on it and pushed.

Which cases prove the holder rule: the handed-over sweep and the three remote-delete
cases (undeclared line) failed when another branch's tip containment counted as a
merge. The bulk clean and the post-merge cleanup never read a holder proof for the
line itself (its local state is unmerged, so it is never a candidate), and the
declared-line cases are refused by name first; those cases guard against a later
path adopting a holder proof, and are not evidence for this fix.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    clean_sweep,
    cleanup_after_merge,
    delete_remote_branches,
)
from claude_code_hooks_daemon.core.branch_handover import WORKTREE_GRACE_SECONDS
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.remote_branch_proof import prove_remote_merged
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, input=stdin
    ).stdout.strip()


def _commit_on(repo: Path, name: str, base: str, message: str) -> None:
    """Commit ``message``'s own file on top of ``base``: real content, never an empty commit."""
    blob = _git(repo, "hash-object", "-w", "--stdin", stdin=message)
    listing = _git(repo, "ls-tree", base)
    entries = f"{listing}\n" if listing else ""
    tree = _git(
        repo,
        "mktree",
        stdin=f"{entries}100644 blob {blob}\t{name.replace('/', '-')}.txt\n",
    )
    parent = _git(repo, "rev-parse", base)
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", message)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", f"{name}:{name}")


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Iterator[None]:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(repo, bare origin, release worktree): release/x unmerged, fix/y built on it."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _commit_on(root, "release/x", "main", "release work")
    _commit_on(root, "fix/y", "release/x", "fix on the release")
    _git(root, "fetch", "-q", "origin")
    tree = tmp_path / "wt-release"
    _git(root, "worktree", "add", "-q", str(tree), "release/x")
    (tree / "notes.txt").write_text("keep me")
    (tree / "untracked-dir").mkdir()
    (tree / "untracked-dir" / "data.txt").write_text("keep me too")
    return root, origin, tree


_MERGED = "feat/done"


@pytest.fixture
def merged(world: tuple[Path, Path, Path]) -> Path:
    """A positive control in the same world: ``feat/done`` is merged into the remote default.

    It is pushed, merged into ``main`` with a merge commit that is pushed too, and
    checked out in its own clean worktree (returned). The automatic paths MUST delete
    it, so a path that silently does nothing cannot pass the survival assertions.
    """
    root, _origin, _tree = world
    _commit_on(root, _MERGED, "main", "finished work")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge feat/done", _MERGED)
    _git(root, "push", "-q", "origin", "main")
    _git(root, "fetch", "-q", "origin")
    wt = root.parent / "wt-done"
    _git(root, "worktree", "add", "-q", str(wt), _MERGED)
    # The periodic sweep keeps a worktree touched within the last hour; this one is old.
    admin = Path(_git(wt, "rev-parse", "--absolute-git-dir"))
    long_ago = time.time() - 2 * WORKTREE_GRACE_SECONDS
    for stale in (wt, admin / "logs" / "HEAD", admin / "index", admin / "HEAD"):
        if stale.exists():
            os.utime(stale, (long_ago, long_ago))
    return wt


def _local_branches(root: Path) -> set[str]:
    return set(_git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _remote_branches(origin: Path) -> set[str]:
    return set(_git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _survives(root: Path, origin: Path, tree: Path) -> None:
    assert _git(root, "rev-parse", "--verify", "refs/heads/release/x")
    assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")
    assert (tree / "notes.txt").read_text() == "keep me"
    assert (tree / "untracked-dir" / "data.txt").read_text() == "keep me too"


def _merged_local_gone(root: Path, wt: Path) -> None:
    """The merged branch and its worktree are gone, the release line is not."""
    assert _MERGED not in _local_branches(root)
    assert not wt.exists()
    assert "release/x" in _local_branches(root)


def _config(declared: bool) -> BranchesConfig:
    return BranchesConfig(integration_lines=["release/*"] if declared else [])


def _no_open_pull_requests(_repo: Path) -> frozenset[str]:
    return frozenset()


class TestUnmergedLineSurvivesWhenUndeclared:
    """No integration line is declared, so only the fix branch could have vouched."""

    def test_the_handed_over_sweep(self, world: tuple[Path, Path, Path], merged: Path) -> None:
        root, origin, tree = world
        sweep_handed_over(
            root,
            _config(False),
            _no_open_pull_requests,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)
        _merged_local_gone(root, merged)

    def test_the_bulk_clean_with_the_remote(
        self, world: tuple[Path, Path, Path], merged: Path
    ) -> None:
        root, origin, tree = world
        clean_sweep(
            root,
            _config(False),
            dry_run=False,
            remote=True,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)
        _merged_local_gone(root, merged)
        assert _MERGED not in _remote_branches(origin)

    def test_the_cleanup_after_merge(self, world: tuple[Path, Path, Path], merged: Path) -> None:
        root, origin, tree = world
        # A branch held by a worktree is only ever advised here, so the control is
        # first released from its worktree: then the merged branch MUST be deleted.
        _git(root, "worktree", "remove", str(merged))
        cleanup_after_merge(
            root,
            ["release/x", "fix/y", _MERGED],
            config=_config(False),
            target="main",
            mode="act",
            default="main",
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)
        _merged_local_gone(root, merged)


class TestRemoteDeleteIsRefused:
    """A remote delete of the line, held only by the pushed fix branch, is refused."""

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_remote_proof_refuses_it(
        self, world: tuple[Path, Path, Path], merged: Path, declared: bool
    ) -> None:
        root, origin, _tree = world
        proof = prove_remote_merged(
            root, "origin", ["release/x", _MERGED], "main", _config(declared)
        )
        assert set(proof.tips) == {_MERGED}
        assert "release/x" in proof.problems
        assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_leased_remote_delete_pushes_nothing(
        self, world: tuple[Path, Path, Path], merged: Path, declared: bool
    ) -> None:
        root, origin, tree = world
        report = delete_remote_branches(root, _config(declared), "main", ["release/x", _MERGED])
        assert report.deleted_remote == (f"origin/{_MERGED}",)
        assert report.skipped
        assert _MERGED not in _remote_branches(origin)
        _survives(root, origin, tree)

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_hook_judged_push_delete_is_denied(
        self, world: tuple[Path, Path, Path], merged: Path, declared: bool
    ) -> None:
        root, origin, _tree = world
        handler = DestructiveGitHandler()
        handler._branches = _config(declared)

        def judge(branch: str) -> str:
            hook_input: dict[str, Any] = {
                "tool_name": "Bash",
                "tool_input": {"command": f"git push origin --delete {branch}"},
                "cwd": str(root),
            }
            return handler.handle(hook_input).decision

        assert judge("release/x") == "deny"
        # Every typed remote delete is refused; the merged branch goes only by the
        # leased route (see test_the_leased_remote_delete_pushes_nothing).
        assert judge(_MERGED) == "deny"
        assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")


class TestDeclaredLineSurvivesByPolicy:
    """A declared line is refused by name before any proof is read.

    These hold with or without the holder rule, so they guard the policy, not the fix.
    """

    def test_the_handed_over_sweep(self, world: tuple[Path, Path, Path]) -> None:
        root, origin, tree = world
        sweep_handed_over(
            root,
            _config(True),
            _no_open_pull_requests,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)

    def test_the_bulk_clean_with_the_remote(self, world: tuple[Path, Path, Path]) -> None:
        root, origin, tree = world
        clean_sweep(
            root,
            _config(True),
            dry_run=False,
            remote=True,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)

    def test_the_cleanup_after_merge(self, world: tuple[Path, Path, Path]) -> None:
        root, origin, tree = world
        cleanup_after_merge(
            root,
            ["release/x", "fix/y"],
            config=_config(True),
            target="main",
            mode="act",
            default="main",
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)
