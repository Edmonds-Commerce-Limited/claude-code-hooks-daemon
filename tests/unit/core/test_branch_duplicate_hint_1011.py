"""GitHub #1011: the duplicate hint never steers work onto a branch that cannot land it.

A branch whose tip is a merge onto an OLDER tip of the default (a ci/ branch whose
merge failed CI, after the line moved on) cannot take a second merge: that merge's
first parent would be the old merge, not the line's current tip. The hint told the
seat to "continue there instead of opening another"; a fresh branch was the only
route that could land.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core.branch_creation import creation_verdict
from tests.conftest import HERMETIC_GIT_EMAIL


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _commit(repo: Path, parents: list[str], message: str) -> str:
    tree = _git(repo, "rev-parse", "main^{tree}")
    args = [arg for parent in parents for arg in ("-p", parent)]
    return _git(repo, "commit-tree", tree, *args, "-m", message)


def _side(repo: Path, message: str) -> str:
    """A commit off main that main does not hold: the work a merge brings in."""
    return _commit(repo, [_git(repo, "rev-parse", "main")], message)


def _merge_branch_onto_main(repo: Path, name: str) -> None:
    """``name`` is a merge whose FIRST parent is main's current tip (the ci/ shape)."""
    main = _git(repo, "rev-parse", "main")
    merge = _commit(repo, [main, _side(repo, f"{name} work")], f"Merge into {name}")
    _git(repo, "update-ref", f"refs/heads/{name}", merge)


def _advance_main(repo: Path) -> None:
    _git(repo, "update-ref", "refs/heads/main", _side(repo, "main moves on"))


def _config() -> BranchesConfig:
    return BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=9, mode="block", count_remote=True, creation_grace=0),
        duplicates=BranchDuplicatesConfig(mode="warn"),
    )


def _hint(repo: Path, new_name: str, existing: str) -> str:
    lines = [line for line in creation_verdict(repo, _config(), new_name).lines if existing in line]
    assert lines, f"no duplicate hint names {existing}"
    return lines[0]


class TestAMergeOntoAnOlderTip:
    def test_is_not_offered_as_the_place_to_continue(self, repo: Path) -> None:
        _merge_branch_onto_main(repo, "ci/probe-a")
        _advance_main(repo)

        hint = _hint(repo, "ci/probe-a-2", "ci/probe-a")

        assert "continue there" not in hint
        assert "fresh branch" in hint

    def test_says_why(self, repo: Path) -> None:
        _merge_branch_onto_main(repo, "ci/probe-a")
        _advance_main(repo)

        hint = _hint(repo, "ci/probe-a-2", "ci/probe-a")

        assert "older tip of main" in hint


class TestBranchesThatCanStillTakeWork:
    def test_a_merge_onto_the_current_tip_is_still_offered(self, repo: Path) -> None:
        _merge_branch_onto_main(repo, "ci/probe-a")

        hint = _hint(repo, "ci/probe-a-2", "ci/probe-a")

        assert "continue there" in hint

    def test_a_feature_branch_that_merged_main_in_is_still_offered(self, repo: Path) -> None:
        # Its tip is a merge too, but the first parent is its own work, not the line:
        # a further commit on it lands as before.
        own = _side(repo, "fix-login work")
        _advance_main(repo)
        merge = _commit(repo, [own, _git(repo, "rev-parse", "main")], "Merge main in")
        _git(repo, "update-ref", "refs/heads/fix-login", merge)
        _advance_main(repo)

        hint = _hint(repo, "fix-login-2", "fix-login")

        assert "continue there" in hint

    def test_a_branch_that_landed_part_and_synced_main_is_still_offered(self, repo: Path) -> None:
        # Review of #1011: its first parent X already landed on main, so it IS on the
        # line; what marks it as "main merged in" is the second parent, which is main.
        part = _side(repo, "fix-login part 1")
        main_before = _git(repo, "rev-parse", "main")
        landed = _commit(repo, [main_before, part], "land part 1")
        _git(repo, "update-ref", "refs/heads/main", landed)
        _advance_main(repo)
        merge = _commit(repo, [part, _git(repo, "rev-parse", "main")], "Merge main in")
        _git(repo, "update-ref", "refs/heads/fix-login", merge)

        hint = _hint(repo, "fix-login-2", "fix-login")

        assert "continue there" in hint
        assert "older tip" not in hint

    def test_the_same_branch_synced_with_an_older_main_is_still_offered(self, repo: Path) -> None:
        # Its second parent is an older main tip: still main merged in, not a merge onto
        # the line, so it stays offered even though main has moved on since.
        part = _side(repo, "fix-login part 1")
        landed = _commit(repo, [_git(repo, "rev-parse", "main"), part], "land part 1")
        _git(repo, "update-ref", "refs/heads/main", landed)
        _advance_main(repo)
        merge = _commit(repo, [part, _git(repo, "rev-parse", "main")], "Merge main in")
        _git(repo, "update-ref", "refs/heads/fix-login", merge)
        _advance_main(repo)

        hint = _hint(repo, "fix-login-2", "fix-login")

        assert "older tip" not in hint

    def test_the_hint_names_a_fresh_branch_as_an_accepted_route(self, repo: Path) -> None:
        # The daemon cannot see every project's landing rules, so the hint is a
        # possibility, never the only route.
        _git(repo, "update-ref", "refs/heads/fix-login", _side(repo, "fix-login work"))

        hint = _hint(repo, "fix-login-2", "fix-login")

        assert "continue there" in hint
        assert "fresh branch" in hint
