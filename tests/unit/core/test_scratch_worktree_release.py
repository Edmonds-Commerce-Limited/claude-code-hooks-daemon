"""A detached, clean worktree inside scratch is releasable; every other one stays held (N880).

Real repositories: a project pushed to a bare ``origin`` and linked worktrees under its
scratch root, classified exactly as the scratch sweep classifies them.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_repos import (
    RepoFindings,
    RepoKind,
    build_project_git,
    classify_entry,
)
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget, walk_entry
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    return build_git_project(tmp_path)


def _detached(gp: GitProject, rel: str) -> Path:
    """A registered worktree of the project at ``rel`` with HEAD detached on a held commit."""
    target = gp.tree.root / rel
    git(gp.project, "worktree", "add", "-q", "--detach", str(target))
    return target


def _classify(gp: GitProject, name: str) -> RepoFindings:
    walk = walk_entry(
        gp.tree.root, name, now=0.0, budget=WalkBudget(seconds=60, max_inodes=100_000)
    )
    assert walk.complete, walk.reason
    project = build_project_git(gp.project, remote="origin", default_branch="main", runner=run_git)
    return classify_entry(
        gp.tree.root,
        name,
        nodes=tuple(node.path for node in walk.value.nodes),
        markers=walk.value.git_markers,
        project=project,
    )


class TestDetachedWorktreeIsReleasable:
    def test_a_clean_detached_worktree_whose_head_a_ref_holds_is_not_protected(
        self, gp: GitProject
    ) -> None:
        _detached(gp, "wt")
        findings = _classify(gp, "wt")
        assert findings.kinds == {"wt/.git": RepoKind.DETACHED_WORKTREE}
        assert findings.protected == ()
        assert findings.stuck == ()
        assert findings.releasable_worktrees == ("wt",)

    def test_ignored_runtime_files_do_not_hold_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        (target / "untracked" / "cache-sidecar").mkdir(parents=True)
        (target / "untracked" / "cache-sidecar" / "row.json").write_text("{}")
        (target / "untracked" / "stop-events.jsonl").write_text("{}\n")
        assert _classify(gp, "wt").protected == ()

    def test_a_worktree_deeper_in_the_entry_is_named_relative_to_the_root(
        self, gp: GitProject
    ) -> None:
        _detached(gp, "e/wt")
        assert _classify(gp, "e").releasable_worktrees == ("e/wt",)


class TestOtherWorktreesStayProtected:
    def test_a_worktree_with_a_branch_checked_out_names_branch_sweep(self, gp: GitProject) -> None:
        gp.worktree("wt", "feature")
        findings = _classify(gp, "wt")
        assert findings.kinds == {"wt/.git": RepoKind.REGISTERED_WORKTREE}
        text = " ".join(findings.protected)
        assert "feature" in text
        assert "branch-sweep" in text
        assert "git worktree remove" in text
        assert findings.releasable_worktrees == ()

    def test_a_detached_head_no_ref_holds_is_protected_and_says_how_to_hold_it(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "unpushed\n", "unheld")
        findings = _classify(gp, "wt")
        assert findings.kinds == {"wt/.git": RepoKind.REGISTERED_WORKTREE}
        text = " ".join(findings.protected)
        assert "no ref" in text
        assert "git branch" in text
        assert sha[:12] in text
        assert findings.releasable_worktrees == ()

    @pytest.mark.parametrize("ref", ["refs/worktree/keep", "refs/bisect/bad"])
    def test_a_ref_private_to_the_worktree_does_not_hold_its_head(
        self, gp: GitProject, ref: str
    ) -> None:
        # The record's directory, and every ref stored in it, is deleted by the prune.
        target = _detached(gp, "wt")
        commit_file(target, "work.txt", "only here\n", "private")
        git(target, "update-ref", ref, "HEAD")
        findings = _classify(gp, "wt")
        text = " ".join(findings.protected)
        assert "no ref" in text
        assert "private to the worktree" in text
        assert findings.releasable_worktrees == ()

    def test_a_shared_ref_alongside_a_private_one_still_releases_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        commit_file(target, "work.txt", "held\n", "held")
        git(target, "update-ref", "refs/worktree/keep", "HEAD")
        git(target, "branch", "keep")
        assert _classify(gp, "wt").releasable_worktrees == ("wt",)

    def test_a_commit_only_the_head_reflog_holds_protects_it(self, gp: GitProject) -> None:
        # Commit, then move HEAD to a held commit: the reflog in the record is the only root.
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "lost\n", "lost-work")
        git(target, "switch", "-q", "--detach", "main")
        findings = _classify(gp, "wt")
        text = " ".join(findings.protected)
        assert "reflog" in text
        assert sha[:12] in text
        assert "git branch" in text
        assert findings.releasable_worktrees == ()

    def test_a_reflog_commit_a_shared_ref_holds_does_not_protect_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        commit_file(target, "work.txt", "kept\n", "kept-work")
        git(target, "branch", "keep")
        git(target, "switch", "-q", "--detach", "main")
        assert _classify(gp, "wt").releasable_worktrees == ("wt",)

    def test_a_head_only_a_stale_tracking_ref_holds_protects_it(self, gp: GitProject) -> None:
        # The remote has no branch x: a later pruning fetch deletes the ref and the commit.
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "stale\n", "stale-held")
        git(gp.project, "update-ref", "refs/remotes/origin/x", sha)
        findings = _classify(gp, "wt")
        assert sha[:12] in " ".join(findings.protected)
        assert findings.releasable_worktrees == ()

    def test_a_reflog_commit_only_a_stale_tracking_ref_holds_protects_it(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "stale\n", "stale-reflog")
        git(gp.project, "update-ref", "refs/remotes/origin/x", sha)
        git(target, "switch", "-q", "--detach", "main")
        findings = _classify(gp, "wt")
        assert "reflog" in " ".join(findings.protected)
        assert findings.releasable_worktrees == ()

    def test_a_head_the_live_remote_holds_releases_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "pushed\n", "pushed")
        git(target, "push", "-q", "origin", f"{sha}:refs/heads/x")
        git(gp.project, "fetch", "-q", "origin")
        assert _classify(gp, "wt").releasable_worktrees == ("wt",)

    def test_a_worktree_with_no_reflog_is_released(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        admin = Path(git(target, "rev-parse", "--absolute-git-dir"))
        (admin / "logs" / "HEAD").unlink()
        assert _classify(gp, "wt").releasable_worktrees == ("wt",)

    def test_a_reflog_entry_whose_object_is_gone_is_skipped_and_an_older_one_still_holds(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, "wt")
        older = commit_file(target, "a.txt", "a\n", "older")
        newer = commit_file(target, "b.txt", "b\n", "newer")
        git(target, "switch", "-q", "--detach", "main")
        (gp.project / ".git" / "objects" / newer[:2] / newer[2:]).unlink()
        findings = _classify(gp, "wt")
        assert older[:12] in " ".join(findings.protected)
        assert findings.releasable_worktrees == ()

    def test_a_reflog_whose_only_extra_object_is_gone_is_released(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        gone = commit_file(target, "a.txt", "a\n", "gone")
        git(target, "switch", "-q", "--detach", "main")
        (gp.project / ".git" / "objects" / gone[:2] / gone[2:]).unlink()
        assert _classify(gp, "wt").releasable_worktrees == ("wt",)

    def test_a_reflog_commit_only_a_private_ref_holds_protects_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        sha = commit_file(target, "work.txt", "private\n", "private-work")
        git(target, "update-ref", "refs/worktree/keep", "HEAD")
        git(target, "switch", "-q", "--detach", "main")
        findings = _classify(gp, "wt")
        assert sha[:12] in " ".join(findings.protected)
        assert findings.releasable_worktrees == ()

    def test_a_locked_worktree_protects_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        git(gp.project, "worktree", "lock", "--reason", "slow mount", str(target))
        findings = _classify(gp, "wt")
        text = " ".join(findings.protected)
        assert "locked" in text
        assert "git worktree unlock" in text
        assert findings.releasable_worktrees == ()

    def test_a_committed_gitlink_protects_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        head = git(target, "rev-parse", "HEAD")
        git(target, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
        git(target, "commit", "-q", "-m", "gitlink")
        git(target, "branch", "keep")
        findings = _classify(gp, "wt")
        text = " ".join(findings.protected)
        assert "gitlink" in text
        assert "sub" in text
        assert findings.releasable_worktrees == ()

    def test_uncommitted_tracked_changes_protect_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        (target / "src" / "app.py").write_text("edited\n")
        findings = _classify(gp, "wt")
        text = " ".join(findings.protected)
        assert "uncommitted tracked change" in text
        assert "src/app.py" in text
        assert findings.releasable_worktrees == ()

    def test_a_staged_change_protects_it(self, gp: GitProject) -> None:
        target = _detached(gp, "wt")
        (target / "new.txt").write_text("staged\n")
        git(target, "add", "new.txt")
        assert "uncommitted tracked change" in " ".join(_classify(gp, "wt").protected)

    def test_every_hold_keeps_the_shell_quoted_remove_advice(self, gp: GitProject) -> None:
        target = _detached(gp, "wt x;y")
        (target / "src" / "app.py").write_text("edited\n")
        text = " ".join(_classify(gp, "wt x;y").protected)
        assert f"git worktree remove {shlex.quote(str(target))}" in text

    def test_a_mixed_entry_with_a_held_worktree_is_protected(self, gp: GitProject) -> None:
        _detached(gp, "e/free")
        gp.worktree("e/held", "feature")
        findings = _classify(gp, "e")
        assert findings.protected
        assert findings.releasable_worktrees == ()

    def test_a_git_pointer_that_names_no_record_of_the_project_is_protected(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, "wt")
        elsewhere = gp.tree.outside / "other.git"
        git(gp.tree.outside, "init", "-q", "--bare", str(elsewhere))
        (target / ".git").write_text(f"gitdir: {elsewhere}\n")
        findings = _classify(gp, "wt")
        assert findings.protected
        assert findings.releasable_worktrees == ()
