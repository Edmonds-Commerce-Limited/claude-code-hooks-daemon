"""Commits another configured remote holds are left out of a removal vote (GitHub #1127).

A fork tests merges of its upstream on short-lived branches. Nearly every commit there is the
upstream's: removing the branch loses none of them, and nobody can write a reason for each of
600. They are left out of what the vote lists, with their count and the ref that holds them.

Only a remote that is configured and answered live for this request counts. The rule shortens
the list of the vote; it never proves a removal.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.core import branch_removal_request as removal
from claude_code_hooks_daemon.core.branch_reject import (
    Inventory,
    IssuedRequest,
    RejectRoute,
    RejectStore,
    Verdict,
    compute_inventory,
    issue_requests,
)
from claude_code_hooks_daemon.core.branch_reject import _git_problems as git_problems
from claude_code_hooks_daemon.core.upstream_held import UpstreamHold, upstream_holds
from tests.unit.core.test_branch_reject import (
    REASONS,
    _commit,
    _git,
    _issue,
    _main_sha,
    _tip,
    config,
    repo,
    store,
)
from tests.unit.core.test_branch_reject_decider import _route

__all__ = ["config", "repo", "store"]

_REF = "refs/remotes/upstream/main"


@pytest.fixture
def fork(repo: Path, tmp_path: Path) -> Path:
    """``repo`` with the remote ``upstream``; ``sync`` merges its two commits and adds one."""
    bare = tmp_path / "upstream.git"
    _git(repo, "init", "-q", "--bare", "-b", "main", str(bare))
    _git(repo, "remote", "add", "upstream", str(bare))
    _git(repo, "switch", "-q", "-c", "theirs", "main")
    _commit(repo, "lib/one.py", "one = 1\n", "Upstream one")
    _commit(repo, "lib/two.py", "two = 2\n", "Upstream two")
    _git(repo, "push", "-q", "upstream", "theirs:main")
    _git(repo, "switch", "-q", "-c", "sync", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge upstream", _REF)
    _commit(repo, "src/own.py", "own = 1\n", "Our own fix")
    _git(repo, "switch", "-q", "main")
    _git(repo, "update-ref", "-d", "refs/heads/theirs")
    return repo


def _holds(repo: Path, branch: str = "sync") -> tuple[UpstreamHold, ...]:
    return upstream_holds(repo, branch, _tip(repo, branch), [_main_sha(repo)], ["upstream"])


def _request(repo: Path, store: RejectStore, config: BranchRejectConfig) -> IssuedRequest:
    route: RejectRoute = replace(_route(repo, store, config), upstream_remotes=("upstream",))
    (issued,) = issue_requests(repo, "sync", route, reasons=REASONS)
    return issued


class TestWhatCounts:
    def test_the_upstreams_commits_are_held_by_its_live_ref(self, fork: Path) -> None:
        sha = _git(fork, "rev-parse", _REF).strip()

        assert _holds(fork) == (UpstreamHold(_REF, sha, 2),)

    def test_a_tracking_ref_behind_the_live_remote_does_not_count(self, fork: Path) -> None:
        _git(fork, "update-ref", _REF, f"{_REF}~1")

        assert _holds(fork) == ()

    def test_a_ref_the_remote_dropped_does_not_count(self, fork: Path) -> None:
        _git(fork, "update-ref", "refs/remotes/upstream/gone", _REF)
        _git(fork, "push", "-q", "upstream", "--force", "main:main")
        _git(fork, "update-ref", _REF, "main")

        assert _holds(fork) == ()

    def test_a_remote_that_cannot_be_read_holds_nothing(self, fork: Path, tmp_path: Path) -> None:
        shutil.rmtree(tmp_path / "upstream.git")

        assert _holds(fork) == ()

    def test_a_copy_of_the_branch_itself_does_not_count(self, fork: Path) -> None:
        _git(fork, "push", "-q", "upstream", "feat")

        assert _holds(fork, "feat") == ()


class TestTheVote:
    def test_only_the_projects_own_work_is_listed(
        self, fork: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        issued = _request(fork, store, config)

        listed = issued.request.inventory
        assert set(listed.commits) == {
            _tip(fork, "sync"),
            _git(fork, "rev-parse", "sync~1").strip(),
        }
        assert listed.paths == ("src/own.py",)
        assert "Upstream one" not in issued.prompt
        assert "Our own fix" in issued.prompt

    def test_the_prompt_says_how_many_and_who_holds_them(
        self, fork: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        prompt = _request(fork, store, config).prompt

        assert f"2 commits that `{_REF}`" in prompt
        assert _git(fork, "rev-parse", _REF).strip() in prompt

    def test_an_unreadable_remote_leaves_everything_listed(
        self, fork: Path, store: RejectStore, config: BranchRejectConfig, tmp_path: Path
    ) -> None:
        shutil.rmtree(tmp_path / "upstream.git")

        issued = _request(fork, store, config)

        assert len(issued.request.inventory.commits) == 4
        assert "Upstream one" in issued.prompt

    def test_the_stored_request_reads_back_equal(
        self, fork: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        request = _request(fork, store, config).request

        assert request.inventory.held
        assert store.read_request(request.nonce) == request

    def test_an_inventory_without_holds_keeps_its_old_form(self, repo: Path) -> None:
        inventory = compute_inventory(repo, "feat", "main")

        assert set(inventory.to_dict()) == {"commits", "paths"}
        assert Inventory.from_dict(inventory.to_dict()) == inventory


class TestAtTheRemoval:
    def _verdict(self, fork: Path, store: RejectStore) -> Verdict:
        held = _holds(fork)
        inventory = compute_inventory(fork, "sync", "main", held=held)
        return replace(_issue(fork, store, branch="sync"), inventory=inventory)

    def test_the_inventory_is_counted_again_against_the_same_commit(
        self, fork: Path, store: RejectStore
    ) -> None:
        assert git_problems(self._verdict(fork, store), fork, "main") == []

    def test_an_upstream_that_dropped_them_since_makes_the_verdict_unusable(
        self, fork: Path, store: RejectStore
    ) -> None:
        verdict = self._verdict(fork, store)
        _git(fork, "update-ref", _REF, "main")

        (problem,) = git_problems(verdict, fork, "main")

        assert _REF in problem
        assert "no longer holds" in problem

    @pytest.mark.parametrize("gone", ["branch", "remote"])
    def test_a_stale_tracking_ref_is_no_hold(
        self, fork: Path, store: RejectStore, tmp_path: Path, gone: str
    ) -> None:
        verdict = self._verdict(fork, store)
        bare = tmp_path / "upstream.git"
        if gone == "branch":
            _git(bare, "update-ref", "-d", "refs/heads/main")
        else:
            shutil.rmtree(bare)

        (problem,) = git_problems(verdict, fork, "main")

        assert _REF in problem
        assert ("no longer has" if gone == "branch" else "could not be read") in problem

    def test_an_upstream_that_moved_on_counts_again_once_it_is_fetched(
        self, fork: Path, store: RejectStore, tmp_path: Path
    ) -> None:
        verdict = self._verdict(fork, store)
        held = _git(fork, "rev-parse", _REF)
        _git(fork, "switch", "-q", "-c", "more", _REF)
        _commit(fork, "lib/three.py", "three = 3\n", "Upstream three")
        # Moved on the upstream's side: some versions of git move the tracking ref when a
        # push names the path of a configured remote.
        _git(tmp_path / "upstream.git", "fetch", "-q", str(fork), "more:main")
        _git(fork, "switch", "-q", "main")
        assert (
            _git(fork, "rev-parse", _REF) == held
        ), "the tracking ref must be behind for this test"

        (problem,) = git_problems(verdict, fork, "main")
        assert "git fetch upstream" in problem

        _git(fork, "fetch", "-q", "upstream")
        assert git_problems(verdict, fork, "main") == []


class TestTheRoute:
    def test_a_request_asks_every_remote_but_the_projects_own(self, fork: Path) -> None:
        _git(fork, "remote", "add", "origin", str(fork))

        asking, _ = removal.reject_route(fork, BranchesConfig(), "main", fetch=True)
        deleting, _ = removal.reject_route(fork, BranchesConfig(), "main")

        assert asking is not None and asking.upstream_remotes == ("upstream",)
        assert deleting is not None and deleting.upstream_remotes == ()
