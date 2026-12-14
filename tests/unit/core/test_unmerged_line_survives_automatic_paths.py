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

import subprocess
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


def _survives(root: Path, origin: Path, tree: Path) -> None:
    assert _git(root, "rev-parse", "--verify", "refs/heads/release/x")
    assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")
    assert (tree / "notes.txt").read_text() == "keep me"
    assert (tree / "untracked-dir" / "data.txt").read_text() == "keep me too"


def _config(declared: bool) -> BranchesConfig:
    return BranchesConfig(integration_lines=["release/*"] if declared else [])


def _no_open_pull_requests(_repo: Path) -> frozenset[str]:
    return frozenset()


class TestUnmergedLineSurvivesWhenUndeclared:
    """No integration line is declared, so only the fix branch could have vouched."""

    def test_the_handed_over_sweep(self, world: tuple[Path, Path, Path]) -> None:
        root, origin, tree = world
        sweep_handed_over(
            root,
            _config(False),
            _no_open_pull_requests,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)

    def test_the_bulk_clean_with_the_remote(self, world: tuple[Path, Path, Path]) -> None:
        root, origin, tree = world
        clean_sweep(
            root,
            _config(False),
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
            config=_config(False),
            target="main",
            mode="act",
            default="main",
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)


class TestRemoteDeleteIsRefused:
    """A remote delete of the line, held only by the pushed fix branch, is refused."""

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_remote_proof_refuses_it(
        self, world: tuple[Path, Path, Path], declared: bool
    ) -> None:
        root, origin, _tree = world
        proof = prove_remote_merged(root, "origin", ["release/x"], "main", _config(declared))
        assert proof.tips == {}
        assert "release/x" in proof.problems
        assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_leased_remote_delete_pushes_nothing(
        self, world: tuple[Path, Path, Path], declared: bool
    ) -> None:
        root, origin, tree = world
        report = delete_remote_branches(root, _config(declared), "main", ["release/x"])
        assert report.deleted_remote == ()
        assert report.skipped
        _survives(root, origin, tree)

    @pytest.mark.parametrize("declared", [False, True])
    def test_the_hook_judged_push_delete_is_denied(
        self, world: tuple[Path, Path, Path], declared: bool
    ) -> None:
        root, origin, _tree = world
        handler = DestructiveGitHandler()
        handler._branches = _config(declared)
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": "git push origin --delete release/x"},
            "cwd": str(root),
        }
        assert handler.handle(hook_input).decision == "deny"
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
