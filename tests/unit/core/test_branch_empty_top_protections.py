"""What an empty-tree top must NOT cost (Plan 00666).

A: a branch an agent has just started (its only commit is ``--allow-empty``) or one the
active-wip ledger names must not be offered for deletion by the preflight fix lines, the
sweep or the delete decision, even though the empty commit no longer counts as work.
B: a park marker over REAL unmerged work still counts in the parked pool, the cap still
refuses at its limit and ``branch-park --clear`` still works.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_creation import creation_verdict, read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_park import park_branch, read_park_record
from tests.unit.core.test_branch_pools import _config, _git, _unique, repo

__all__ = ["repo"]


def _start_with_an_empty_commit(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name, "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start")
    _git(repo, "checkout", "-q", "main")


def _sweep_offers(repo: Path, name: str) -> bool:
    report = branch_cleanup.clean_sweep(repo, _config(), dry_run=True)
    return any(f"delete {name} " in command for command in report.commands)


def test_a_ledgered_empty_started_branch_is_not_offered_for_deletion(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    add_active_wip(repo, "fresh", "seat-a", "working in it", remote="origin")
    assert not _sweep_offers(repo, "fresh")
    assert "fresh" not in branch_cleanup.clean_sweep(repo, _config(), dry_run=False).deleted
    assert _git(repo, "rev-parse", "--verify", "refs/heads/fresh")


@pytest.mark.xfail(
    strict=True,
    reason=(
        "an --allow-empty first commit is a reflog 'commit:' entry, so the unstarted grace "
        "(branch_reflog.judge_unstarted) no longer holds the branch: the sweep offers it"
    ),
)
def test_a_young_branch_whose_only_commit_is_empty_is_not_offered(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    assert not _sweep_offers(repo, "fresh")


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
