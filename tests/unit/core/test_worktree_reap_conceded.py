"""#696: worktree-reap honours a recorded no-value removal whose judged tip covers HEAD.

Third field case: a detached worktree whose commits only its own HEAD and reflog held was
kept as unmerged, though a local branch at that exact tip had already been removed by the
no-value vote with the defender conceding. The reap now shares that record (the
branch-removal ledger) with the verdict route:

- HEAD must equal the judged tip or be an ancestor of it; a HEAD with a commit beyond
  the judged tip is never covered;
- a worktree on a branch counts only a removal of that same branch;
- a detached worktree counts any removal, by its tip alone;
- the reflog commits and the last check before the removal are held to the same rule.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import scratch_worktree_release
from claude_code_hooks_daemon.core.conceded_removals import CONCEDED_TIER, conceded_removal_fn
from claude_code_hooks_daemon.core.merged_worktree_disposal import default_merged_proof
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    ReapOutcome,
    WorktreeState,
    collect_worktree_states,
    reap_refusal_reason,
    reap_worktree,
)

_OLD_ENOUGH = float(MINIMUM_AGE_SECONDS + 1)
_IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")


def _git(cwd: Path, *argv: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *argv], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(worktree: Path, text: str) -> str:
    (worktree / "f").write_text(text, encoding="utf-8")
    _git(worktree, "commit", "-qam", text)
    return _git(worktree, "rev-parse", "HEAD")


def _record_removal(repo: Path, branch: str, tip: str) -> None:
    """Append the ledger line the no-value route writes when it removes ``branch``."""
    ledger = repo / BranchesConfig().reject.ledger_path
    ledger.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "schema": 1,
        "branch": branch,
        "tip": tip,
        "default_sha": "0" * 40,
        "verdict_ids": [f"v-{branch}-{tip[:8]}"],
        "reviewer_agent_ids": ["a1"],
        "reviewer_models": ["opus"],
        "reply_sha256s": ["0" * 64],
        "reasons": "superseded on main",
        "removed_at": 1.0,
    }
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(".claude/\nuntracked/\n", encoding="utf-8")
    (root / "f").write_text("base\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    return root


def _detached(repo: Path) -> tuple[Path, str, str]:
    """A detached worktree with two commits no ref holds; returns it, first and second."""
    worktree = repo / "untracked" / "worktrees" / "wt"
    _git(repo, "worktree", "add", "-q", "--detach", str(worktree), "main")
    first = _commit(worktree, "one")
    second = _commit(worktree, "two")
    return worktree, first, second


def _state(repo: Path, *, conceded: bool = True) -> WorktreeState:
    states = collect_worktree_states(
        repo,
        "main",
        process_cwds_fn=dict,
        age_fn=lambda _path: _OLD_ENOUGH,
        conceded_fn=conceded_removal_fn(repo, BranchesConfig()) if conceded else None,
    )
    (state,) = [state for state in states if state.path.name == "wt"]
    return state


def _reap(repo: Path, state: WorktreeState) -> ReapOutcome:
    return reap_worktree(
        repo,
        state,
        blockers_fn=lambda _path: (),
        live_heads_fn=lambda _remote: {},
        branches=BranchesConfig(),
        conceded_fn=conceded_removal_fn(repo, BranchesConfig()),
    )


class TestADetachedWorktreeCountsByTip:
    def test_head_at_the_judged_tip_is_reaped(self, repo: Path) -> None:
        worktree, _first, second = _detached(repo)
        _record_removal(repo, "feat", second)

        state = _state(repo)

        assert state.landed is not None
        assert state.landed.tier == CONCEDED_TIER
        assert reap_refusal_reason(state) is None
        outcome = _reap(repo, state)
        assert outcome.removed is True, outcome.detail
        assert not worktree.exists()

    def test_head_an_ancestor_of_the_judged_tip_is_reaped(self, repo: Path) -> None:
        worktree, first, second = _detached(repo)
        _git(worktree, "checkout", "-q", "--detach", first)
        _record_removal(repo, "feat", second)

        state = _state(repo)

        assert reap_refusal_reason(state) is None
        assert _reap(repo, state).removed is True

    def test_head_with_a_commit_beyond_the_judged_tip_is_kept(self, repo: Path) -> None:
        worktree, first, _second = _detached(repo)
        _record_removal(repo, "feat", first)

        state = _state(repo)

        assert reap_refusal_reason(state) is not None
        outcome = _reap(repo, state)
        assert outcome.removed is False
        assert worktree.exists()

    def test_without_the_ledger_proof_it_is_kept_as_before(self, repo: Path) -> None:
        _worktree, _first, second = _detached(repo)
        _record_removal(repo, "feat", second)

        assert reap_refusal_reason(_state(repo, conceded=False)) is not None


class TestTheReflogIsHeldToTheSameRule:
    def test_a_reflog_commit_the_judged_tip_covers_does_not_keep_it(self, repo: Path) -> None:
        worktree, _first, second = _detached(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")
        _record_removal(repo, "feat", second)

        state = _state(repo)

        assert reap_refusal_reason(state) is None
        assert _reap(repo, state).removed is True

    def test_a_reflog_commit_beyond_the_judged_tip_keeps_it(self, repo: Path) -> None:
        worktree, first, _second = _detached(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")
        _record_removal(repo, "feat", first)

        state = _state(repo)

        assert reap_refusal_reason(state) is not None
        assert _reap(repo, state).removed is False
        assert worktree.exists()


def _reflog_landed_beyond_the_judged_tip(repo: Path) -> tuple[Path, str]:
    """A reflog holding ``first`` then ``second``; ``second``'s patch alone is on main.

    Returns the worktree and ``first``. Neither proof covers both commits on its own:
    the patch check saves only ``second``, and a removal judged at ``first`` covers only
    ``first``.
    """
    worktree = repo / "untracked" / "worktrees" / "wt"
    _git(repo, "worktree", "add", "-q", "--detach", str(worktree), "main")
    for name in ("a", "b"):
        (worktree / name).write_text(f"{name}\n", encoding="utf-8")
        _git(worktree, "add", name)
        _git(worktree, "commit", "-qm", name)
    first = _git(worktree, "rev-parse", "HEAD~1")
    second = _git(worktree, "rev-parse", "HEAD")
    _git(worktree, "checkout", "-q", "--detach", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
    _git(repo, "cherry-pick", second)
    return worktree, first


class TestThePatchCheckAndTheConcededRemovalCombine:
    """#821 meets #696: each proof clears the commits it covers, together all of them."""

    def test_a_landed_patch_and_a_conceded_removal_reap_the_worktree(self, repo: Path) -> None:
        worktree, first = _reflog_landed_beyond_the_judged_tip(repo)
        _record_removal(repo, "feat", first)

        state = _state(repo)

        assert state.reflog_unheld == ""
        assert reap_refusal_reason(state) is None
        outcome = _reap(repo, state)
        assert outcome.removed is True, outcome.detail
        assert not worktree.exists()

    def test_a_comparison_that_fails_at_the_last_check_keeps_it_and_says_so(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worktree, first = _reflog_landed_beyond_the_judged_tip(repo)
        _record_removal(repo, "feat", first)
        state = _state(repo)
        monkeypatch.setattr(scratch_worktree_release, "unlanded_commits", lambda *_a, **_k: None)

        outcome = _reap(repo, state)

        assert outcome.removed is False
        assert "could not be compared with the landing targets" in outcome.detail
        assert worktree.exists()

    def test_a_patch_comparison_that_fails_keeps_it(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worktree, first = _reflog_landed_beyond_the_judged_tip(repo)
        _record_removal(repo, "feat", first)
        monkeypatch.setattr(scratch_worktree_release, "unlanded_commits", lambda *_a, **_k: None)

        state = _state(repo)

        assert state.reflog_unheld is None
        reason = reap_refusal_reason(state)
        assert reason is not None
        assert "HEAD reflog could not be read" in reason
        assert _reap(repo, state).removed is False
        assert worktree.exists()


class TestABranchWorktreeCountsOnlyItsOwnBranch:
    def _on_branch(self, repo: Path) -> tuple[Path, str]:
        worktree = repo / "untracked" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "feat", str(worktree), "main")
        return worktree, _commit(worktree, "work")

    def test_a_removal_of_the_same_branch_reaps_the_worktree_and_keeps_the_branch(
        self, repo: Path
    ) -> None:
        _worktree, tip = self._on_branch(repo)
        _record_removal(repo, "feat", tip)

        state = _state(repo)

        assert reap_refusal_reason(state) is None
        outcome = _reap(repo, state)
        assert outcome.removed is True, outcome.detail
        assert outcome.branch_removed is False
        assert _git(repo, "rev-parse", "refs/heads/feat") == tip

    def test_a_verdict_on_another_branch_at_the_same_tip_never_counts(self, repo: Path) -> None:
        worktree, tip = self._on_branch(repo)
        _record_removal(repo, "other", tip)

        state = _state(repo)

        assert reap_refusal_reason(state) is not None
        assert _reap(repo, state).removed is False
        assert worktree.exists()

    def test_a_commit_beyond_the_branchs_judged_tip_is_kept(self, repo: Path) -> None:
        worktree, tip = self._on_branch(repo)
        _record_removal(repo, "feat", tip)
        _commit(worktree, "more")

        assert reap_refusal_reason(_state(repo)) is not None


class TestTheLeftoverDisposalProofIsTheSame:
    """The merged-worktree disposal proof accepts the same record, on the same rule."""

    def _prove(self, worktree: Path) -> str | None:
        return default_merged_proof(BranchesConfig(), "main")(worktree)

    def test_a_detached_head_at_the_judged_tip_is_proven(self, repo: Path) -> None:
        worktree, _first, second = _detached(repo)
        _record_removal(repo, "feat", second)

        assert self._prove(worktree) is None

    def test_a_detached_head_beyond_the_judged_tip_is_not(self, repo: Path) -> None:
        worktree, first, _second = _detached(repo)
        _record_removal(repo, "feat", first)

        assert self._prove(worktree) is not None

    def test_a_branch_worktree_counts_only_its_own_branch(self, repo: Path) -> None:
        worktree = repo / "untracked" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "feat", str(worktree), "main")
        tip = _commit(worktree, "work")
        _record_removal(repo, "other", tip)
        assert self._prove(worktree) is not None

        _record_removal(repo, "feat", tip)
        assert self._prove(worktree) is None

    def test_a_worktree_on_the_default_is_never_proven(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "HEAD")
        _record_removal(repo, "main", tip)

        assert self._prove(repo) is not None
