"""`worktree-reap --reap` accepts every proof `delete-branch` accepts (#596).

A worktree whose branch landed on the default by cherry-pick (every commit
upstream by patch-id), or whose tip another remote branch holds, was refused on
its commit count while `delete-branch` told the agent to remove the worktree, a
step the force-removal guard blocks for `untracked/scratch/`. The reaper now
archives the scratch and reaps it. The base is the remote-tracking default, so a
stale local `main` no longer reads a merged branch as unmerged. Every test uses a
real repository, a real bare remote and a real linked worktree.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project, commit_file, git

from claude_code_hooks_daemon.core.worktree_reaping import proof_base_ref
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams

_NAME = "agent-landed-1"
_RELATIVE = f".claude/worktrees/{_NAME}"
#: Past every scratch entry's minimum age, so the evacuation is not refused as live.
_LATER_SECONDS = 2 * 86400.0


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    """The main checkout pushed to `origin`, and a linked worktree with one commit."""
    built = build_git_project(tmp_path)
    project = built.project
    commit_file(project, ".gitignore", "untracked/\n.claude/worktrees/\n", "ignore worktrees")
    git(project, "push", "-q", "origin", "main")
    git(project, "worktree", "add", "-q", "-b", _NAME, str(project / _RELATIVE))
    commit_file(project / _RELATIVE, "work.txt", "done\n", "work")
    (project / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    return built.tree


def _main(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _worktree(tree: ScratchTree) -> Path:
    return _main(tree) / _RELATIVE


def _write_scratch(tree: ScratchTree) -> None:
    note = _worktree(tree) / "untracked" / "scratch" / "notes.md"
    note.parent.mkdir(parents=True)
    note.write_text("notes\n", encoding="utf-8")


def _cherry_pick_onto_main(tree: ScratchTree) -> None:
    """Land the branch's commit on `main` under a new sha, behind another commit."""
    project = _main(tree)
    commit_file(project, "other.txt", "other\n", "unrelated main work")
    git(project, "cherry-pick", _NAME)
    git(project, "push", "-q", "origin", "main")


def _reap(tree: ScratchTree, *, reap: bool = True) -> int:
    args = argparse.Namespace(
        project_root=str(_main(tree)),
        base_branch="main",
        reap=reap,
        only=[_NAME],
        reap_branches=False,
    )
    return cmd_worktree_reap(
        args,
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=lambda: {1: Path("/elsewhere")},
        evacuate_seams=EvacuateSeams(
            wall_clock=lambda: time.time() + _LATER_SECONDS,
            process_cwds=lambda: {1: Path("/elsewhere")},
        ),
    )


def _branch_exists(tree: ScratchTree) -> bool:
    return bool(git(_main(tree), "branch", "--list", _NAME))


class TestPatchEquivalentBranch:
    def test_a_cherry_picked_branch_with_scratch_is_archived_and_reaped(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cherry_pick_onto_main(tree)
        _write_scratch(tree)

        rc = _reap(tree)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not _worktree(tree).exists(), out
        assert not _branch_exists(tree), out
        assert "scratch-sweep restore" in out, out

    def test_one_patch_not_upstream_keeps_the_worktree(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cherry_pick_onto_main(tree)
        commit_file(_worktree(tree), "more.txt", "unlanded\n", "unlanded work")
        _write_scratch(tree)

        rc = _reap(tree)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert _worktree(tree).exists()
        assert (_worktree(tree) / "untracked" / "scratch" / "notes.md").exists()
        assert _branch_exists(tree)
        assert "KEEP" in out


class TestRemoteHeldBranch:
    def test_a_tip_another_remote_branch_holds_is_archived_and_reaped(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(_main(tree), "push", "-q", "origin", f"{_NAME}:refs/heads/ci/token-failover")
        git(_main(tree), "fetch", "-q", "origin")
        _write_scratch(tree)

        rc = _reap(tree)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not _worktree(tree).exists(), out
        assert not _branch_exists(tree), out
        assert "ci/token-failover" in git(_main(tree), "ls-remote", "origin")


class TestTheBaseIsTheRemoteDefault:
    def test_a_branch_merged_on_origin_is_reaped_while_local_main_is_stale(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = _main(tree)
        git(project, "push", "-q", "origin", f"{_NAME}:main")
        git(project, "fetch", "-q", "origin")
        assert git(project, "rev-list", "--count", f"main..{_NAME}") == "1"
        _write_scratch(tree)

        rc = _reap(tree)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not _worktree(tree).exists(), out
        assert "behind" not in out

    def test_the_proof_base_is_the_remote_tracking_ref(self, tree: ScratchTree) -> None:
        assert proof_base_ref(_main(tree), "main", remote="origin") == "refs/remotes/origin/main"

    def test_with_no_remote_the_proof_base_is_the_local_branch(self, tree: ScratchTree) -> None:
        git(_main(tree), "remote", "remove", "origin")
        assert proof_base_ref(_main(tree), "main", remote="origin") == "main"
