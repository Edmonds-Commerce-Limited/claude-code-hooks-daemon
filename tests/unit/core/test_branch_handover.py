"""Merged is handed over (Plan 00656 R1, R2).

A branch is removable, local and remote, once git proves its tip is an ancestor of
ANOTHER branch that exists on the remote; that holder is never removed in the same
run unless it has a surviving holder of its own, so the work always survives.
"""

from __future__ import annotations

import subprocess
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_handover
from claude_code_hooks_daemon.core.branch_creation import open_work_charge
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision, decide_deletions
from claude_code_hooks_daemon.core.branch_handover import (
    WORKTREE_GRACE_SECONDS,
    HandoverRemoval,
    handed_over,
    open_pr_branches,
    read_open_pr_state,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over
from claude_code_hooks_daemon.core.holder_refs import fetch_holder_refs
from claude_code_hooks_daemon.utils.github_issue_validity import LIST_LIMIT, GhError
from tests.support.git_fixtures import content_tree

#: A clock past every worktree's grace period.
LATER = time.time() + 2 * WORKTREE_GRACE_SECONDS


def _work_commit(repo: Path, message: str) -> None:
    """A commit that changes a file: real work, not an empty-tree commit."""
    name = f"work-{uuid.uuid4().hex}.txt"
    (repo / name).write_text(message, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _commit_on(repo: Path, name: str, base: str, message: str) -> str:
    tree = content_tree(repo, _git(repo, "rev-parse", f"{base}^{{tree}}"))
    parent = _git(repo, "rev-parse", base)
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", message)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    return tip


def _push(repo: Path, name: str) -> None:
    _git(repo, "push", "-q", "origin", f"{name}:{name}")


def _merge_into_main(repo: Path, name: str) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")


def _names(repo: Path, config: BranchesConfig | None = None) -> dict[str, str]:
    return {h.name: h.holder for h in handed_over(repo, config or BranchesConfig(), "main")}


class TestHandedOver:
    def test_a_branch_merged_into_the_remote_default_is_handed_over(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _push(repo, "feat")
        _merge_into_main(repo, "feat")
        assert _names(repo) == {"feat": "refs/remotes/origin/main"}

    def test_a_bottom_held_by_its_childs_remote_branch_is_held_not_merged(self, repo: Path) -> None:
        """A live remote holder proves the bottom of a stack; the holder itself stays."""
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "outer", "inner", "outer")
        _push(repo, "inner")
        _push(repo, "outer")
        assert _names(repo) == {"inner": "refs/remotes/origin/outer"}

    def test_a_held_bottom_named_by_an_open_pull_request_is_kept(self, repo: Path) -> None:
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "outer", "inner", "outer")
        _push(repo, "inner")
        _push(repo, "outer")
        found = handed_over(repo, BranchesConfig(), "main", keep=frozenset({"inner"}))
        assert found == ()

    def test_a_bottom_whose_remote_holder_is_not_pushed_is_kept(self, repo: Path) -> None:
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "outer", "inner", "outer")
        _push(repo, "inner")
        assert _names(repo) == {}

    def test_an_integration_line_is_a_final_holder(self, repo: Path) -> None:
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "develop", "inner", "line")
        _push(repo, "inner")
        _push(repo, "develop")
        assert _names(repo, BranchesConfig(integration_lines=["develop"])) == {
            "inner": "refs/remotes/origin/develop"
        }

    def test_a_local_only_holder_does_not_count(self, repo: Path) -> None:
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "local-outer", "inner", "outer")
        _push(repo, "inner")
        assert _names(repo) == {}

    def test_unmerged_twin_tips_are_both_kept(self, repo: Path) -> None:
        tip = _commit_on(repo, "twin-a", "main", "twin")
        _git(repo, "update-ref", "refs/heads/twin-b", tip)
        _push(repo, "twin-a")
        _push(repo, "twin-b")
        assert _names(repo) == {}

    def test_a_chain_of_three_under_a_line_keeps_only_the_line(self, repo: Path) -> None:
        """A in B in develop: both go, each held by the line, which survives."""
        _commit_on(repo, "a", "main", "a")
        _commit_on(repo, "b", "a", "b")
        _commit_on(repo, "develop", "b", "c")
        for name in ("a", "b", "develop"):
            _push(repo, name)
        held = "refs/remotes/origin/develop"
        assert _names(repo, BranchesConfig(integration_lines=["develop"])) == {"a": held, "b": held}

    def test_a_chain_of_three_held_by_the_default_goes_entirely(self, repo: Path) -> None:
        _commit_on(repo, "a", "main", "a")
        _commit_on(repo, "b", "a", "b")
        _commit_on(repo, "c", "b", "c")
        for name in ("a", "b", "c"):
            _push(repo, name)
        _merge_into_main(repo, "c")
        assert set(_names(repo).values()) == {"refs/remotes/origin/main"}
        assert set(_names(repo)) == {"a", "b", "c"}

    def test_merged_twin_tips_both_go_as_the_default_holds_them(self, repo: Path) -> None:
        """Twin tips merged into the default are each proven by the default alone."""
        tip = _commit_on(repo, "twin-a", "main", "twin")
        _git(repo, "update-ref", "refs/heads/twin-b", tip)
        _merge_into_main(repo, "twin-a")
        _push(repo, "twin-a")
        _push(repo, "twin-b")
        config = BranchesConfig()
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert sorted(removal.remote) == ["origin/twin-a", "origin/twin-b"]
        assert _git(repo, "ls-remote", "--heads", "origin", "twin-a") == ""
        assert _git(repo, "ls-remote", "--heads", "origin", "twin-b") == ""

    def test_a_remote_copy_equal_to_a_feature_tip_is_not_handed_over(self, repo: Path) -> None:
        """Review I-B: a remote-only name has no reflog; an equal tip is a copy, not work."""
        tip = _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        _push(repo, "feat")
        _git(repo, "push", "-q", "origin", f"{tip}:refs/heads/copy")
        _git(repo, "fetch", "-q", "origin")
        assert "copy" not in _names(repo)

    def test_local_commits_past_the_remote_copy_keep_the_branch(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _push(repo, "feat")
        _merge_into_main(repo, "feat")
        _commit_on(repo, "feat", "feat", "unpushed")
        assert _names(repo) == {}

    def test_a_local_only_branch_held_by_the_remote_default_is_handed_over(
        self, repo: Path
    ) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        assert _names(repo) == {"feat": "refs/remotes/origin/main"}

    def test_special_branches_are_never_removed(self, repo: Path) -> None:
        _commit_on(repo, "release/1.0", "main", "line")
        _commit_on(repo, "keep-me", "main", "kept")
        _push(repo, "release/1.0")
        _push(repo, "keep-me")
        _merge_into_main(repo, "release/1.0")
        _merge_into_main(repo, "keep-me")
        config = BranchesConfig.model_validate(
            {"integration_lines": ["release/*"], "protected_names": ["keep-*"]}
        )
        # A protected name is never handed over; a line is, once the default holds it.
        assert _names(repo, config) == {"release/1.0": "refs/remotes/origin/main"}
        assert "main" not in _names(repo)

    def test_an_unmerged_line_is_never_handed_over(self, repo: Path) -> None:
        _commit_on(repo, "release/2.0", "main", "line")
        _push(repo, "release/2.0")
        config = BranchesConfig.model_validate({"integration_lines": ["release/*"]})
        assert _names(repo, config) == {}


class TestRemoveHandedOver:
    def test_removes_the_local_branch_and_the_remote_copy(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _push(repo, "feat")
        _merge_into_main(repo, "feat")
        config = BranchesConfig()
        removal = remove_handed_over(repo, config, "main", handed_over(repo, config, "main"))
        assert removal.local == ("feat",)
        assert removal.remote == ("origin/feat",)
        assert _git(repo, "branch", "--list", "feat") == ""
        assert _git(repo, "ls-remote", "--heads", "origin", "feat") == ""

    def test_a_dirty_worktree_keeps_its_branch(self, repo: Path, tmp_path: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        (where / "dirty.txt").write_text("work\n", encoding="utf-8")
        config = BranchesConfig()
        removal = remove_handed_over(repo, config, "main", handed_over(repo, config, "main"))
        assert removal.local == ()
        assert _git(repo, "branch", "--list", "feat") != ""
        assert any("feat" in line for line in removal.kept)
        assert (where / "dirty.txt").read_text(encoding="utf-8") == "work\n"

    def test_a_clean_worktree_goes_with_its_branch(self, repo: Path, tmp_path: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.local == ("feat",)
        assert removal.worktrees == (where,)
        assert not where.exists()

    def _holder_of_a_merged_feat(self, repo: Path, tmp_path: Path) -> Path:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        return where

    def _on_feat(self, repo: Path, where: Path) -> None:
        assert _git(where, "symbolic-ref", "-q", "HEAD") == "refs/heads/feat"
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_a_failed_recheck_puts_the_worktree_back_and_reports_why(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        where = self._holder_of_a_merged_feat(repo, tmp_path)
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        real = decide_deletions
        calls: list[int] = []

        def refuses_the_second_time(*args: Any, **kwargs: Any) -> dict[str, DeleteDecision]:
            calls.append(1)
            decisions = real(*args, **kwargs)
            if len(calls) == 1:
                return decisions
            return {
                k: replace(v, allowed=False, refusal="re-check refused")
                for k, v in decisions.items()
            }

        monkeypatch.setattr(branch_handover, "decide_deletions", refuses_the_second_time)
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.worktrees == ()
        line = next(line for line in removal.kept if "re-check refused" in line)
        assert "was put back on feat" in line
        self._on_feat(repo, where)

    def test_a_failed_worktree_removal_puts_it_back_and_reports_why(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        where = self._holder_of_a_merged_feat(repo, tmp_path)
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        monkeypatch.setattr(branch_handover, "_remove_worktree", lambda *_a, **_k: "git said no")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.worktrees == ()
        line = next(line for line in removal.kept if "git said no" in line)
        assert "git refused to remove its worktree" in line
        assert "was put back on feat" in line
        self._on_feat(repo, where)

    def test_a_worktree_that_moved_on_is_left_as_it_is_and_says_so(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        where = self._holder_of_a_merged_feat(repo, tmp_path)
        config = BranchesConfig()
        found = handed_over(repo, config, "main")

        def commits_then_refuses(*_a: Any, **_k: Any) -> str:
            _work_commit(where, "made while detached")
            return "git said no"

        monkeypatch.setattr(branch_handover, "_remove_worktree", commits_then_refuses)
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        line = next(line for line in removal.kept if "git said no" in line)
        assert "moved on after the detach, so it was left as it is" in line
        assert (
            subprocess.run(
                ["git", "-C", str(where), "symbolic-ref", "-q", "HEAD"], capture_output=True
            ).returncode
            == 1
        )

    def test_a_note_landing_after_the_check_keeps_the_worktree(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import branch_cleanup, branch_handover

        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        # The caller's own check finds nothing; the removal's last read finds a note.
        monkeypatch.setattr(branch_handover, "worktree_blockers", lambda *_a: ())
        monkeypatch.setattr(
            branch_cleanup, "worktree_blockers", lambda *_a: ("untracked/scratch/",)
        )
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.worktrees == ()
        assert where.exists()
        assert any("untracked/scratch/" in line for line in removal.kept)

    def test_a_branch_merged_only_into_an_undeclared_line_keeps_its_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """A checked-out branch held only by an ordinary branch is never handed over.

        Held by a pushed, DECLARED integration line it is finished work (owner ruling
        Q33); test_automatic_routes_owner_model covers that route.
        """
        _commit_on(repo, "feat", "main", "feat")
        _commit_on(repo, "develop", "feat", "line")
        _push(repo, "feat")
        _push(repo, "develop")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        assert found == ()
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.worktrees == ()
        assert where.exists()
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_a_stale_report_file_keeps_the_proven_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        # Plan 00665 O10: an ignored file that is neither regenerable nor scratch is kept.
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("untracked/\n", encoding="utf-8")
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        (where / "untracked").mkdir()
        (where / "untracked" / "report.txt").write_text("old\n", encoding="utf-8")
        config = BranchesConfig()
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert removal.worktrees == ()
        assert (where / "untracked" / "report.txt").read_text(encoding="utf-8") == "old\n"
        assert any("report.txt" in line for line in removal.kept)

    def test_scratch_inside_its_ttl_keeps_the_proven_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("untracked/\n", encoding="utf-8")
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        note = where / "untracked" / "scratch" / "s" / "note.md"
        note.parent.mkdir(parents=True)
        note.write_text("fresh\n", encoding="utf-8")
        config = BranchesConfig()
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert removal.worktrees == ()
        assert note.read_text(encoding="utf-8") == "fresh\n"

    def test_a_young_clean_worktree_is_kept_within_its_grace(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        config = BranchesConfig()
        removal = remove_handed_over(repo, config, "main", handed_over(repo, config, "main"))
        assert removal.local == ()
        assert where.exists()
        assert any("grace" in line for line in removal.kept)

    def test_the_worktree_stays_when_the_local_proof_refuses(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """Review I2: the local proof re-runs BEFORE the worktree is removed."""
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        where = tmp_path / "wt-feat"
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        _work_commit(where, "an agent committed meanwhile")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.local == ()
        assert where.exists()


class TestReviewFindings:
    def test_a_fresh_branch_and_its_worktree_survive(self, repo: Path, tmp_path: Path) -> None:
        """Review B2: no commits of its own yet is a NEW branch, not a merged one."""
        where = tmp_path / "wt-fresh"
        _git(repo, "worktree", "add", "-q", "-b", "fresh-agent", str(where), "main")
        config = BranchesConfig()
        assert _names(repo) == {}
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert removal.local == ()
        assert where.exists()

    def test_a_fresh_branch_off_a_feature_tip_survives(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _push(repo, "feat")
        _git(repo, "branch", "fresh", "feat")
        assert "fresh" not in _names(repo)

    def test_a_deleted_holder_on_the_live_remote_keeps_the_local_branch(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """Review B1: the tracking ref is stale; the live remote no longer holds the work."""
        _commit_on(repo, "feat-a", "main", "a")
        _commit_on(repo, "develop", "feat-a", "b")
        _push(repo, "develop")
        _git(repo, "update-ref", "-d", "refs/heads/develop")
        config = BranchesConfig(integration_lines=["develop"])
        found = handed_over(repo, config, "main")
        assert [h.name for h in found] == ["feat-a"]
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
        _git(other, "push", "-q", "origin", "--delete", "develop")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.local == ()
        assert _git(repo, "branch", "--list", "feat-a") != ""
        assert any("feat-a" in line and "live" in line for line in removal.kept)

    def test_a_force_pushed_holder_keeps_the_local_branch(self, repo: Path, tmp_path: Path) -> None:
        _commit_on(repo, "feat-a", "main", "a")
        _commit_on(repo, "feat-b", "feat-a", "b")
        _push(repo, "feat-b")
        _git(repo, "update-ref", "-d", "refs/heads/feat-b")
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
        _git(other, "config", "user.email", "o@example.com")
        _git(other, "config", "user.name", "o")
        _git(other, "checkout", "-q", "-B", "feat-b", "origin/main")
        _work_commit(other, "rewritten")
        _git(other, "push", "-q", "-f", "origin", "feat-b")
        config = BranchesConfig()
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert removal.local == ()
        assert _git(repo, "branch", "--list", "feat-a") != ""

    def test_an_unreachable_remote_deletes_nothing_local(self, repo: Path, tmp_path: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        assert removal.local == ()
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_a_line_held_remote_copy_goes_too(self, repo: Path) -> None:
        """Review I1: the remote proof accepts the integration line holding the copy."""
        _commit_on(repo, "inner", "main", "inner")
        _commit_on(repo, "develop", "inner", "outer")
        _push(repo, "inner")
        _push(repo, "develop")
        config = BranchesConfig(integration_lines=["develop"])
        removal = remove_handed_over(
            repo, config, "main", handed_over(repo, config, "main"), now=LATER
        )
        assert removal.local == ("inner",)
        assert removal.remote == ("origin/inner",)

    def test_a_kept_branch_is_counted_in_the_one_line(self, repo: Path, tmp_path: Path) -> None:
        _commit_on(repo, "done", "main", "done")
        _merge_into_main(repo, "done")
        _commit_on(repo, "feat-a", "main", "a")
        _commit_on(repo, "develop", "feat-a", "b")
        _push(repo, "develop")
        _git(repo, "update-ref", "-d", "refs/heads/develop")
        config = BranchesConfig(integration_lines=["develop"])
        found = handed_over(repo, config, "main")
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
        _git(other, "push", "-q", "origin", "--delete", "develop")
        removal = remove_handed_over(repo, config, "main", found, now=LATER)
        line = removal.summary()
        assert removal.local == ("done",)
        assert line is not None and "\n" not in line
        assert "done" in line and "kept 1" in line

    def test_a_run_that_only_kept_something_still_says_so(self) -> None:
        line = HandoverRemoval(kept=("x: reason",)).summary()
        assert line is not None and "kept 1" in line

    def test_the_summary_is_one_line(self, repo: Path) -> None:
        for name in ("a", "b"):
            _commit_on(repo, name, "main", name)
            _push(repo, name)
            _merge_into_main(repo, name)
        config = BranchesConfig()
        removal = remove_handed_over(repo, config, "main", handed_over(repo, config, "main"))
        line = removal.summary()
        assert line is not None
        assert "\n" not in line
        assert "a" in line and "b" in line


#: A config that still names the deprecated archive namespace (it loads, with a warning).
_ARCHIVE_CONFIG = BranchesConfig.model_validate(
    {"holder_namespaces": ["refs/heads/*", "refs/archive/*"]}
)


class TestArchiveHolders:
    """fedora-desktop: a tip held only under a live remote `refs/archive/*` ref is held."""

    def _archived(self, repo: Path) -> str:
        _git(repo, "checkout", "-q", "-b", "feat", "main")
        _work_commit(repo, "feat work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "push", "-q", "origin", "feat:refs/archive/feat")
        return _git(repo, "rev-parse", "feat")

    def test_an_archive_ref_holder_does_not_delete_the_branch(self, repo: Path) -> None:
        """Held by an archive ref is not merged: only the default or a line proves it."""
        self._archived(repo)
        config = _ARCHIVE_CONFIG
        assert fetch_holder_refs(repo, config) is True
        assert handed_over(repo, config, "main") == ()
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_a_namespace_not_listed_holds_nothing(self, repo: Path) -> None:
        self._archived(repo)
        config = BranchesConfig.model_validate({"holder_namespaces": ["refs/heads/*"]})
        fetch_holder_refs(repo, config)
        assert handed_over(repo, config, "main") == ()

    def test_by_default_an_archive_ref_holds_nothing(self, repo: Path) -> None:
        """Only a remote branch holds work (O2): the default names no archive namespace."""
        self._archived(repo)
        config = BranchesConfig()
        fetch_holder_refs(repo, config)
        assert handed_over(repo, config, "main") == ()

    def test_the_cap_stops_counting_an_archive_held_branch(self, repo: Path) -> None:
        self._archived(repo)
        config = BranchesConfig.model_validate(
            {
                "wip": {"cap": 50, "count_remote": True},
                "holder_namespaces": ["refs/heads/*", "refs/archive/*"],
            }
        )
        before = open_work_charge(repo, config)
        fetch_holder_refs(repo, config)
        assert open_work_charge(repo, config) == before - 1

    def test_an_archive_pruned_upstream_is_pruned_here(self, repo: Path, tmp_path: Path) -> None:
        self._archived(repo)
        config = _ARCHIVE_CONFIG
        fetch_holder_refs(repo, config)
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
        _git(other, "push", "-q", "origin", "--delete", "refs/archive/feat")
        fetch_holder_refs(repo, config)
        assert handed_over(repo, config, "main") == ()


class TestOpenPullRequests:
    """Review I-A: an open pull request's head or base is never removed."""

    def test_an_open_pr_head_is_kept(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")
        _commit_on(repo, "other", "main", "other")
        _merge_into_main(repo, "other")
        removal = sweep_handed_over(
            repo, BranchesConfig(), pr_lookup=lambda _repo: frozenset({"feat"})
        )
        assert removal.local == ("other",)
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_a_failed_lookup_keeps_everything(self, repo: Path) -> None:
        _commit_on(repo, "feat", "main", "feat")
        _merge_into_main(repo, "feat")

        def unreadable(_repo: Path) -> frozenset[str]:
            raise GhError("gh: offline")

        removal = sweep_handed_over(repo, BranchesConfig(), pr_lookup=unreadable)
        assert removal.local == ()
        assert _git(repo, "branch", "--list", "feat") != ""

    def test_handed_over_judges_every_branch_with_the_shared_predicate(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _commit_on(repo, "inner", "main", "inner")
        _push(repo, "inner")
        _merge_into_main(repo, "inner")
        asked: list[str] = []

        def refuse(name: str, *, held_by: str | None, prs: object) -> bool:
            asked.append(name)
            return False

        monkeypatch.setattr(branch_handover, "stack_bottom_removable", refuse)
        assert handed_over(repo, BranchesConfig(), "main") == ()
        assert "inner" in asked

    def test_an_unreadable_listing_is_an_unreadable_state_with_its_reason(
        self, tmp_path: Path
    ) -> None:
        def offline(_repo: Path) -> frozenset[str]:
            raise GhError("gh: offline")

        state = read_open_pr_state(tmp_path, offline)
        assert state.names is None
        assert "offline" in state.reason
        assert read_open_pr_state(tmp_path, lambda _repo: frozenset({"a"})).names == {"a"}

    def test_the_listing_names_every_head_and_base(self, tmp_path: Path) -> None:
        rows = '[{"headRefName": "feat", "baseRefName": "main"}, {"headRefName": "fix"}]'
        assert open_pr_branches(tmp_path, run_gh=lambda _args: rows) == {"feat", "main", "fix"}

    def test_an_unreadable_listing_raises(self, tmp_path: Path) -> None:
        with pytest.raises(GhError, match="no JSON"):
            open_pr_branches(tmp_path, run_gh=lambda _args: "not json")
        with pytest.raises(GhError, match="no list"):
            open_pr_branches(tmp_path, run_gh=lambda _args: "{}")

    def test_a_listing_at_the_limit_may_be_short_and_raises(self, tmp_path: Path) -> None:
        full = "[" + ",".join(['{"headRefName": "x"}'] * LIST_LIMIT) + "]"
        with pytest.raises(GhError, match="may be incomplete"):
            open_pr_branches(tmp_path, run_gh=lambda _args: full)
