"""Preflight reads an empty-tree run at a branch top as the delete decision does (Plan 00666).

Empty-tree commits (a park marker is one) above work the default holds are set aside, so the
branch is in the MERGED pool and the fix line it prints names a route the decision accepts.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.branch_creation import creation_verdict, read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from tests.unit.core.test_branch_pools import NOW, _config, _git, _park, _unique, repo

__all__ = ["repo"]


def _merge_to_main(repo: Path, name: str) -> None:
    _git(repo, "merge", "-q", "--ff-only", name)


def _empty(repo: Path, name: str, count: int = 1) -> None:
    _git(repo, "checkout", "-q", name)
    for index in range(count):
        _git(repo, "commit", "-q", "--allow-empty", "-m", f"nothing {index}")
    _git(repo, "checkout", "-q", "main")


def _pool_names(repo: Path, pool: Pool) -> list[str]:
    return sorted(work.name for work in read_pools(repo, _config()).groups[pool])


def test_a_park_marker_over_merged_work_is_merged(repo: Path) -> None:
    _unique(repo, "done")
    _merge_to_main(repo, "done")
    _park(repo, "done")
    assert _pool_names(repo, Pool.MERGED) == ["done"]
    assert _pool_names(repo, Pool.OPEN) == []


@pytest.mark.parametrize("count", [1, 3])
def test_a_generic_empty_commit_over_merged_work_is_merged(repo: Path, count: int) -> None:
    _unique(repo, "done")
    _merge_to_main(repo, "done")
    _empty(repo, "done", count)
    assert _pool_names(repo, Pool.MERGED) == ["done"]
    assert _pool_names(repo, Pool.OPEN) == []


def test_a_content_commit_over_merged_work_stays_open(repo: Path) -> None:
    _unique(repo, "done")
    _merge_to_main(repo, "done")
    _git(repo, "checkout", "-q", "done")
    (repo / "extra.txt").write_text("extra")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "extra")
    _git(repo, "checkout", "-q", "main")
    assert _pool_names(repo, Pool.OPEN) == ["done"]
    assert _pool_names(repo, Pool.MERGED) == []


def test_an_empty_commit_over_unmerged_work_stays_open(repo: Path) -> None:
    _unique(repo, "work")
    _empty(repo, "work")
    assert _pool_names(repo, Pool.OPEN) == ["work"]


def test_an_empty_commit_below_a_content_commit_does_not_hold_it(repo: Path) -> None:
    _unique(repo, "done")
    _merge_to_main(repo, "done")
    _empty(repo, "done")
    _git(repo, "checkout", "-q", "done")
    (repo / "late.txt").write_text("late")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "late")
    _git(repo, "checkout", "-q", "main")
    assert _pool_names(repo, Pool.OPEN) == ["done"]


def test_the_fix_line_for_empty_topped_branches_names_a_route_the_decision_accepts(
    repo: Path,
) -> None:
    for name in ("one", "two"):
        _unique(repo, name)
        _merge_to_main(repo, name)
    _park(repo, "one")
    _empty(repo, "two")
    verdict = creation_verdict(repo, _config(merged={"cap": 1}), "fresh", now=NOW)
    text = "\n".join(verdict.lines)
    assert "Merged branches: 2 (cap 1" in text
    assert "branch-sweep --clean" in text
    # The line's own route deletes them: the decision proves each one.
    branch_cleanup.clean_sweep(repo, _config(), dry_run=False)
    remaining = _git(repo, "branch", "--format=%(refname:short)").split()
    assert "one" not in remaining and "two" not in remaining
