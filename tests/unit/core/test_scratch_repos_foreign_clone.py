"""A nested clone of ANOTHER repository is proven against its own remote (issue #608).

Real repositories: the project pushed to its bare ``origin``, and a clone of an
unrelated bare repository inside the scratch root.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_repos import (
    RepoFindings,
    RepoKind,
    build_project_git,
    classify_entry,
)
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget, walk_entry
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    return build_git_project(tmp_path)


def _foreign(gp: GitProject, rel: str) -> Path:
    """A clone, at ``rel`` under the scratch root, of a repository unrelated to the project."""
    base = gp.tree.base
    seed = base / "other-seed"
    bare = base / "other.git"
    git(base, "init", "-q", "--bare", "-b", "main", str(bare))
    git(base, "init", "-q", "-b", "main", str(seed))
    commit_file(seed, "README", "other\n")
    git(seed, "push", "-q", str(bare), "main")
    target = gp.tree.root / rel
    git(gp.tree.root, "clone", "-q", f"file://{bare}", str(target))
    return target


def _classify(gp: GitProject, name: str) -> RepoFindings:
    walk = walk_entry(
        gp.tree.root, name, now=0.0, budget=WalkBudget(seconds=60, max_inodes=100_000)
    )
    assert walk.complete, walk.reason
    project = build_project_git(gp.project, remote="origin", default_branch="main", runner=run_git)
    return classify_entry(
        gp.tree.root,
        name,
        nodes=tuple(node.path for node in walk.value.nodes),
        markers=walk.value.git_markers,
        project=project,
    )


class TestForeignCloneProof:
    def test_a_clone_whose_tips_its_own_remote_holds_is_not_protected(self, gp: GitProject) -> None:
        _foreign(gp, "aqc")
        findings = _classify(gp, "aqc")
        assert findings.kinds == {"aqc/.git": RepoKind.RELATED}
        assert findings.protected == ()
        assert findings.stuck == ()

    def test_an_unpushed_commit_protects_it(self, gp: GitProject) -> None:
        target = _foreign(gp, "aqc")
        commit_file(target, "local.txt", "unpushed\n")
        text = " ".join(_classify(gp, "aqc").protected)
        assert "its own remote-tracking refs" in text


class TestAllowedConfig:
    def test_gh_resolved_does_not_make_it_stuck(self, gp: GitProject) -> None:
        target = _foreign(gp, "aqc")
        git(target, "config", "remote.origin.gh-resolved", "base")
        findings = _classify(gp, "aqc")
        assert findings.stuck == ()
        assert findings.protected == ()

    def test_a_partial_clone_config_does_not_make_it_stuck(self, gp: GitProject) -> None:
        target = _foreign(gp, "aqc")
        git(target, "config", "remote.origin.promisor", "true")
        git(target, "config", "remote.origin.partialclonefilter", "blob:none")
        git(target, "config", "extensions.partialclone", "origin")
        findings = _classify(gp, "aqc")
        assert findings.stuck == ()
        assert findings.protected == ()
