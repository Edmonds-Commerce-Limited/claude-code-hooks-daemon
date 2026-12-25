"""What an empty-tree top must NOT cost (Plan 00666).

A: a branch an agent has just started (its only commit is ``--allow-empty``) or one the
active-wip ledger names must not be offered for deletion by the preflight fix lines, the
sweep or the delete decision, even though the empty commit no longer counts as work.
B: a park marker over REAL unmerged work still counts in the parked pool, the cap still
refuses at its limit and ``branch-park --clear`` still works.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_cleanup, branch_park
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_creation import creation_verdict, read_pools
from claude_code_hooks_daemon.core.branch_inventory import (
    BUDGET_REASON,
    BranchState,
    Pool,
    build_inventory,
)
from claude_code_hooks_daemon.core.branch_park import park_branch, read_park_record
from tests.support.git_fixtures import age_branch_reflog
from tests.unit.core.test_branch_pools import _config, _git, _unique, repo

__all__ = ["repo"]

_REFLOG_TIPS_GATE = "claude_code_hooks_daemon.core.branch_reflog.tips_may_be_empty"


def _publish_default(repo: Path) -> None:
    """Give the repository a bare origin holding ``main``, so the sweep can prove a deletion."""
    bare = repo.parent / "origin.git"
    if not bare.exists():
        _git(repo.parent, "init", "--bare", "-b", "main", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "--quiet", "origin", "main")
    _git(repo, "fetch", "--quiet", "origin")


def _start_with_an_empty_commit(repo: Path, name: str) -> None:
    _publish_default(repo)
    _git(repo, "checkout", "-q", "-b", name, "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", name)
    _git(repo, "checkout", "-q", "main")


def _sweep_offers(repo: Path, name: str) -> bool:
    report = branch_cleanup.clean_sweep(repo, _config(), dry_run=True)
    return any(f"delete the branch {name} " in command for command in report.commands)


def test_a_ledgered_empty_started_branch_is_not_offered_for_deletion(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    add_active_wip(repo, "fresh", "seat-a", "working in it", remote="origin")
    assert not _sweep_offers(repo, "fresh")
    assert "fresh" not in branch_cleanup.clean_sweep(repo, _config(), dry_run=False).deleted
    assert _git(repo, "rev-parse", "--verify", "refs/heads/fresh")


def _merged_pool(repo: Path) -> list[str]:
    return [w.name for w in read_pools(repo, _config()).groups[Pool.MERGED]]


def _preflight_verdict(repo: Path, *, fresh_age_hours: int | None) -> tuple[str, str]:
    """The creation verdict with one old merged branch and one empty-started ``fresh``."""
    _start_with_an_empty_commit(repo, "done")
    age_branch_reflog(repo, "done", hours=48)
    _start_with_an_empty_commit(repo, "fresh")
    if fresh_age_hours is not None:
        age_branch_reflog(repo, "fresh", hours=fresh_age_hours)
    verdict = creation_verdict(repo, _config(merged={"cap": 1}), "next", now=None)
    return verdict.decision, "\n".join(verdict.lines)


def test_a_young_branch_whose_only_commit_is_empty_is_not_offered(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    assert not _sweep_offers(repo, "fresh")
    assert "fresh" not in branch_cleanup.clean_sweep(repo, _config(), dry_run=False).deleted
    assert _git(repo, "rev-parse", "--verify", "refs/heads/fresh")
    assert "fresh" not in _merged_pool(repo)
    assert [w.name for w in read_pools(repo, _config()).groups[Pool.OPEN]] == ["fresh"]


def test_preflight_fix_lines_do_not_offer_a_young_empty_started_branch(repo: Path) -> None:
    decision, lines = _preflight_verdict(repo, fresh_age_hours=None)
    assert decision == "warn"
    assert "Merged branches: 1" in lines
    assert "fresh" not in lines


def test_preflight_offers_the_same_branch_past_the_grace_window(repo: Path) -> None:
    decision, lines = _preflight_verdict(repo, fresh_age_hours=48)
    assert decision == "warn"
    assert "Merged branches: 2" in lines
    assert "fresh" in lines


def test_the_same_empty_started_branch_past_the_grace_window_is_offered(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "stale")
    age_branch_reflog(repo, "stale", hours=48)
    assert _sweep_offers(repo, "stale")
    assert "stale" in _merged_pool(repo)


def test_a_young_branch_with_a_real_commit_stays_open(repo: Path) -> None:
    _unique(repo, "work")
    assert _merged_pool(repo) == []
    assert not _sweep_offers(repo, "work")
    assert [w.name for w in read_pools(repo, _config()).groups[Pool.OPEN]] == ["work"]


def test_a_park_marker_over_real_work_counts_in_the_parked_pool(repo: Path) -> None:
    _unique(repo, "work")
    park_branch(repo, "work", reason="waiting on review", remote="origin", push=False)
    groups = read_pools(repo, _config()).groups
    assert [w.name for w in groups[Pool.PARKED]] == ["work"]
    assert groups[Pool.MERGED] == []
    assert groups[Pool.OPEN] == []


def test_the_parked_cap_refuses_at_its_limit_with_a_park_marker_over_real_work(
    repo: Path,
) -> None:
    for name in ("held0", "held1"):
        _unique(repo, name)
        park_branch(repo, name, reason="waiting on review", remote="origin", push=False)
    verdict = creation_verdict(repo, _config(parked={"cap": 1}), "fresh", now=None)
    assert verdict.decision == "deny"
    assert "Parked branches: 2 (cap 1" in "\n".join(verdict.lines)


def test_branch_park_clear_still_works_on_a_park_marker_over_real_work(repo: Path) -> None:
    _unique(repo, "work")
    park_branch(repo, "work", reason="waiting on review", remote="origin", push=False)
    assert read_park_record(repo, "work") is not None
    park_branch(repo, "work", reason=None, remote="origin", clear=True, push=False)
    assert read_park_record(repo, "work") is None
    assert [w.name for w in read_pools(repo, _config()).groups[Pool.PARKED]] == []


def _main_moves(repo: Path) -> None:
    """Advance ``main`` with a real commit and publish it, so every target tip is newer."""
    (repo / "other.txt").write_text("x")
    _git(repo, "add", "other.txt")
    _git(repo, "commit", "-q", "-m", "main moves")
    _publish_default(repo)


def _inventory_state(repo: Path, name: str) -> BranchState:
    return build_inventory(repo, _config()).records[name].state


def test_a_young_empty_started_branch_is_held_after_main_moves(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    _main_moves(repo)
    groups = read_pools(repo, _config()).groups
    assert [w.name for w in groups[Pool.OPEN]] == ["fresh"]
    assert "fresh" not in _merged_pool(repo)
    assert _inventory_state(repo, "fresh") not in (
        BranchState.MERGED_DEFAULT,
        BranchState.MERGED_LINE,
    )
    assert not _sweep_offers(repo, "fresh")
    assert "fresh" not in branch_cleanup.clean_sweep(repo, _config(), dry_run=False).deleted
    assert _git(repo, "rev-parse", "--verify", "refs/heads/fresh")


def test_an_aged_empty_started_branch_is_offered_after_main_moves(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "stale")
    _main_moves(repo)
    age_branch_reflog(repo, "stale", hours=48)
    assert "stale" in _merged_pool(repo)
    assert _inventory_state(repo, "stale") == BranchState.MERGED_DEFAULT
    assert _sweep_offers(repo, "stale")


def test_an_empty_start_that_git_cannot_read_holds_the_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    _main_moves(repo)

    def unreadable(_repo: Path, tips: Sequence[str], _timeout: float = 0) -> dict[str, bool | None]:
        return dict.fromkeys(tips)

    monkeypatch.setattr(_REFLOG_TIPS_GATE, unreadable)
    assert not _sweep_offers(repo, "fresh")
    assert _inventory_state(repo, "fresh") == BranchState.UNCLASSIFIED
    assert "fresh" not in _merged_pool(repo)


def test_a_spent_budget_holds_a_young_empty_started_branch(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    _main_moves(repo)
    config = _config(sweep={"budget_ms": 0})
    record = build_inventory(repo, config).records["fresh"]
    assert record.state == BranchState.UNCLASSIFIED
    assert record.reason == BUDGET_REASON


def test_the_inventory_reads_every_tip_once(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("one", "two", "three"):
        _start_with_an_empty_commit(repo, name)
    _main_moves(repo)
    tips = {
        _git(repo, "rev-parse", f"refs/heads/{name}").strip() for name in ("one", "two", "three")
    }
    reads: list[set[str]] = []
    real = branch_park.tips_may_be_empty

    def counting(
        repo_path: Path, shas: Sequence[str], timeout: float = 0
    ) -> dict[str, bool | None]:
        reads.append(set(shas))
        return real(repo_path, shas, timeout)

    monkeypatch.setattr(_REFLOG_TIPS_GATE, counting)
    build_inventory(repo, _config())
    # One batch gates every tip; each empty-started branch then judges only its own
    # reflog's commit entries, once.
    assert tips <= reads[0]
    assert len(reads) == 1 + len(tips)
