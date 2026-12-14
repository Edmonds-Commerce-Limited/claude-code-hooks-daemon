"""A ``release/*`` entry in ``protected_names`` means "kept until merged", as built in.

The shared delete decision and the cleanup wrappers strip the glob from the protected
names; the inventory follows them, so a merged ``release/X`` is offered either way.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    build_inventory,
    is_work_branch,
)
from tests.support.git_fixtures import age_branch_reflog
from tests.unit.core.test_branch_inventory_unstarted import _commit, _git

_PLAIN = BranchesConfig(default="main")
_WITH_GLOB = BranchesConfig(default="main", protected_names=["main", "develop", "release/*"])


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _commit(path, "base")
    _git(path, "checkout", "-q", "-b", "release/1.0")
    _commit(path, "release-work")
    _git(path, "checkout", "-q", "main")
    _git(path, "merge", "-q", "--ff-only", "release/1.0")
    age_branch_reflog(path, "release/1.0")
    return path


class TestReleaseGlobInProtectedNames:
    def test_a_merged_release_is_offered_with_or_without_the_entry(self, repo: Path) -> None:
        plain = build_inventory(repo, _PLAIN).records["release/1.0"].state
        with_glob = build_inventory(repo, _WITH_GLOB).records["release/1.0"].state

        assert plain == BranchState.MERGED_DEFAULT
        assert with_glob == plain

    def test_a_release_branch_is_a_work_branch_either_way(self) -> None:
        assert is_work_branch("release/1.0", _PLAIN, "main")
        assert is_work_branch("release/1.0", _WITH_GLOB, "main")

    def test_the_other_protected_names_stay_protected(self, repo: Path) -> None:
        assert not is_work_branch("develop", _WITH_GLOB, "main")
        assert not is_work_branch("main", _WITH_GLOB, "main")
