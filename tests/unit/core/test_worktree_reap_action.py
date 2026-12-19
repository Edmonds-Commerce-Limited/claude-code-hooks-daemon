"""Removing a worktree, with git as the second and third safety net.

The predicate decides; git is asked to disagree. `git worktree remove` without
`--force` refuses a dirty worktree, and `git branch -d` (never `-D`) refuses an
unmerged branch — so if `is_reapable` were ever wrong, two independent checks
still stand between it and lost work. That layering is the point: a reap path
whose only safety is the predicate has one bug between it and a deletion
(Plan 00349).

Task 2.3's other half is here too: removing a worktree and leaving its branch
behind only moves the clutter from `git worktree list` to `git branch`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import worktree_reaping
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    ReapOutcome,
    RunGit,
    WorktreeState,
)
from claude_code_hooks_daemon.core.worktree_reaping import reap_worktree as _reap_worktree
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT
from tests.support.git_fixtures import git_setup_timeout

_Completed = subprocess.CompletedProcess[str]


@pytest.fixture(autouse=True)
def _no_other_holder(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests drive a fake git on a path that is no repository.

    The held-branch check reads the real git dir, so it is stubbed to "nobody holds
    it" here; its real behaviour is tested against real repositories in
    ``test_branch_sweep_checked_out_survives.py``.
    """
    monkeypatch.setattr(worktree_reaping, "checked_out_refusal", lambda _repo, _name, **_: None)
    # Likewise the per-worktree record check, which needs a real registration; its real
    # behaviour is tested in ``test_idle_agent_worktrees.py`` and below.
    monkeypatch.setattr(worktree_reaping, "unique_commit_reason", lambda *_a, **_k: None)


def test_a_commit_held_only_by_the_worktrees_own_record_keeps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        worktree_reaping, "unique_commit_reason", lambda *_a, **_k: "a commit is unique"
    )
    git = _FakeGit()
    outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
    assert not outcome.removed
    assert outcome.blocked
    assert not any(call[:2] == ("worktree", "remove") for call in git.calls)


def _no_blockers(_path: Path) -> Sequence[str]:
    return ()


def reap_worktree(
    repo_root: Path,
    state: WorktreeState,
    *,
    run_fn: RunGit,
    dry_run: bool = False,
    blockers_fn: Callable[[Path], Sequence[str]] = _no_blockers,
) -> ReapOutcome:
    """The real function, with a tree that has no blockers unless a test says so.

    The branch delete seam is answered by the fake git's ``branch -d`` here; the real
    decision is tested against real repositories in ``test_worktree_reap_branch_decision.py``.
    """

    def delete_via_fake(repo: Path, branch: str) -> str | None:
        done = run_fn(
            repo,
            "branch",
            "-d",
            branch,
            timeout=git_setup_timeout(),
        )
        return None if done.returncode == 0 else done.stderr.strip()

    return _reap_worktree(
        repo_root,
        state,
        run_fn=run_fn,
        dry_run=dry_run,
        blockers_fn=blockers_fn,
        delete_branch_fn=delete_via_fake,
    )


#: Comfortably clear of Plan 00372's recency window, so `_clean_state()` stays
#: reapable purely on the axes this file's tests actually exercise.
_OLD_ENOUGH_SECONDS = MINIMUM_AGE_SECONDS + 1


def _ok(stdout: str = "") -> _Completed:
    return subprocess.CompletedProcess([], 0, stdout, "")


def _fail(stderr: str) -> _Completed:
    return subprocess.CompletedProcess([], 1, "", stderr)


def _clean_state(
    name: str = "agent-aaa-111",
    *,
    path: Path | None = None,
    branch: str | None = "agent-aaa-111",
) -> WorktreeState:
    return WorktreeState(
        name=name,
        path=path if path is not None else Path(f"/repo/.claude/worktrees/{name}"),
        branch=branch,
        uncommitted_paths=(),
        commits_ahead_of_base=0,
        unlanded_patches=0,
        live_process_pids=(),
        age_seconds=_OLD_ENOUGH_SECONDS,
    )


def _dirty_state(name: str = "agent-bbb-222") -> WorktreeState:
    return WorktreeState(
        name=name,
        path=Path(f"/repo/.claude/worktrees/{name}"),
        branch=name,
        uncommitted_paths=("x.py",),
        commits_ahead_of_base=3,
        unlanded_patches=1,
        live_process_pids=(),
        age_seconds=_OLD_ENOUGH_SECONDS,
    )


class _FakeGit:
    def __init__(
        self,
        remove: _Completed | None = None,
        branch: _Completed | None = None,
        listing: str = "worktree /repo\nHEAD abc\nbranch refs/heads/main\n",
    ) -> None:
        self.remove = remove if remove is not None else _ok()
        self.branch = branch if branch is not None else _ok()
        self.listing = listing
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, cwd: Path, *args: str, **_: object) -> _Completed:
        # An automatic removal leads with a `-c <setting>` pair; the fake reads the subcommand.
        args = args[2:] if args[:1] == ("-c",) else args
        self.calls.append(args)
        if args[:2] == ("worktree", "list"):
            return _ok(self.listing)  # read only to decide whether a prune is safe
        if args[0] == "rev-parse":
            return _ok("/repo/.git\n")
        if args[0] == "worktree":
            return self.remove
        if args[0] == "branch":
            return self.branch
        raise AssertionError(f"unexpected git call: {args}")


class TestAWorktreeThePredicateRefusedIsNeverTouched:
    def test_no_git_command_runs_at_all(self) -> None:
        git = _FakeGit()
        reap_worktree(Path("/repo"), _dirty_state(), run_fn=git)
        assert git.calls == []

    def test_the_outcome_carries_the_refusal_reason(self) -> None:
        outcome = reap_worktree(Path("/repo"), _dirty_state(), run_fn=_FakeGit())
        assert not outcome.removed
        assert "not safe to reap" in outcome.detail


class TestTheHappyPath:
    def test_the_worktree_and_then_the_branch_are_removed(self) -> None:
        git = _FakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert outcome.removed
        assert git.calls[0][:2] == ("worktree", "remove")
        assert git.calls[1][0] == "branch"

    def test_removal_is_never_forced(self) -> None:
        """`--force` would delete a dirty worktree the predicate mis-cleared."""
        git = _FakeGit()
        reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert not any("--force" in call or "-f" in call for call in git.calls)

    def test_the_branch_delete_is_lowercase_d(self) -> None:
        """`-D` force-deletes an unmerged branch, and is a blocked operation."""
        git = _FakeGit()
        reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        branch_call = next(call for call in git.calls if call[0] == "branch")
        assert "-d" in branch_call
        assert "-D" not in branch_call


class TestWhatIsAddressed:
    """The path and the branch both come from the listing, never from the name."""

    def test_the_removal_names_the_path_the_state_carries(self) -> None:
        git = _FakeGit()
        state = _clean_state(path=Path("/repo/untracked/worktrees/agent-aaa-111"))
        reap_worktree(Path("/repo"), state, run_fn=git)
        assert git.calls[0][2] == "/repo/untracked/worktrees/agent-aaa-111"

    def test_the_branch_delete_names_the_attached_branch_not_the_directory(self) -> None:
        git = _FakeGit()
        reap_worktree(Path("/repo"), _clean_state(branch="feature/other"), run_fn=git)
        branch_call = next(call for call in git.calls if call[0] == "branch")
        assert branch_call[-1] == "feature/other"

    def test_the_branch_is_addressed_by_its_bare_name_not_a_qualified_ref(self) -> None:
        """`git branch -d` resolves only inside `refs/heads/` and REJECTS a
        `refs/heads/<name>`-qualified argument outright (Plan 00372, verified
        live) -- unlike `rev-parse`/`cherry`/`merge-base`, which is what
        `branch_ref()`'s tag-ambiguity rationale (Plan 00254) actually covers.
        """
        git = _FakeGit()
        reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        branch_call = next(call for call in git.calls if call[0] == "branch")
        assert branch_call[-1] == "agent-aaa-111"


class TestTheBranchDeleteAgainstRealGitSemantics:
    """`_FakeGit` above always answers "success" no matter the argv, which is
    exactly why it never caught this: it modelled the call succeeding, not
    the argv real git accepts. `_RealisticFakeGit` mimics the one constraint
    that matters here, confirmed against a real git binary before writing
    this test: `git branch -d refs/heads/<name>` fails with "not found",
    while `git branch -d <name>` succeeds.
    """

    class _RealisticFakeGit:
        def __init__(self) -> None:
            self.calls: list[tuple[str, ...]] = []

        def __call__(self, cwd: Path, *args: str, **_: object) -> _Completed:
            args = args[2:] if args[:1] == ("-c",) else args
            self.calls.append(args)
            if args[0] == "worktree":
                return _ok()
            if args[0] == "branch":
                target = args[-1]
                if target.startswith("refs/heads/"):
                    return _fail(f"error: branch '{target}' not found.")
                return _ok()
            raise AssertionError(f"unexpected git call: {args}")

    def test_the_live_incident_is_fixed(self) -> None:
        """Exact live observation this reproduces: `REAPED removed ..., but
        git kept the branch worktree-plan-00367: error: branch
        'refs/heads/worktree-plan-00367' not found.` -- self-contradicting,
        since "kept" and "not found" cannot both be true, and the delete
        never had a chance to succeed because it was never asked correctly.
        """
        git = self._RealisticFakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert outcome.removed
        assert outcome.branch_removed
        assert (
            outcome.detail
            == "removed /repo/.claude/worktrees/agent-aaa-111 and its branch agent-aaa-111"
        )

    def test_the_failure_message_never_contradicts_itself(self) -> None:
        git = self._RealisticFakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert "not found" not in outcome.detail
        assert "kept" not in outcome.detail

    def test_a_worktree_with_no_branch_gets_no_branch_delete(self) -> None:
        """Deleting by directory name could hit an unrelated same-named branch."""
        git = _FakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(branch=None), run_fn=git)
        assert outcome.removed
        assert not outcome.branch_removed
        assert not any(call[0] == "branch" for call in git.calls)
        assert "no branch" in outcome.detail


class TestGitOverrulingThePredicate:
    def test_a_refused_removal_is_reported_not_retried_with_force(self) -> None:
        git = _FakeGit(remove=_fail("contains modified or untracked files"))
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert not outcome.removed
        assert "modified or untracked" in outcome.detail
        assert len(git.calls) == 1, "it must not go on to touch the branch"

    def test_a_refused_branch_delete_still_counts_the_worktree_as_removed(self) -> None:
        """The expensive part succeeded; the leftover branch is reported."""
        git = _FakeGit(branch=_fail("not fully merged"))
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert outcome.removed
        assert not outcome.branch_removed
        assert "not fully merged" in outcome.detail


class _TimeoutRecordingGit:
    """Records the ``timeout`` each git call was given, keyed by subcommand."""

    def __init__(self, remove: _Completed | None = None) -> None:
        self.remove = remove if remove is not None else _ok()
        self.timeouts: dict[str, object] = {}

    def __call__(self, cwd: Path, *args: str, **kwargs: object) -> _Completed:
        args = args[2:] if args[:1] == ("-c",) else args
        self.timeouts[args[0]] = kwargs.get("timeout", "default")
        return self.remove if args[0] == "worktree" else _ok()


class TestRemovingATreeIsNotAMetadataQuery:
    """N464: `worktree remove` deletes the whole tree, venv included."""

    def test_the_removal_is_given_a_timeout_sized_for_deleting_a_tree(self) -> None:
        git = _TimeoutRecordingGit()
        reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        budget = git.timeouts["worktree"]
        assert isinstance(budget, float)
        assert Timeout.GIT_WORKTREE_REMOVE <= budget <= Timeout.GIT_WORKTREE_REMOVE_MAX
        assert Timeout.GIT_WORKTREE_REMOVE > Timeout.GIT_CONTEXT

    def test_a_timed_out_removal_says_it_was_interrupted_and_may_be_partial(self) -> None:
        git = _FakeGit(
            remove=subprocess.CompletedProcess(
                [], GIT_TIMED_OUT, "", "Command '['git']' timed out after 300 seconds"
            )
        )
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert not outcome.removed
        assert "interrupted" in outcome.detail
        assert "partial" in outcome.detail
        assert not [
            call for call in git.calls if call[0] == "branch"
        ], "it must not touch the branch"

    def test_a_timed_out_removal_names_the_recovery(self) -> None:
        git = _FakeGit(remove=subprocess.CompletedProcess([], GIT_TIMED_OUT, "", "timed out"))
        outcome = reap_worktree(Path("/repo"), _clean_state(branch="wip/x"), run_fn=git)
        assert "git worktree prune" in outcome.detail
        assert "delete-branch wip/x" in outcome.detail

    def test_a_timed_out_removal_of_a_detached_worktree_names_no_branch_delete(self) -> None:
        git = _FakeGit(remove=subprocess.CompletedProcess([], GIT_TIMED_OUT, "", "timed out"))
        outcome = reap_worktree(Path("/repo"), _clean_state(branch=None), run_fn=git)
        assert "git worktree prune" in outcome.detail
        assert "delete-branch" not in outcome.detail

    def test_the_recovery_is_no_bare_prune_while_another_sides_record_exists(self) -> None:
        listing = (
            "worktree /repo\nHEAD abc\nbranch refs/heads/main\n\n"
            "worktree /nonexistent-host/repo/wts/far\nHEAD def\nbranch refs/heads/far\n"
        )
        git = _FakeGit(
            remove=subprocess.CompletedProcess([], GIT_TIMED_OUT, "", "timed out"),
            listing=listing,
        )
        outcome = reap_worktree(Path("/repo"), _clean_state(branch="wip/x"), run_fn=git)
        assert "no bare git worktree prune" in outcome.detail
        assert "judge it from the other side" in outcome.detail
        assert "delete-branch wip/x" in outcome.detail

    def test_an_ordinary_refusal_is_not_described_as_an_interruption(self) -> None:
        git = _FakeGit(remove=_fail("contains modified or untracked files"))
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert "interrupted" not in outcome.detail


class TestTheDryRun:
    def test_a_dry_run_runs_no_git_command(self) -> None:
        git = _FakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git, dry_run=True)
        assert git.calls == []
        assert not outcome.removed
        assert "would remove" in outcome.detail.lower()

    def test_a_dry_run_names_the_real_path_and_branch(self) -> None:
        outcome = reap_worktree(
            Path("/repo"),
            _clean_state(path=Path("/repo/untracked/worktrees/agent-aaa-111"), branch="wip/x"),
            run_fn=_FakeGit(),
            dry_run=True,
        )
        assert "/repo/untracked/worktrees/agent-aaa-111" in outcome.detail
        assert "wip/x" in outcome.detail

    def test_a_dry_run_of_a_refused_worktree_still_explains_the_refusal(self) -> None:
        outcome = reap_worktree(Path("/repo"), _dirty_state(), run_fn=_FakeGit(), dry_run=True)
        assert "not safe to reap" in outcome.detail


class TestTheBlockersAreReadAgainJustBeforeTheRemoval:
    """Plan 00627 finding 4: a file written after the caller's check is not deleted.

    A plain `git worktree remove` deletes ignored files, so git's own refusal
    does not cover a scratch file written between the caller's blockers check
    and the removal.
    """

    def test_a_blocker_found_at_the_last_moment_stops_the_removal(self) -> None:
        git = _FakeGit()
        outcome = reap_worktree(
            Path("/repo"),
            _clean_state(),
            run_fn=git,
            blockers_fn=lambda _path: ("untracked/scratch/late.md",),
        )
        assert not any(call[:2] == ("worktree", "remove") for call in git.calls)
        assert not outcome.removed
        assert outcome.blocked
        assert "untracked/scratch/late.md" in outcome.detail

    def test_no_blocker_lets_the_removal_run(self) -> None:
        git = _FakeGit()
        outcome = reap_worktree(Path("/repo"), _clean_state(), run_fn=git)
        assert outcome.removed
        assert not outcome.blocked

    def test_the_blockers_are_read_on_the_path_git_reported(self) -> None:
        record = _RecordingBlockers()
        state = _clean_state(path=Path("/repo/untracked/worktrees/agent-aaa-111"))
        reap_worktree(Path("/repo"), state, run_fn=_FakeGit(), blockers_fn=record)
        assert record.seen == [Path("/repo/untracked/worktrees/agent-aaa-111")]

    def test_a_predicate_refusal_reads_no_blockers(self) -> None:
        record = _RecordingBlockers()
        reap_worktree(Path("/repo"), _dirty_state(), run_fn=_FakeGit(), blockers_fn=record)
        assert record.seen == []

    def test_a_dry_run_reads_no_blockers(self) -> None:
        record = _RecordingBlockers()
        reap_worktree(
            Path("/repo"), _clean_state(), run_fn=_FakeGit(), dry_run=True, blockers_fn=record
        )
        assert record.seen == []


class _RecordingBlockers:
    """A blockers read that finds nothing and remembers each path it was asked about."""

    def __init__(self) -> None:
        self.seen: list[Path] = []

    def __call__(self, path: Path) -> Sequence[str]:
        self.seen.append(path)
        return ()
