"""GitHub #1012: a failed integration branch can be parked as superseded by its topic.

A ci/ branch holding merges of its topic onto main holds nothing of its own: every
commit on it is on the topic, on main, or a clean merge of the two. The supersede
proof refused it outright because the topic is an ancestor of its tip ("own
history"), so the failed attempt could not leave the open pool and its replacement
was refused. The proof now asks the real question, whether anything would be lost:
every commit of ``tip`` that is on neither the topic nor the default line must be a
merge whose tree is exactly what git makes of its parents.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_park import BranchParkError, park_branch
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout

_BRANCHES = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _commit_on(repo: Path, branch: str, name: str) -> None:
    _git(repo, "checkout", "-q", branch)
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name)
    _git(repo, "checkout", "-q", "main")


def _merge_commit(repo: Path, first: str, second: str, *, extra: str | None = None) -> str:
    """A merge of ``second`` onto ``first``; ``extra`` adds a file git's merge would not."""
    tree = _git(repo, "merge-tree", "--write-tree", first, second).splitlines()[0]
    if extra is not None:
        blob = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=extra,
            check=True,
            capture_output=True,
            text=True,
            timeout=git_setup_timeout(),
        ).stdout.strip()
        listing = _git(repo, "ls-tree", tree) + f"\n100644 blob {blob}\tevil.txt\n"
        tree = subprocess.run(
            ["git", "-C", str(repo), "mktree"],
            input=listing,
            check=True,
            capture_output=True,
            text=True,
            timeout=git_setup_timeout(),
        ).stdout.strip()
    first_sha = _git(repo, "rev-parse", first)
    second_sha = _git(repo, "rev-parse", second)
    return _git(
        repo, "commit-tree", tree, "-p", first_sha, "-p", second_sha, "-m", f"Merge {second}"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` moved on past the topic's base; ``t1`` is the topic."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "Tess")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "branch", "t1")
    _commit_on(root, "t1", "topic-a")
    _commit_on(root, "main", "main-moves")
    (root / ".claude" / "hooks-daemon").mkdir(parents=True)
    return root


def _failed_integration(repo: Path, *, evil: bool = False) -> None:
    """``ci/t1``: a merge of t1 onto main, then a second merge of a newer t1 on top."""
    first = _merge_commit(repo, "main", "t1", extra="hand edit" if evil else None)
    _git(repo, "update-ref", "refs/heads/ci/t1", first)
    _commit_on(repo, "t1", "topic-b")
    second = _merge_commit(repo, "ci/t1", "t1")
    _git(repo, "update-ref", "refs/heads/ci/t1", second)


def _park(repo: Path, *, branches: BranchesConfig | None = _BRANCHES) -> None:
    park_branch(
        repo,
        "ci/t1",
        reason="superseded by a fresh integration",
        remote="origin",
        superseded_by="t1",
        branches=branches,
    )


class TestAFailedIntegrationBranch:
    def test_is_parked_as_superseded_by_its_topic(self, repo: Path) -> None:
        _failed_integration(repo)

        _park(repo)

        body = _git(repo, "log", "-1", "--format=%B", "ci/t1")
        assert "Parked-Reason: superseded by a fresh integration" in body

    def test_parked_it_leaves_the_open_pool(self, repo: Path) -> None:
        # The replacement was refused because the failed attempt held the open pool
        # (the merged pool refuses only while the open pool is over its cap).
        _failed_integration(repo)

        def pool_of(name: str) -> Pool | None:
            pools = read_pools(repo, _BRANCHES).groups
            return next(
                (pool for pool, works in pools.items() for w in works if name in w.names), None
            )

        assert pool_of("ci/t1") == Pool.OPEN
        _park(repo)
        assert pool_of("ci/t1") == Pool.PARKED

    def test_a_single_merge_is_parked_too(self, repo: Path) -> None:
        _git(repo, "update-ref", "refs/heads/ci/t1", _merge_commit(repo, "main", "t1"))

        _park(repo)

        assert "Parked-Reason" in _git(repo, "log", "-1", "--format=%B", "ci/t1")


class TestNothingOfItsOwnIsLost:
    def test_a_merge_with_a_hand_edit_is_refused(self, repo: Path) -> None:
        _failed_integration(repo, evil=True)
        before = _git(repo, "rev-parse", "ci/t1")

        with pytest.raises(BranchParkError, match="not a clean merge"):
            _park(repo)

        assert _git(repo, "rev-parse", "ci/t1") == before

    def test_a_real_commit_on_the_integration_branch_is_refused(self, repo: Path) -> None:
        _failed_integration(repo)
        _commit_on(repo, "ci/t1", "fixup-on-ci")

        with pytest.raises(BranchParkError, match="not a merge"):
            _park(repo)

    def test_a_ref_at_the_tip_is_still_its_own_history(self, repo: Path) -> None:
        _failed_integration(repo)
        _git(repo, "branch", "same", "ci/t1")

        with pytest.raises(BranchParkError, match="own history"):
            park_branch(
                repo,
                "ci/t1",
                reason="superseded",
                remote="origin",
                superseded_by="same",
                branches=_BRANCHES,
            )

    def test_without_the_default_line_the_proof_is_not_attempted(self, repo: Path) -> None:
        _failed_integration(repo)

        with pytest.raises(BranchParkError, match="own history"):
            _park(repo, branches=None)


class TestTheSupersedingRefIsARealRef:
    """Review of #1012: a revision that is not a ref hides the branch's own commits.

    ``^ci~1`` drops the work commit below it from the listing, and no ref other than
    the branch holds it, so parking would lose it. Only a ref keeps it reachable.
    """

    def _work_then_empty(self, repo: Path) -> str:
        _git(repo, "branch", "ci", "main")
        _commit_on(repo, "ci", "real-work")
        work = _git(repo, "rev-parse", "ci")
        _git(repo, "checkout", "-q", "ci")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
        _git(repo, "checkout", "-q", "main")
        return work

    @pytest.mark.parametrize("revision", ["ci~1", "ci^1", "SHA"])
    def test_a_revision_that_is_not_a_ref_is_refused(self, repo: Path, revision: str) -> None:
        work = self._work_then_empty(repo)
        before = _git(repo, "rev-parse", "ci")

        with pytest.raises(BranchParkError, match="not a branch or tag"):
            park_branch(
                repo,
                "ci",
                reason="superseded",
                remote="origin",
                superseded_by=work if revision == "SHA" else revision,
                branches=_BRANCHES,
            )

        assert _git(repo, "rev-parse", "ci") == before

    def test_the_topic_merged_main_in_and_its_own_work_is_not_hidden(self, repo: Path) -> None:
        # Repro 2: own work W on the topic, then main merged in; ci^1 is not a ref.
        _commit_on(repo, "t1", "own-work-w")
        _git(repo, "checkout", "-q", "t1")
        _git(repo, "merge", "-q", "--no-edit", "main")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "branch", "ci", "t1")

        with pytest.raises(BranchParkError, match="not a branch or tag"):
            park_branch(
                repo,
                "ci",
                reason="superseded",
                remote="origin",
                superseded_by="ci^1",
                branches=_BRANCHES,
            )
