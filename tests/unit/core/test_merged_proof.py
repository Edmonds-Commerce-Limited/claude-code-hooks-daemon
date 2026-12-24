"""The merged-work proofs and the live-process refusal, in their own module (Plan 00665).

They were the surviving, non-disposal half of the removed merged-worktree leftovers code:
the branch cleanup, park, idle-worktree and ``worktree-reap`` paths still need to prove a
worktree's HEAD is finished work and that no live process works inside it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.merged_proof import (
    default_merged_commit_proof,
    default_merged_proof,
    live_refusal,
)

WORKTREE = Path("/tmp/wt")
SHA = "a" * 40
TIP = "b" * 40


def _git(answers: dict[tuple[str, ...], tuple[int, str]]) -> Any:
    """A run_fn answering each git subcommand tuple from ``answers``; unknown ones fail."""

    def run(_repo: Path, *args: str, **_kw: Any) -> Any:
        code, out = answers.get(args, (128, ""))
        return SimpleNamespace(returncode=code, stdout=out, stderr="")

    return run


def _config() -> BranchesConfig:
    return BranchesConfig()


def _ancestor(code: int) -> dict[tuple[str, ...], tuple[int, str]]:
    return {
        ("merge-base", "--is-ancestor", SHA, "refs/remotes/origin/main"): (code, ""),
        ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/main"): (0, TIP + "\n"),
    }


class TestCommitProof:
    def test_a_merged_commit_on_the_live_default_is_proven(self) -> None:
        prove = default_merged_commit_proof(
            _config(), "main", run_fn=_git(_ancestor(0)), live_fn=lambda _p, _r: {"main": TIP}
        )

        assert prove(WORKTREE, SHA) is None

    def test_an_unmerged_commit_is_not_proven(self) -> None:
        prove = default_merged_commit_proof(
            _config(), "main", run_fn=_git(_ancestor(1)), live_fn=lambda _p, _r: {"main": TIP}
        )

        assert "is not merged into refs/remotes/origin/main" in (prove(WORKTREE, SHA) or "")

    def test_an_unreadable_remote_is_not_proven(self) -> None:
        prove = default_merged_commit_proof(
            _config(), "main", run_fn=_git(_ancestor(0)), live_fn=lambda _p, _r: None
        )

        assert "could not be read live" in (prove(WORKTREE, SHA) or "")

    def test_a_stale_tracking_ref_is_not_proven(self) -> None:
        prove = default_merged_commit_proof(
            _config(), "main", run_fn=_git(_ancestor(0)), live_fn=lambda _p, _r: {"main": "c" * 40}
        )

        assert "is not the live main" in (prove(WORKTREE, SHA) or "")


class TestWorktreeProof:
    def test_a_worktree_on_the_default_is_never_proven(self) -> None:
        run = _git({("symbolic-ref", "--quiet", "--short", "HEAD"): (0, "main\n")})

        prove = default_merged_proof(_config(), "main", run_fn=run, ledger_fn=lambda _p, _b: None)

        assert prove(WORKTREE) == "its branch main is the default"

    def test_a_failing_symbolic_ref_says_the_branch_is_unknown(self) -> None:
        run = _git({("symbolic-ref", "--quiet", "--short", "HEAD"): (128, "")})

        prove = default_merged_proof(_config(), "main", run_fn=run, ledger_fn=lambda _p, _b: None)

        assert prove(WORKTREE) == "git could not say which branch its HEAD is on"

    def test_a_detached_merged_head_is_proven(self) -> None:
        answers = _ancestor(0)
        answers[("symbolic-ref", "--quiet", "--short", "HEAD")] = (1, "")
        answers[("rev-parse", "--verify", "--quiet", "HEAD")] = (0, SHA + "\n")

        prove = default_merged_proof(
            _config(),
            "main",
            run_fn=_git(answers),
            live_fn=lambda _p, _r: {"main": TIP},
            ledger_fn=lambda _p, _b: None,
        )

        assert prove(WORKTREE) is None


class TestLiveRefusal:
    def test_an_unreadable_process_table_is_live(self) -> None:
        assert "liveness unknown" in (live_refusal(WORKTREE, lambda: {}) or "")

    def test_a_process_inside_the_worktree_is_named(self) -> None:
        said = live_refusal(WORKTREE, lambda: {4242: WORKTREE / "src"})

        assert said is not None
        assert "4242" in said

    def test_a_process_elsewhere_does_not_refuse(self) -> None:
        assert live_refusal(WORKTREE, lambda: {7: Path("/elsewhere")}) is None
