"""A young branch of empty-tree commits stays held after its commits are rewritten (Plan 00666).

A reflog commit entry ends the grace only when its commit changed the tree AND is still in
the branch's history. A rebase or reset rewrites empty commits, which hold nothing; it can
also strand a content commit that only the reflog now holds, which deleting the branch would
lose. Either way the young branch is held. Merged work with an empty commit on top, whose
commits are all in the branch's history, is offered.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_cleanup, branch_reflog
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import BranchState, Pool, build_inventory
from claude_code_hooks_daemon.core.branch_reflog import ReflogEntry, Unstarted, judge_unstarted
from tests.unit.core.test_branch_empty_top_protections import (
    _main_moves,
    _publish_default,
    _start_with_an_empty_commit,
    _sweep_offers,
)
from tests.unit.core.test_branch_pools import _config, _git, repo

__all__ = ["repo"]

_MERGED_STATES = (BranchState.MERGED_DEFAULT, BranchState.MERGED_LINE)


def _assert_held(repo: Path, name: str) -> None:
    groups = read_pools(repo, _config()).groups
    assert name not in [work.name for work in groups[Pool.MERGED]]
    assert build_inventory(repo, _config()).records[name].state not in _MERGED_STATES
    assert not _sweep_offers(repo, name)
    assert name not in branch_cleanup.clean_sweep(repo, _config(), dry_run=False).deleted


def _assert_offered(repo: Path, name: str) -> None:
    groups = read_pools(repo, _config()).groups
    assert name in [work.name for work in groups[Pool.MERGED]]
    assert build_inventory(repo, _config()).records[name].state == BranchState.MERGED_DEFAULT
    assert _sweep_offers(repo, name)


def test_young_empty_start_rebased_onto_moved_main_is_held(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    _main_moves(repo)
    _git(repo, "checkout", "-q", "fresh")
    _git(repo, "rebase", "-q", "--keep-empty", "main")
    _git(repo, "checkout", "-q", "main")
    _assert_held(repo, "fresh")


def test_young_empty_start_reset_onto_moved_main_then_new_empty_is_held(repo: Path) -> None:
    _start_with_an_empty_commit(repo, "fresh")
    _main_moves(repo)
    _git(repo, "checkout", "-q", "fresh")
    _git(repo, "reset", "-q", "--hard", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start again")
    _git(repo, "checkout", "-q", "main")
    _assert_held(repo, "fresh")


@pytest.mark.parametrize("ff", [True, False])
@pytest.mark.parametrize("move", [True, False])
def test_merged_real_work_then_young_empty_is_offered(repo: Path, ff: bool, move: bool) -> None:
    _publish_default(repo)
    _git(repo, "checkout", "-q", "-b", "feat", "main")
    (repo / "feat.txt").write_text("feat")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "real work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only" if ff else "--no-ff", "-m", "merge feat", "feat")
    _publish_default(repo)
    _git(repo, "checkout", "-q", "feat")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty on top")
    _git(repo, "checkout", "-q", "main")
    if move:
        _main_moves(repo)
    _assert_offered(repo, "feat")


def test_young_branch_whose_real_work_only_its_reflog_holds_is_held(repo: Path) -> None:
    _publish_default(repo)
    _git(repo, "checkout", "-q", "-b", "fresh", "main")
    (repo / "work.txt").write_text("work")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "real work")
    _git(repo, "reset", "-q", "--hard", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start again")
    _git(repo, "checkout", "-q", "main")
    _assert_held(repo, "fresh")


def test_the_inventory_checks_no_ancestry_for_a_branch_not_empty_started(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _publish_default(repo)
    _git(repo, "checkout", "-q", "-b", "done", "main")
    (repo / "done.txt").write_text("done")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "real work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "done")
    merged_work = _git(repo, "rev-parse", "refs/heads/done").strip()
    _main_moves(repo)
    _start_with_an_empty_commit(repo, "fresh")
    asked: list[str] = []
    real = branch_reflog._is_ancestor

    def counting(repo_path: Path, ancestor: str, descendant: str, timeout: float) -> bool | None:
        asked.append(ancestor)
        return real(repo_path, ancestor, descendant, timeout)

    monkeypatch.setattr(branch_reflog, "_is_ancestor", counting)
    records = build_inventory(repo, _config()).records
    assert records["fresh"].state not in _MERGED_STATES
    assert merged_work not in asked


def test_rebased_real_work_merged_then_young_empty_is_held(repo: Path) -> None:
    """The pre-rebase commit is content only the reflog holds, so the young branch is held."""
    _publish_default(repo)
    _git(repo, "checkout", "-q", "-b", "feat", "main")
    (repo / "feat.txt").write_text("feat")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "real work")
    _git(repo, "checkout", "-q", "main")
    _main_moves(repo)
    _git(repo, "checkout", "-q", "feat")
    _git(repo, "rebase", "-q", "main")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "feat")
    _publish_default(repo)
    _git(repo, "checkout", "-q", "feat")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty on top")
    _git(repo, "checkout", "-q", "main")
    _assert_held(repo, "feat")


def _entries(*shas: str) -> tuple[ReflogEntry, ...]:
    """Newest first: one commit entry per sha, then the creation entry."""
    made = tuple(ReflogEntry(100, "commit: step", sha) for sha in shas)
    return (*made, ReflogEntry(90, "branch: Created from main", "c" * 40))


def test_judge_ignores_commit_entries_of_empty_commits() -> None:
    found = judge_unstarted(
        _entries("e" * 40),
        now=120,
        grace_seconds=60,
        fallback_created=lambda: 0,
        empty_base="b" * 40,
        kept_shas=frozenset({"e" * 40}),
    )
    assert found == Unstarted.YES


def test_judge_counts_a_commit_entry_of_a_content_commit() -> None:
    found = judge_unstarted(
        _entries("e" * 40, "w" * 40),
        now=120,
        grace_seconds=60,
        fallback_created=lambda: 0,
        empty_base="b" * 40,
        kept_shas=frozenset({"e" * 40}),
    )
    assert found == Unstarted.NO


def test_judge_counts_every_commit_entry_when_the_branch_is_not_empty_started() -> None:
    found = judge_unstarted(
        _entries("e" * 40),
        now=120,
        grace_seconds=60,
        fallback_created=lambda: 0,
        empty_base=None,
        kept_shas=frozenset({"e" * 40}),
    )
    assert found == Unstarted.NO
