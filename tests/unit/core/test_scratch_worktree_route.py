"""The agent route for detached worktrees under scratch and untracked/wt* (issue #608).

Real repositories: a project pushed to a bare ``origin``, with detached linked worktrees
in its scratch root and in ``untracked/wt*``, judged and cleared with no human step.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore
from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
from claude_code_hooks_daemon.core.scratch_archive_pack import find_gnu_tar
from claude_code_hooks_daemon.core.scratch_archive_restore import restore
from claude_code_hooks_daemon.core.scratch_worktree_route import (
    PIN_PREFIX,
    ROUTE_COMMAND,
    ArchiveSettings,
    Candidate,
    archive_worktree,
    find_detached,
    judge,
    reattach_worktree,
    remove_proven,
    worktree_proof,
)
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    return build_git_project(tmp_path)


def _detached(gp: GitProject, target: Path) -> Path:
    git(gp.project, "worktree", "add", "-q", "--detach", str(target))
    return target


def _only(gp: GitProject) -> Candidate:
    found = find_detached(gp.project)
    assert len(found) == 1, found
    return found[0]


def _nothing_live(_path: Path) -> str:
    return ""


class TestFindDetached:
    def test_lists_detached_worktrees_under_scratch_and_wt_dirs(self, gp: GitProject) -> None:
        _detached(gp, gp.tree.root / "s-1" / "wt")
        _detached(gp, gp.project / "untracked" / "wt478b")
        found = {c.path.resolve() for c in find_detached(gp.project)}
        assert found == {
            (gp.tree.root / "s-1" / "wt").resolve(),
            (gp.project / "untracked" / "wt478b").resolve(),
        }

    def test_skips_branch_worktrees_and_other_places(self, gp: GitProject) -> None:
        gp.worktree("branchy", "feature")
        _detached(gp, gp.project / "untracked" / "notes-wt")
        _detached(gp, gp.tree.base / "elsewhere")
        assert find_detached(gp.project) == []

    def test_each_candidate_is_named_by_its_record_id(self, gp: GitProject) -> None:
        _detached(gp, gp.project / "untracked" / "wt1")
        candidate = _only(gp)
        assert candidate.record_id == "wt1"
        assert "/" not in candidate.record_id


class TestProof:
    def test_a_clean_worktree_whose_head_a_ref_holds_is_proven(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        assert worktree_proof(target) == ""

    def test_regenerable_ignored_files_do_not_hold_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / "untracked" / "logs").mkdir(parents=True)
        (target / "untracked" / "logs" / "log.jsonl").write_text("{}\n")
        assert worktree_proof(target, regenerable=("untracked/logs/",)) == ""

    def test_ignored_files_not_known_regenerable_hold_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / "untracked" / "notes").mkdir(parents=True)
        (target / "untracked" / "notes" / "report.md").write_text("findings\n")
        assert "not regenerable" in worktree_proof(target)

    def test_an_untracked_file_holds_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / "draft.txt").write_text("work\n")
        assert "draft.txt" in worktree_proof(target)

    def test_a_tracked_change_holds_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / "src" / "app.py").write_text("changed\n")
        assert "uncommitted" in worktree_proof(target)

    def test_a_nested_repository_holds_it_even_when_ignored(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        nested = target / "untracked" / "plan-run"
        nested.mkdir(parents=True)
        git(nested, "init", "-q")
        assert "nested repository" in worktree_proof(target, regenerable=("untracked/plan-run/",))

    def test_a_head_no_shared_ref_holds_holds_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        commit_file(target, "new.txt", "x\n")
        assert worktree_proof(target) != ""

    def test_a_commit_only_a_per_worktree_ref_holds_holds_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        head = git(target, "rev-parse", "HEAD")
        sha = commit_file(target, "new.txt", "x\n")
        git(target, "update-ref", "refs/worktree/keep", sha)
        git(target, "checkout", "-q", "--detach", head)
        git(target, "reflog", "expire", "--expire=now", "--all")
        assert "refs/worktree/keep" in worktree_proof(target)


class TestJudge:
    def test_a_keep_marker_skips_it(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / ".scratch-keep").write_text("")
        verdict = judge(_only(gp), live=_nothing_live)
        assert ".scratch-keep" in verdict.skip

    def test_a_live_process_skips_it(self, gp: GitProject) -> None:
        _detached(gp, gp.project / "untracked" / "wt1")
        verdict = judge(_only(gp), live=lambda _p: "pid 42 works in it")
        assert "pid 42" in verdict.skip

    def test_a_proven_one_has_no_hold(self, gp: GitProject) -> None:
        _detached(gp, gp.project / "untracked" / "wt1")
        verdict = judge(_only(gp), live=_nothing_live)
        assert (verdict.skip, verdict.hold) == ("", "")


class TestRemoveProven:
    def test_removes_the_tree_and_its_record(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        assert remove_proven(gp.project, _only(gp)) == ""
        assert not target.exists()
        assert str(target) not in git(gp.project, "worktree", "list", "--porcelain")

    def test_git_itself_refuses_a_dirty_tree(self, gp: GitProject) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        candidate = _only(gp)
        (target / "draft.txt").write_text("work\n")
        assert remove_proven(gp.project, candidate) != ""
        assert (target / "draft.txt").exists()


class TestArchiveWorktree:
    def test_a_dirty_worktree_is_archived_restorably_and_its_record_pruned(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        (target / "draft.txt").write_text("work\n")
        candidate = _only(gp)
        settings = ArchiveSettings(
            project_root=gp.project,
            checkout=str(gp.project),
            tar=find_gnu_tar(),
            max_inodes=100_000,
            clock=lambda: datetime.datetime.now(datetime.UTC),
            retention_hours={"DISPOSABLE": 1.0, "UNCERTAIN": 2.0},
        )
        with ArchiveStore.open(gp.project / "untracked" / "scratch-archive") as store, store.lock():
            outcome = archive_worktree(store, candidate, settings, live=_nothing_live)
            records = store.read_index().records
        assert outcome.error == "", outcome
        assert outcome.archive_id
        assert not target.exists()
        assert [r.original_path for r in records] == ["untracked/wt1"]
        assert "--root untracked" in records[0].restore_command
        assert str(target) not in git(gp.project, "worktree", "list", "--porcelain")

    def test_route_command_is_agent_runnable(self) -> None:
        assert ROUTE_COMMAND.startswith("hooks-daemon scratch-sweep worktrees")


def _settings(gp: GitProject) -> ArchiveSettings:
    return ArchiveSettings(
        project_root=gp.project,
        checkout=str(gp.project),
        tar=find_gnu_tar(),
        max_inodes=100_000,
        clock=lambda: datetime.datetime.now(datetime.UTC),
        retention_hours={"DISPOSABLE": 1.0, "UNCERTAIN": 2.0},
    )


class TestArchivedWorktreeRestores:
    def test_unlanded_commit_staged_change_and_untracked_file_all_come_back(
        self, gp: GitProject
    ) -> None:
        target = _detached(gp, gp.project / "untracked" / "wt1")
        unlanded = commit_file(target, "unlanded.txt", "only here\n")
        (target / "src" / "app.py").write_text("staged\n")
        git(target, "add", "src/app.py")
        (target / "draft.txt").write_text("untracked\n")
        store_path = gp.project / "untracked" / "scratch-archive"
        with ArchiveStore.open(store_path) as store, store.lock():
            outcome = archive_worktree(store, _only(gp), _settings(gp), live=_nothing_live)
            record = store.read_index().by_id(outcome.archive_id)
        assert outcome.error == "", outcome
        assert not target.exists()
        pins = git(gp.project, "for-each-ref", "--format=%(refname)", PIN_PREFIX)
        assert f"{PIN_PREFIX}{outcome.archive_id}/head" in pins
        assert f"{PIN_PREFIX}{outcome.archive_id}/index" in pins
        assert record is not None and "--reattach" in record.restore_command
        git(gp.project, "reflog", "expire", "--expire=now", "--all")
        git(gp.project, "gc", "-q", "--prune=now")
        root_fd = open_dir(gp.project / "untracked")
        try:
            with ArchiveStore.open(store_path) as store, store.lock():
                restore(
                    store,
                    outcome.archive_id,
                    root_fd,
                    root_path="untracked",
                    tar=find_gnu_tar(),
                    max_inodes=100_000,
                )
        finally:
            os.close(root_fd)
        assert reattach_worktree(gp.project, target) == ""
        assert git(target, "rev-parse", "HEAD") == unlanded
        assert git(target, "diff", "--cached", "--name-only") == "src/app.py"
        assert (target / "draft.txt").read_text() == "untracked\n"
        assert str(target) in git(gp.project, "worktree", "list", "--porcelain")
        assert git(target, "status", "--porcelain", "--", "src/app.py").startswith("M ")

    def test_reattach_refuses_a_folder_with_no_manifest(self, gp: GitProject) -> None:
        folder = gp.project / "untracked" / "wt9"
        folder.mkdir(parents=True)
        assert "manifest" in reattach_worktree(gp.project, folder)
