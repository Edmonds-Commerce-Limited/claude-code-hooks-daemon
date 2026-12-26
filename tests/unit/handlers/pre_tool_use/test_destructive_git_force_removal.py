"""Lossless force removal (Plan 00558 DESIGN section 11, Task 4.1).

`git branch -D` is allowed when ANY surviving ref (branch, tag or
remote-tracking ref) contains the tip, and `git worktree remove` is judged on
what the removal would lose: dirty files, ignored content outside the
regenerable globs and, when forced, a HEAD no surviving ref holds. Real
throwaway repositories throughout.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import BRANCH_LIMIT_PRINCIPLE
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import (
    Decision,
    branch_cleanup,
    branch_delete_decision,
)
from claude_code_hooks_daemon.core.force_removal import ContainmentUnknown
from claude_code_hooks_daemon.core.scratch_worktree_release import PATCH_COMPARISONS
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`inner` is held by `outer`; `solo` by nothing else; `tagged` by tag `v1`.

    Linked worktree `wt` is on branch `lane` (one unique commit), and
    `.gitignore` ignores `untracked/`.
    """
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(repo))
    (repo / ".gitignore").write_text("untracked/\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "solo")
    _commit(repo, "solo")
    _git(repo, "checkout", "-b", "inner", "main")
    _commit(repo, "inner")
    _git(repo, "checkout", "-b", "outer")
    _commit(repo, "outer")
    _git(repo, "checkout", "-b", "tagged", "main")
    _commit(repo, "tagged")
    _git(repo, "tag", "v1")
    _git(repo, "checkout", "main")
    _git(repo, "worktree", "add", "-b", "lane", str(tmp_path / "wt"))
    _commit(tmp_path / "wt", "lane")
    return repo


@pytest.fixture
def wt(repo: Path) -> Path:
    return repo.parent / "wt"


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _allowed(handler: DestructiveGitHandler, command: str, cwd: Path) -> bool:
    hook_input = _input(command, cwd)
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input).decision == Decision.ALLOW


def _deny(handler: DestructiveGitHandler, command: str, cwd: Path) -> tuple[str, str]:
    hook_input = _input(command, cwd)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == Decision.DENY
    return result.rule or "", result.reason or ""


class TestBranchDeleteHeldElsewhere:
    @pytest.mark.parametrize(
        "command",
        [
            "git branch -D inner",
            "git branch -d --force inner",
            "git update-ref -d refs/heads/inner",
            "git branch -D tagged",
        ],
    )
    def test_a_tip_only_a_local_ref_holds_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, command: str
    ) -> None:
        """A local branch or tag is no holder: only the default or a live remote branch is."""
        rule, _reason = _deny(handler, command, repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE

    @pytest.mark.parametrize(
        "command",
        [
            "git branch -D inner",
            "git branch -d --force inner",
            "git update-ref -d refs/heads/inner",
        ],
    )
    def test_a_tip_a_live_remote_branch_holds_is_still_a_refused_typed_delete(
        self, handler: DestructiveGitHandler, repo: Path, command: str
    ) -> None:
        _git(repo, "init", "--bare", "-b", "main", str(repo.parent / "origin.git"))
        _git(repo, "remote", "add", "origin", str(repo.parent / "origin.git"))
        _git(repo, "push", "-q", "origin", "main", "outer")
        _git(repo, "fetch", "-q", "origin")
        rule, reason = _deny(handler, command, repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "delete-branch inner" in reason

    def test_a_remote_branch_that_is_not_up_to_date_is_no_holder(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        """The tracking ref is stale against the live remote: it proves nothing."""
        origin = repo.parent / "origin.git"
        _git(repo, "init", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "origin", "main", "outer")
        _git(repo, "fetch", "-q", "origin")
        _git(repo, "push", "-q", "--force", "origin", "main:outer")
        rule, _reason = _deny(handler, "git branch -D inner", repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE

    def test_deleting_the_holder_in_the_same_command_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        rule, reason = _deny(handler, "git branch -D inner outer", repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "`inner`" in reason and "`outer`" in reason
        assert BRANCH_LIMIT_PRINCIPLE in reason

    def test_split_across_invocations_is_judged_as_a_whole(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _rule, reason = _deny(handler, "git branch -D inner && git branch -D outer", repo)
        assert "`inner`" in reason

    def test_the_deny_names_the_branch_and_the_decisions_refusal(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _rule, reason = _deny(handler, "git branch -D solo", repo)
        assert "`solo`" in reason
        assert "branch-reject request" in reason
        assert BRANCH_LIMIT_PRINCIPLE in reason

    def test_containment_failure_denies(
        self, handler: DestructiveGitHandler, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When git cannot answer the decision's questions the delete stays refused."""

        def broken(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(["git", *args], 128, "", "boom")

        monkeypatch.setattr(branch_delete_decision, "run_git", broken)
        rule, reason = _deny(handler, "git branch -D inner", repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "`inner`" in reason

    def test_mode_off_trusts_only_remote_tracking_refs(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        handler._branches = BranchesConfig.model_validate({"force_removal": {"mode": "off"}})
        _rule, reason = _deny(handler, "git branch -D inner", repo)
        assert "inner" in reason


def _status_times_out(monkeypatch: pytest.MonkeyPatch, *, retry_answers: bool) -> None:
    """The worktree's status times out on the short limit (and on the long one unless it answers)."""
    real = branch_cleanup.run_git

    def fake(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "status":
            if retry_answers and kwargs["timeout"] >= Timeout.GIT_WORKTREE_STATUS_RETRY:
                return real(cwd, *args, **kwargs)
            return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(branch_cleanup, "run_git", fake)


class TestWorktreeStatusTimeout:
    """GitHub #405: a timed-out status is retried, and never counted as a lost path."""

    def test_a_clean_worktree_whose_status_answers_on_the_retry_is_allowed(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _status_times_out(monkeypatch, retry_answers=True)
        assert _allowed(handler, f"git worktree remove --force {wt}", repo)

    def test_a_status_that_keeps_timing_out_is_refused_as_a_timeout(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _status_times_out(monkeypatch, retry_answers=False)
        _rule, reason = _deny(handler, f"git worktree remove --force {wt}", repo)
        # Inside a hook the check is bound by the judge's budget, not the 60 s retry.
        assert f"timed out after {Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET:g} s" in reason
        assert f"git -C {wt} status --porcelain" in reason
        assert "branch-sweep --clean --apply" in reason
        assert "path(s) the removal would lose" not in reason

    def test_a_listing_that_times_out_is_refused_as_a_timeout_not_a_lost_path(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real = branch_cleanup.run_git

        def fake(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args and args[0] == "ls-files":
                return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(branch_cleanup, "run_git", fake)
        _rule, reason = _deny(handler, f"git worktree remove --force {wt}", repo)
        assert "git ls-files timed out" in reason
        assert "path(s) the removal would lose" not in reason

    def test_every_removal_of_a_command_shares_one_judge_wide_deadline(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        second = tmp_path / "second"
        _git(repo, "worktree", "add", "-b", "second-branch", str(second), "main")
        seen: list[tuple[float, float] | None] = []
        real = branch_cleanup.run_git

        def spy(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            active = git_repo._DEADLINE.get()
            seen.append(None if active is None else (active[0], active[1]()))
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(branch_cleanup, "run_git", spy)
        command = f"git worktree remove {wt} && git worktree remove {second}"
        handler.handle(_input(command, repo))
        assert len(seen) > 2
        assert all(entry is not None for entry in seen)
        deadlines = {entry[0] for entry in seen if entry is not None}
        assert len(deadlines) == 1
        (until,) = deadlines
        now = seen[0][1] if seen[0] is not None else 0.0
        assert until - now <= Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET
        assert Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET < Timeout.CHAIN_DEADLINE_DEFAULT


class TestWorktreeRemoveForce:
    @pytest.mark.parametrize("flags", ["--force", "-f", "-f -f", "--force --force"])
    def test_clean_worktree_on_a_branch_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, flags: str
    ) -> None:
        assert _allowed(handler, f"git worktree remove {flags} {wt}", repo)

    def test_relative_path_from_dash_c(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        assert _allowed(handler, f"git -C {repo} worktree remove -f ../wt", wt.parent)

    def test_dirty_worktree_is_denied_listing_paths(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "notes.txt").write_text("work")
        rule, reason = _deny(handler, f"git worktree remove --force {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "notes.txt" in reason
        assert BRANCH_LIMIT_PRINCIPLE in reason

    def test_detached_head_with_unique_commits_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach")
        _commit(wt, "orphan")
        rule, reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "1 commit" in reason

    def test_unforced_removal_of_detached_head_with_unique_commits_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach")
        _commit(wt, "orphan")
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "1 commit" in reason

    def test_unforced_removal_of_detached_head_a_branch_holds_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach")
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_unforced_removal_on_a_branch_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_detached_head_a_branch_holds_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach")
        assert _allowed(handler, f"git worktree remove -f {wt}", repo)

    @staticmethod
    def _detached_commit_on_origin(repo: Path, wt: Path, *, url: str | None = None) -> str:
        origin = repo.parent / "origin.git"
        _git(repo, "init", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "origin", "main")
        _git(wt, "checkout", "--detach")
        _commit(wt, "orphan")
        sha = _git(wt, "rev-parse", "HEAD")
        if url is not None:
            _git(repo, "remote", "set-url", "origin", url)
        return sha

    @pytest.mark.parametrize("flags", ["", "-f"])
    def test_a_head_only_a_stale_tracking_ref_holds_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, flags: str
    ) -> None:
        # The remote has no branch x: a later pruning fetch deletes the ref and the commit.
        sha = self._detached_commit_on_origin(repo, wt)
        _git(repo, "update-ref", "refs/remotes/origin/x", sha)
        rule, reason = _deny(handler, f"git worktree remove {flags} {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "tag" in reason

    def test_a_head_held_only_through_an_unreadable_remote_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        sha = self._detached_commit_on_origin(repo, wt, url=str(tmp_path / "gone.git"))
        _git(repo, "update-ref", "refs/remotes/origin/x", sha)
        rule, reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "tag" in reason
        assert "`origin` could not be read" in reason
        assert "would lose" not in reason

    def test_commits_no_copy_of_an_unreadable_remote_holds_are_counted(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        self._detached_commit_on_origin(repo, wt, url=str(tmp_path / "gone.git"))
        _, reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert "would lose 1 commit" in reason

    def test_a_head_the_live_remote_holds_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        sha = self._detached_commit_on_origin(repo, wt)
        _git(repo, "push", "-q", "origin", f"{sha}:refs/heads/x")
        _git(repo, "fetch", "-q", "origin")
        assert _allowed(handler, f"git worktree remove -f {wt}", repo)

    def test_removing_and_deleting_its_branch_together_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        rule, reason = _deny(
            handler, f"git worktree remove --force {wt} && git branch -D lane", repo
        )
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "delete-branch lane" in reason

    def test_unknown_flag_is_unverifiable(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        rule, _reason = _deny(handler, f"git worktree remove --force --bogus {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE

    def test_a_missing_worktree_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, tmp_path: Path
    ) -> None:
        _deny(handler, f"git worktree remove -f {tmp_path / 'nope'}", repo)

    def test_mode_off_does_not_judge_worktree_removal(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        handler._branches = BranchesConfig.model_validate({"force_removal": {"mode": "off"}})
        (wt / "notes.txt").write_text("work")
        assert handler.matches(_input(f"git worktree remove -f {wt}", repo)) is True
        assert handler.handle(_input(f"git worktree remove -f {wt}", repo)).decision == (
            Decision.ALLOW
        )


class TestWorktreeHeadHeldByPatch:
    """A detached HEAD is held by ancestry only; a patch-equivalent commit is not proof."""

    def _detached_pick(self, repo: Path, wt: Path) -> None:
        """`wt` detached on a commit `pick`; branch `other` holds the same patch.

        `other` has an extra commit first so the cherry-picked commit is a different
        object: only patch-equivalence, not reachability, can hold it.
        """
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "pick")
        picked = _git(wt, "rev-parse", "HEAD")
        _git(repo, "checkout", "-b", "other", "main")
        _commit(repo, "other-extra")
        _git(repo, "cherry-pick", picked)
        _git(repo, "checkout", "main")
        assert _git(repo, "rev-parse", "other") != picked

    @pytest.mark.parametrize("flags", ["", "-f"])
    def test_a_head_whose_patch_a_branch_holds_is_kept(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, flags: str
    ) -> None:
        self._detached_pick(repo, wt)
        rule, reason = _deny(handler, f"git worktree remove {flags} {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason

    def test_a_head_with_a_commit_no_ref_holds_by_patch_is_still_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_pick(repo, wt)
        _commit(wt, "real-new-work")
        rule, reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason

    def test_a_patch_equivalent_head_with_a_dirty_worktree_is_still_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_pick(repo, wt)
        (wt / "notes.txt").write_text("work")
        rule, reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "notes.txt" in reason

    def test_a_patch_equivalent_head_with_unregenerable_ignored_content_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_pick(repo, wt)
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "plan.md").write_text("notes")
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "untracked/scratch/" in reason

    def test_deleting_the_only_patch_holder_in_the_same_command_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_pick(repo, wt)
        _rule, reason = _deny(handler, f"git worktree remove {wt} && git branch -D other", repo)
        assert "delete-branch other" in reason

    def test_the_deny_names_a_route_the_branch_cap_does_not_refuse(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "orphan")
        _rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert "switch -c" not in reason
        assert f"git -C {wt} tag --no-sign <name>" in reason

    def test_the_named_tag_route_makes_the_removal_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "orphan")
        _git(wt, "tag", "keep-orphan")
        assert _allowed(handler, f"git worktree remove {wt}", repo)


class TestPatchEquivalenceIsNoProofOfRemoval:
    """Ancestry only: a cherry-pick or rebase copy never proves a worktree HEAD held."""

    def _picked(self, repo: Path, wt: Path) -> str:
        """Detach `wt` on `pick`; return its sha. Branch `other` holds the same patch."""
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "pick")
        picked = _git(wt, "rev-parse", "HEAD")
        _git(repo, "checkout", "-b", "other", "main")
        _commit(repo, "other-extra")
        _git(repo, "cherry-pick", picked)
        _git(repo, "checkout", "main")
        return picked

    def test_a_merge_commit_in_the_head_range_is_still_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._picked(repo, wt)
        _git(repo, "branch", "m1", "main")
        _git(repo, "checkout", "m1")
        _commit(repo, "m1")
        _git(repo, "checkout", "main")
        _git(wt, "merge", "--no-ff", "-m", "merge m1", "m1")
        rule, _reason = _deny(handler, f"git worktree remove -f {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE

    def test_clearing_a_worktree_head_does_not_clear_a_branch_delete_of_the_same_tip(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        picked = self._picked(repo, wt)
        _git(repo, "branch", "foo", picked)
        rule, reason = _deny(handler, f"git worktree remove {wt} && git branch -D foo", repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "`foo`" in reason


class TestWorktreeHeadSavedByEquivalence:
    """A HEAD that is saved on the default (#832) holds nothing a removal would lose."""

    def _detached_clean_merge(self, repo: Path, wt: Path, *, land: tuple[str, ...]) -> None:
        """`wt` detached on a clean merge of commits `a` and `b`; `land` names the ones whose
        patch is then cherry-picked onto main (a different object each, main moves first)."""
        picks: dict[str, str] = {}
        for name in ("a", "b"):
            _git(wt, "checkout", "--detach", "main")
            _commit(wt, f"merge-{name}")
            picks[name] = _git(wt, "rev-parse", "HEAD")
        _git(wt, "checkout", "--detach", picks["a"])
        _git(wt, "merge", "--no-ff", "-m", "clean merge", picks["b"])
        _commit(repo, "main-moves-first")
        for name in land:
            _git(repo, "cherry-pick", picks[name])

    def test_a_clean_merge_of_two_landed_parents_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_clean_merge(repo, wt, land=("a", "b"))
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_a_clean_merge_with_a_parent_not_landed_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_clean_merge(repo, wt, land=("a",))
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason

    def _detached_chain(self, repo: Path, wt: Path) -> tuple[str, str]:
        """`wt` detached on `tip` over `under`: two commits no ref holds."""
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "under")
        under = _git(wt, "rev-parse", "HEAD")
        _commit(wt, "tip")
        return under, _git(wt, "rev-parse", "HEAD")

    def _land(self, repo: Path, *commits: str) -> None:
        _git(repo, "commit", "--allow-empty", "-m", "main-moves-first")
        for commit in commits:
            _git(repo, "cherry-pick", commit)

    @pytest.mark.parametrize("flags", ["", "-f"])
    def test_a_landed_tip_over_an_unlanded_parent_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, flags: str
    ) -> None:
        _under, tip = self._detached_chain(repo, wt)
        self._land(repo, tip)
        rule, reason = _deny(handler, f"git worktree remove {flags} {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason

    def test_a_whole_chain_that_landed_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        under, tip = self._detached_chain(repo, wt)
        self._land(repo, under, tip)
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_a_merge_whose_parent_has_an_unlanded_ancestor_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "ancestor")
        ancestor = _git(wt, "rev-parse", "HEAD")
        _commit(wt, "left")
        left = _git(wt, "rev-parse", "HEAD")
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "right")
        right = _git(wt, "rev-parse", "HEAD")
        _git(wt, "checkout", "--detach", left)
        _git(wt, "merge", "--no-ff", "-m", "clean merge", right)
        self._land(repo, left, right)
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason
        self._land(repo, ancestor)
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_a_landing_commit_only_a_stale_tracking_ref_holds_saves_nothing(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        origin = repo.parent / "origin.git"
        _git(repo, "init", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "fetch", "-q", "origin")
        _git(wt, "checkout", "--detach", "main")
        _commit(wt, "pick")
        picked = _git(wt, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "-b", "scratch", "main")
        _commit(repo, "scratch-extra")
        _git(repo, "cherry-pick", picked)
        landed = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "branch", "-D", "scratch")
        # The remote's main is still the base: a pruning fetch drops what this ref holds.
        _git(repo, "update-ref", "refs/remotes/origin/main", landed)
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason
        _git(repo, "push", "-q", "origin", f"{landed}:refs/heads/main", "--force")
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def _detached_landed_chain(self, repo: Path, wt: Path, length: int) -> None:
        """`wt` detached on `length` commits no ref holds, each one's patch then landed on main."""
        base = _git(wt, "rev-parse", "main")
        _git(wt, "checkout", "--detach", "main")
        for index in range(length):
            _commit(wt, f"chain-{index}")
        tip = _git(wt, "rev-parse", "HEAD")
        _git(repo, "commit", "--allow-empty", "-m", "main-moves-first")
        _git(repo, "cherry-pick", f"{base}..{tip}")

    def test_a_fully_landed_chain_at_the_comparison_cap_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_landed_chain(repo, wt, PATCH_COMPARISONS)
        assert _allowed(handler, f"git worktree remove {wt}", repo)

    def test_a_fully_landed_chain_over_the_comparison_cap_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        self._detached_landed_chain(repo, wt, PATCH_COMPARISONS + 1)
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason

    def test_an_unheld_chain_git_cannot_read_is_denied(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        under, tip = self._detached_chain(repo, wt)
        self._land(repo, under, tip)
        assert _allowed(handler, f"git worktree remove {wt}", repo)

        def unreadable(*_args: object, **_kwargs: object) -> list[str]:
            raise ContainmentUnknown("rev-list failed")

        monkeypatch.setattr(destructive_git, "unreached_commits", unreadable)
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "would lose" in reason


class TestWorktreeRemoveIgnoredContent:
    def test_unforced_removal_with_scratch_notes_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "plan.md").write_text("notes")
        rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "untracked/scratch/" in reason
        assert BRANCH_LIMIT_PRINCIPLE in reason

    def test_deny_says_to_delete_ignored_content_in_a_separate_command(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "plan.md").write_text("notes")
        _rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert "in a separate command first" in reason
        assert "judged before any of it runs" in reason
        assert "untracked/scratch/" in reason

    def test_chained_rm_of_the_blocking_path_is_still_denied_and_said_so(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "plan.md").write_text("notes")
        command = f"rm -rf {wt}/untracked/scratch && git worktree remove {wt}"
        rule, reason = _deny(handler, command, repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "chained delete is not counted" in reason
        assert "in a separate command first" in reason

    def test_an_unresolvable_user_home_word_does_not_replace_the_guidance(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "plan.md").write_text("notes")
        command = f"rm -rf ~nosuchuserxyz/x && git worktree remove {wt}"
        rule, reason = _deny(handler, command, repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "untracked/scratch/" in reason
        assert "in a separate command first" in reason

    def test_dirty_files_get_no_delete_advice(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "notes.txt").write_text("work")
        _rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert "separate command" not in reason

    def test_regenerable_ignored_content_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "untracked" / "qa").mkdir(parents=True)
        (wt / "untracked" / "qa" / "report.json").write_text("{}")
        assert _allowed(handler, f"git worktree remove {wt}", repo)
        assert _allowed(handler, f"git worktree remove --force {wt}", repo)

    def test_more_than_ten_blockers_are_previewed_with_a_count(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        for index in range(13):
            (wt / f"stray{index:02d}.txt").write_text("x")
        _rule, reason = _deny(handler, f"git worktree remove {wt}", repo)
        assert "and 3 more" in reason
        assert "13 path" in reason


class TestSubstitutionIsNotTrusted:
    """A substitution can run a delete the reading misses, so the deny stays (Plan 00478 row 2).

    The deny names a positively recognised danger (a forced delete or worktree removal
    that may hide another), not a guard that failed to decide, so it is not warn-only.
    """

    @pytest.mark.parametrize(
        "command",
        [
            "git branch -D inner $(echo x)",
            "git branch -D inner `echo x`",
            "git branch -D inner <(echo x)",
            "git update-ref -d refs/heads/inner $(echo x)",
        ],
    )
    def test_a_forced_branch_delete_with_a_substitution_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, command: str
    ) -> None:
        rule, reason = _deny(handler, command, repo)
        assert rule == RuleID.GIT_BRANCH_FORCE_DELETE
        assert "substitution" in reason

    @pytest.mark.parametrize(
        "command",
        ["git worktree remove --force {wt} $(echo x)", "git worktree remove {wt} `echo x`"],
    )
    def test_a_worktree_removal_with_a_substitution_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
    ) -> None:
        rule, reason = _deny(handler, command.format(wt=wt), repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
        assert "substitution" in reason


class TestRuleRegistration:
    def test_rule_is_listed_with_guidance(self, handler: DestructiveGitHandler) -> None:
        rule = next(r for r in handler.get_rules() if r.rule_id == RuleID.GIT_WORKTREE_REMOVE_FORCE)
        assert "worktree remove" in rule.blocked
        assert "regenerable" in rule.verbose

    def test_acceptance_test_covers_the_rule(self, handler: DestructiveGitHandler) -> None:
        titles = [t.title.lower() for t in handler.get_acceptance_tests()]
        assert any("worktree remove" in title for title in titles)
