"""The shared remote-delete proof (Plan 00571 Task 2.2).

The same proof backs the ``destructive_git`` remote-delete guard and
``branch-sweep --clean --remote``. Real repositories with a bare remote: the
subject is git's ancestry and what the remote itself reports.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import remote_branch_proof
from claude_code_hooks_daemon.core.remote_branch_proof import (
    branch_name,
    named_ref_problem,
    prove_remote_merged,
)
from claude_code_hooks_daemon.utils import load_scaling, remote_refs

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main", integration_lines=["release/*"], exempt=["users/*"])


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


def _commit(repo: Path, name: str) -> None:
    filename = f"{name.replace('/', '-')}.txt"
    (repo / filename).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"Add {filename}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(bare))
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _commit(path, "base")
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    return path


def _pushed_branch(repo: Path, name: str, *, merge: bool) -> str:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, name)
    _git(repo, "push", "--quiet", "origin", name)
    _git(repo, "checkout", "-q", "main")
    if merge:
        _git(repo, "merge", "--no-ff", "-q", "-m", f"Merge {name}", name)
        _git(repo, "push", "--quiet", "origin", "main")
    return _git(repo, "rev-parse", f"refs/heads/{name}").strip()


class TestNamedRefProblem:
    @pytest.mark.parametrize(
        ("ref", "fragment"),
        [
            ("main", "default branch"),
            ("users/joe", "exempt"),
            ("master", "protected"),
            ("refs/tags/v1", "not a literal branch name"),
            ("a;b", "not a literal branch name"),
        ],
    )
    def test_refused_names(self, ref: str, fragment: str) -> None:
        problem = named_ref_problem("origin", ref, "main", _CONFIG)
        assert problem is not None
        assert fragment in problem

    def test_an_ordinary_name_passes(self) -> None:
        assert named_ref_problem("origin", "refs/heads/feat", "main", _CONFIG) is None

    def test_branch_name_strips_the_heads_prefix(self) -> None:
        assert branch_name("refs/heads/feat") == "feat"


class TestProveRemoteMerged:
    def test_a_merged_branch_is_proven_with_its_live_tip(self, repo: Path) -> None:
        tip = _pushed_branch(repo, "feat", merge=True)
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {"feat": tip}
        assert proof.problems == {}

    def test_an_unmerged_branch_is_a_problem(self, repo: Path) -> None:
        _pushed_branch(repo, "novel", merge=False)
        proof = prove_remote_merged(repo, "origin", ["novel"], "main", _CONFIG)
        assert proof.tips == {}
        assert "not merged" in proof.problems["novel"]

    def test_a_commit_pushed_since_the_fetch_is_never_proven(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _pushed_branch(repo, "feat", merge=True)
        other = tmp_path / "other"
        _git(tmp_path, "clone", "--quiet", str(tmp_path / "remote.git"), str(other))
        _git(other, "checkout", "-q", "feat")
        _commit(other, "late")
        _git(other, "push", "--quiet", "origin", "feat")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "could not be confirmed" in proof.problems["feat"]

    def test_the_live_tip_comes_from_the_shared_remote_listing(self, repo: Path) -> None:
        # Plan 00571 Task 2.7: one ls-remote implementation (utils/remote_refs.py),
        # bounded to the judged names and run under the hook path's timeout.
        tip = _pushed_branch(repo, "feat", merge=True)
        idle = (0.0, 0.0, 0.0)
        with (
            patch.object(load_scaling, "_load_averages", return_value=idle),
            patch.object(
                remote_branch_proof, "list_remote_refs", wraps=remote_refs.list_remote_refs
            ) as spy,
        ):
            proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {"feat": tip}
        assert spy.call_count == 1
        # The same one call confirms the remote default the proof read (Plan 00626).
        assert spy.call_args.kwargs["patterns"] == ("refs/heads/feat", "refs/heads/main")
        # On an idle host the load-scaled budget is its GIT_CONTEXT floor.
        assert spy.call_args.kwargs["timeout"] == Timeout.GIT_CONTEXT

    def test_a_failed_listing_proves_nothing(self, repo: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        failed = remote_refs.RemoteRefs("origin", failure="timed out")
        with patch.object(remote_branch_proof, "list_remote_refs", return_value=failed):
            proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "could not be confirmed" in proof.problems["feat"]

    def test_a_failed_listing_names_its_real_cause(self, repo: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        failed = remote_refs.RemoteRefs("origin", failure="Permission denied (publickey)")
        with patch.object(remote_branch_proof, "list_remote_refs", return_value=failed):
            proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert "Permission denied (publickey)" in proof.problems["feat"]

    def test_a_tag_of_the_same_name_is_ambiguous(self, repo: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        _git(repo, "tag", "feat")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert "tag" in proof.problems["feat"]

    def test_no_tracking_ref_is_a_problem(self, repo: Path) -> None:
        proof = prove_remote_merged(repo, "origin", ["ghost"], "main", _CONFIG)
        assert "no remote-tracking ref" in proof.problems["ghost"]

    def test_a_line_merged_only_into_another_line_is_refused(self, repo: Path) -> None:
        _git(repo, "branch", "release/2", "main")
        _git(repo, "push", "--quiet", "origin", "release/2")
        _pushed_branch(repo, "release/1", merge=False)
        _git(repo, "checkout", "-q", "release/2")
        _git(repo, "merge", "--no-ff", "-q", "-m", "Merge release/1", "release/1")
        _git(repo, "push", "--quiet", "origin", "release/2")
        _git(repo, "checkout", "-q", "main")
        proof = prove_remote_merged(repo, "origin", ["release/1"], "main", _CONFIG)
        assert "integration line not yet merged" in proof.problems["release/1"]


class TestStaleTrackingDefaultIsNamed:
    """Issue #485: an unproven branch is judged from tracking refs as of the last fetch.

    The decision never changes (unproven stays a problem); only the text says when the
    remote default has moved since that fetch, or that it could not be checked.
    """

    def _merge_on_the_remote(self, tmp_path: Path, name: str) -> None:
        other = tmp_path / "other"
        _git(tmp_path, "clone", "--quiet", str(tmp_path / "remote.git"), str(other))
        _git(other, "merge", "--no-ff", "-q", "-m", f"Merge {name}", f"origin/{name}")
        _git(other, "push", "--quiet", "origin", "main")

    def test_a_branch_merged_after_the_fetch_names_the_differing_default(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """The remote's new tip is not in this clone, so ancestry is unknown: neutral text."""
        _pushed_branch(repo, "feat", merge=False)
        self._merge_on_the_remote(tmp_path, "feat")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["feat"]
        assert "not merged" in problem
        assert "differs from your tracking ref" in problem
        assert "`git fetch origin`" in problem
        assert "may have been merged" not in problem

    def test_a_default_known_to_have_moved_ahead_says_it_may_be_merged(self, repo: Path) -> None:
        """The live tip is a local descendant of the tracking sha: a merge since is possible."""
        _pushed_branch(repo, "feat", merge=False)
        old = _git(repo, "rev-parse", "refs/remotes/origin/main").strip()
        _git(repo, "merge", "--no-ff", "-q", "-m", "Merge feat", "feat")
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "update-ref", "refs/remotes/origin/main", old)
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["feat"]
        assert "has moved ahead since the last fetch" in problem
        assert "may have been merged there since" in problem
        assert "`git fetch origin`" in problem

    def test_a_listing_that_used_the_chain_budget_skips_the_ancestry_probe(
        self, repo: Path
    ) -> None:
        """No time left after the listing: fail closed to the neutral text, run no git probe."""
        _pushed_branch(repo, "feat", merge=False)
        old = _git(repo, "rev-parse", "refs/remotes/origin/main").strip()
        _git(repo, "merge", "--no-ff", "-q", "-m", "Merge feat", "feat")
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "update-ref", "refs/remotes/origin/main", old)
        ticks = iter([0.0, float(Timeout.CHAIN_DEADLINE_DEFAULT)])
        proof = prove_remote_merged(
            repo, "origin", ["feat"], "main", _CONFIG, clock=lambda: next(ticks)
        )
        problem = proof.problems["feat"]
        assert "differs from your tracking ref" in problem
        assert "moved ahead" not in problem

    def test_the_ancestry_probe_never_outruns_the_budget_left(self, repo: Path) -> None:
        """Each git call of the probe is bounded by what remains of the shared budget."""
        seen: list[float] = []
        real = remote_branch_proof.run_git

        def spy(directory: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            seen.append(timeout)
            return real(directory, *args, timeout=timeout)

        sha = _git(repo, "rev-parse", "HEAD").strip()
        with patch.object(remote_branch_proof, "run_git", spy):
            assert remote_branch_proof._moved_ahead(repo, sha, sha, budget=1.5) is True
        assert seen
        assert all(timeout <= 1.5 for timeout in seen)

    def test_a_default_that_moved_backwards_never_claims_a_merge(self, repo: Path) -> None:
        """The tracking sha is not an ancestor of the live tip: say only that it differs."""
        _pushed_branch(repo, "feat", merge=False)
        _commit(repo, "local-only")
        _git(repo, "update-ref", "refs/remotes/origin/main", "refs/heads/main")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["feat"]
        assert "differs from your tracking ref" in problem
        assert "`git fetch origin`" in problem
        assert "may have been merged" not in problem
        assert "moved ahead" not in problem

    def test_a_remote_without_the_default_says_so(self, repo: Path, tmp_path: Path) -> None:
        _pushed_branch(repo, "feat", merge=False)
        _git(tmp_path / "remote.git", "update-ref", "-d", "refs/heads/main")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["feat"]
        assert "not merged" in problem
        assert "origin has no `main` branch now" in problem
        assert "`git fetch origin`" in problem
        assert "could not be read" not in problem

    def test_the_shared_listing_budget_is_load_scaled_and_capped(self, repo: Path) -> None:
        _pushed_branch(repo, "novel", merge=False)
        loaded = (1000.0, 1000.0, 1000.0)
        with (
            patch.object(load_scaling, "_load_averages", return_value=loaded),
            patch.object(
                remote_branch_proof, "list_remote_refs", wraps=remote_refs.list_remote_refs
            ) as spy,
        ):
            prove_remote_merged(repo, "origin", ["novel"], "main", _CONFIG)
        assert spy.call_args.kwargs["timeout"] == Timeout.GIT_REMOTE_PROOF_LISTING_MAX

    def test_a_failed_live_check_adds_the_generic_caveat(self, repo: Path) -> None:
        _pushed_branch(repo, "novel", merge=False)
        failed = remote_refs.RemoteRefs("origin", failure="timed out")
        with patch.object(remote_branch_proof, "list_remote_refs", return_value=failed):
            proof = prove_remote_merged(repo, "origin", ["novel"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["novel"]
        assert "not merged" in problem
        assert "as of the last fetch" in problem
        assert "timed out" in problem
        assert "`git fetch origin`" in problem
        assert "has moved" not in problem

    def test_an_up_to_date_unmerged_branch_carries_no_fetch_hint(self, repo: Path) -> None:
        _pushed_branch(repo, "novel", merge=False)
        proof = prove_remote_merged(repo, "origin", ["novel"], "main", _CONFIG)
        problem = proof.problems["novel"]
        assert "not merged" in problem
        assert "fetch" not in problem

    def test_an_integration_line_merged_after_the_fetch_names_the_differing_default(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _pushed_branch(repo, "release/1", merge=False)
        self._merge_on_the_remote(tmp_path, "release/1")
        proof = prove_remote_merged(repo, "origin", ["release/1"], "main", _CONFIG)
        assert proof.tips == {}
        problem = proof.problems["release/1"]
        assert "integration line not yet merged" in problem
        assert "differs from your tracking ref" in problem

    def test_proven_and_unproven_names_share_one_live_listing(self, repo: Path) -> None:
        tip = _pushed_branch(repo, "feat", merge=True)
        _pushed_branch(repo, "novel", merge=False)
        with patch.object(
            remote_branch_proof, "list_remote_refs", wraps=remote_refs.list_remote_refs
        ) as spy:
            proof = prove_remote_merged(repo, "origin", ["feat", "novel"], "main", _CONFIG)
        assert proof.tips == {"feat": tip}
        assert "fetch" not in proof.problems["novel"]
        assert spy.call_count == 1

    def test_the_guard_never_fetches(self, repo: Path, tmp_path: Path) -> None:
        _pushed_branch(repo, "feat", merge=False)
        before = _git(repo, "rev-parse", "refs/remotes/origin/main")
        self._merge_on_the_remote(tmp_path, "feat")
        prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert _git(repo, "rev-parse", "refs/remotes/origin/main") == before


class TestPushUrlIsConfirmedToo:
    """The delete goes to the push URL; the proof must hold where the delete lands."""

    def _fork_with_other_feat(self, repo: Path, tmp_path: Path) -> Path:
        fork = tmp_path / "fork.git"
        _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(fork))
        _git(repo, "push", "--quiet", str(fork), "main")
        _git(repo, "checkout", "-q", "-b", "fork-only", "feat")
        _commit(repo, "fork-only")
        _git(repo, "push", "--quiet", str(fork), "fork-only:refs/heads/feat")
        _git(repo, "checkout", "-q", "main")
        return fork

    def test_a_push_url_whose_branch_differs_refuses(self, repo: Path, tmp_path: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        fork = self._fork_with_other_feat(repo, tmp_path)
        _git(repo, "config", "remote.origin.pushurl", str(fork))
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "push URL" in proof.problems["feat"]
        assert str(fork) not in proof.problems["feat"]

    def test_a_push_url_naming_the_same_repository_is_proven(
        self, repo: Path, tmp_path: Path
    ) -> None:
        tip = _pushed_branch(repo, "feat", merge=True)
        _git(repo, "config", "remote.origin.pushurl", (tmp_path / "remote.git").as_uri())
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {"feat": tip}

    def test_a_push_instead_of_rewrite_is_followed(self, repo: Path, tmp_path: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        fork = self._fork_with_other_feat(repo, tmp_path)
        _git(repo, "config", f"url.{fork}.pushInsteadOf", str(tmp_path / "remote.git"))
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "push URL" in proof.problems["feat"]

    def test_every_push_url_is_confirmed(self, repo: Path, tmp_path: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        fork = self._fork_with_other_feat(repo, tmp_path)
        _git(repo, "config", "--add", "remote.origin.pushurl", str(tmp_path / "remote.git"))
        _git(repo, "config", "--add", "remote.origin.pushurl", str(fork))
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "push URL" in proof.problems["feat"]

    def test_an_unreadable_push_url_refuses(self, repo: Path) -> None:
        _pushed_branch(repo, "feat", merge=True)
        _git(repo, "config", "remote.origin.pushurl", "--upload-pack=touch pwned")
        proof = prove_remote_merged(repo, "origin", ["feat"], "main", _CONFIG)
        assert proof.tips == {}
        assert "push URL" in proof.problems["feat"]
        assert not (repo / "pwned").exists()
