"""Retire judges the caller's own session even when other sessions spend the walk budget (GitHub #975).

The retire classification is a whole-root sweep walk. Every top-level session shares one
time and inode budget, judged in name order before any session is walked as a container,
so large sibling sessions could spend it first and every named entry came back refused as
not walked. The caller's session is now walked first and on a budget of its own.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_retire import RetireResult, retire_entries
from tests.support.scratch_tree import GitProject, build_git_project

_SESSION = "s-20200101T000000Z-aaaaaaaa"
#: Sorts before the caller's session, so a name-order walk reaches it first.
_SIBLING = "s-20190101T000000Z-cccccccc"
_INODE_CAP = 40


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _sibling_spends_the_budget(gp: GitProject) -> None:
    for index in range(_INODE_CAP * 3):
        gp.tree.file(f"{_SIBLING}/bulk/f{index:03}.log", b"noise\n")


def _retire(gp: GitProject, *entries: str, dry_run: bool = False) -> RetireResult:
    return retire_entries(
        gp.project,
        gp.tree.root / _SESSION,
        list(entries),
        dry_run=dry_run,
        max_inodes=_INODE_CAP,
        process_cwds=lambda: {1: Path("/elsewhere")},
    )


def _text(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


class TestTheCallersSessionHasItsOwnBudget:
    def test_a_disposable_entry_is_retired_although_a_sibling_spends_the_shared_budget(
        self, gp: GitProject
    ) -> None:
        _sibling_spends_the_budget(gp)
        path = gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log")

        assert not result.refused, _text(result, "done.log")
        assert not path.exists()

    def test_a_dry_run_says_it_would_retire_it(self, gp: GitProject) -> None:
        _sibling_spends_the_budget(gp)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log", dry_run=True)

        assert "would retire" in _text(result, "done.log")

    def test_the_siblings_content_is_untouched(self, gp: GitProject) -> None:
        _sibling_spends_the_budget(gp)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        _retire(gp, "done.log")

        assert (gp.tree.root / _SIBLING / "bulk" / "f000.log").exists()

    def test_an_entry_too_large_for_its_own_budget_is_refused_for_its_own_reason(
        self, gp: GitProject
    ) -> None:
        for index in range(_INODE_CAP * 3):
            gp.tree.file(f"{_SESSION}/big/f{index:03}.log", b"noise\n")

        result = _retire(gp, "big")

        assert result.refused
        assert (gp.tree.root / _SESSION / "big").exists()
