"""The agent-typed delete routes follow the one owner model (real git, bare origins).

``delete-branch`` (local and ``--remote-only``), the sweep's typed delete, the guard on a
typed ``git branch -D`` / ``git push --delete`` and the human-approved delete all ask the
one delete decision: a branch goes only when it is an ancestor of the remote default or
of a live, up-to-date holder; a holder never proves a remote delete unless it is a
release or integration line; and an active-wip branch stays, ledger unreadable included.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_approved_delete, branch_cleanup
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep, delete_remote_branches
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    _force_removal_note,
    _remote_delete_note,
)
from claude_code_hooks_daemon.utils.human_approval import (
    ApprovalCite,
    VerifiedLine,
    VerifyFailure,
)
from tests.support.git_fixtures import content_tree

_CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _has(repo: Path, name: str) -> bool:
    found = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return found.returncode == 0


def _on_remote(repo: Path, name: str) -> bool:
    return bool(_git(repo, "ls-remote", "--heads", "origin", name))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    (root / ".claude" / "hooks-daemon").mkdir(parents=True)
    return root


def _commit(repo: Path, name: str, base: str, message: str) -> str:
    tree = content_tree(repo, _git(repo, "rev-parse", f"{base}^{{tree}}"))
    tip = _git(repo, "commit-tree", tree, "-p", _git(repo, "rev-parse", base), "-m", message)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    return tip


def _push(repo: Path, name: str) -> None:
    _git(repo, "push", "-q", "origin", f"{name}:{name}")


def _merge_into_main(repo: Path, name: str) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")


def _tree(repo: Path, name: str) -> Path:
    path = repo.parent / f"wt-{name.replace('/', '-')}"
    _git(repo, "worktree", "add", "-q", str(path), name)
    return path


def _typed(repo: Path, *names: str, remote: bool = False) -> int:
    """``hooks-daemon delete-branch`` over ``names`` (``--remote-only`` when ``remote``)."""
    args = argparse.Namespace(
        branches=list(names),
        protected_ref=None,
        dry_run=False,
        remote_only=remote,
        approval=None,
        format="text",
        project_root=repo,
    )
    return cmd_delete_branch(args)


def _stack(repo: Path, base: str, name: str) -> None:
    """``name`` on top of ``base``, pushed."""
    _commit(repo, name, base, f"work of {name}")
    _push(repo, name)


def _published_feature(repo: Path) -> None:
    """``feat`` pushed on top of ``a`` (pushed), so ``a`` is an ancestor of ``feat``."""
    _commit(repo, "a", "main", "a work")
    _push(repo, "a")
    _stack(repo, "a", "feat")


class TestUnmergedReleaseLine:
    """The shape that lost a release line: unmerged release/x, a fix on it, release/x checked out."""

    @pytest.fixture
    def shaped(self, repo: Path) -> Path:
        _commit(repo, "release/x", "main", "release work")
        _push(repo, "release/x")
        _stack(repo, "release/x", "fix")
        _tree(repo, "release/x")
        return repo

    def test_delete_branch_remote_only_removes_neither(self, shaped: Path) -> None:
        assert _typed(shaped, "release/x", "fix", remote=True) == 1

        for name in ("release/x", "fix"):
            assert _has(shaped, name)
            assert _on_remote(shaped, name)

    def test_delete_branch_local_keeps_the_checked_out_line_and_its_remote_copies(
        self, shaped: Path
    ) -> None:
        # GitHub #817: the fix's own live remote copy at exactly its tip proves a LOCAL
        # delete, so it goes locally (partial refusal: release/x is checked out). Neither
        # remote copy is touched.
        assert _typed(shaped, "release/x", "fix") == 1

        assert _has(shaped, "release/x")
        assert not _has(shaped, "fix")
        for name in ("release/x", "fix"):
            assert _on_remote(shaped, name)

    def test_the_guard_denies_the_local_force_delete_of_the_fix(self, shaped: Path) -> None:
        verdict = _force_removal_note("git branch -D fix", shaped, _CONFIG, "fallback")

        assert verdict is not None

    def test_the_guard_denies_the_remote_delete_of_both(self, shaped: Path) -> None:
        note = _remote_delete_note("git push origin --delete release/x fix", shaped, _CONFIG)

        assert note is not None


def _without_own_copy_proof(repo: Path) -> None:
    """Take the own-copy proof (GitHub #817) away from ``a`` and ``feat`` of a published feature.

    ``a``'s remote copy is deleted and ``feat`` gains a local-only commit, so neither
    branch's own live copy sits at its tip and only a holder could prove either.
    """
    _git(repo, "push", "-q", "origin", "--delete", "a")
    _commit(repo, "feat", "feat", "local only")


class TestHolderInTheBatch:
    def test_a_holder_named_in_the_batch_proves_nothing(self, repo: Path) -> None:
        _published_feature(repo)
        _without_own_copy_proof(repo)

        assert _typed(repo, "a", "feat") == 1

        assert _has(repo, "a")
        assert _has(repo, "feat")

    def test_mutual_holders_prove_nothing_for_a_remote_delete(self, repo: Path) -> None:
        _commit(repo, "p", "main", "same work")
        _git(repo, "branch", "q", "p")
        _push(repo, "p")
        _push(repo, "q")

        assert _typed(repo, "p", "q", remote=True) == 1

        assert _on_remote(repo, "p")
        assert _on_remote(repo, "q")

    def test_mutual_copies_prove_only_the_local_delete(self, repo: Path) -> None:
        # GitHub #817: each branch's own live copy is at its tip, so the local delete goes
        # and both remote copies stay.
        _commit(repo, "p", "main", "same work")
        _git(repo, "branch", "q", "p")
        _push(repo, "p")
        _push(repo, "q")

        assert _typed(repo, "p", "q") == 0

        assert not _has(repo, "p")
        assert not _has(repo, "q")
        assert _on_remote(repo, "p")
        assert _on_remote(repo, "q")

    def test_the_guard_judges_the_whole_batch(self, repo: Path) -> None:
        _published_feature(repo)

        verdict = _force_removal_note("git branch -D a feat", repo, _CONFIG, "fallback")

        assert verdict is not None


class TestMergedIntoAFeatureBranch:
    @pytest.fixture
    def stacked(self, repo: Path) -> Path:
        _published_feature(repo)
        return repo

    def test_the_typed_local_delete_goes(self, stacked: Path) -> None:
        assert _typed(stacked, "a") == 0

        assert not _has(stacked, "a")
        assert _has(stacked, "feat")

    def test_the_typed_remote_delete_is_refused(self, stacked: Path) -> None:
        assert _typed(stacked, "a", remote=True) == 1

        assert _on_remote(stacked, "a")

    def test_the_guard_refuses_the_typed_local_force_delete_and_names_delete_branch(
        self, stacked: Path
    ) -> None:
        verdict = _force_removal_note("git branch -D a", stacked, _CONFIG, "fallback")

        assert verdict is not None
        assert "delete-branch" in verdict.note

    def test_the_guard_denies_the_remote_delete(self, stacked: Path) -> None:
        assert _remote_delete_note("git push origin --delete a", stacked, _CONFIG) is not None


class TestMergedIntoAReleaseLine:
    @pytest.fixture
    def stacked(self, repo: Path) -> Path:
        _commit(repo, "a", "main", "a work")
        _push(repo, "a")
        _stack(repo, "a", "release/y")
        return repo

    def test_the_typed_remote_delete_goes(self, stacked: Path) -> None:
        assert _typed(stacked, "a", remote=True) == 0

        assert not _on_remote(stacked, "a")
        assert _on_remote(stacked, "release/y")

    def test_the_guard_refuses_the_typed_remote_delete_and_names_the_leased_route(
        self, stacked: Path
    ) -> None:
        note = _remote_delete_note("git push origin --delete a", stacked, _CONFIG)

        assert note is not None
        assert "Not run: a typed remote branch delete of `a`" in note
        assert "delete-branch" in note
        assert "--remote-only" in note
        assert _on_remote(stacked, "a")

    def test_the_leased_route_allows_it_once_the_release_line_is_merged_into_the_default(
        self, stacked: Path
    ) -> None:
        _merge_into_main(stacked, "release/y")

        assert _typed(stacked, "a", remote=True) == 0

        assert not _on_remote(stacked, "a")


class TestStaleHolder:
    def test_a_holder_moved_on_the_remote_proves_nothing(self, repo: Path) -> None:
        _published_feature(repo)
        other = repo.parent / "other"
        _git(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
        _git(other, "config", "user.email", "t@example.com")
        _git(other, "config", "user.name", "t")
        _git(other, "config", "commit.gpgsign", "false")
        _git(other, "checkout", "-q", "feat")
        _git(other, "commit", "-q", "--allow-empty", "-m", "moved on")
        _git(other, "push", "-q", "origin", "feat")
        _git(repo, "push", "-q", "origin", "--delete", "a")

        assert _typed(repo, "a") == 1

        assert _has(repo, "a")


class TestHolderProvenAndCheckedOut:
    def test_a_branch_checked_out_in_a_worktree_is_kept(self, repo: Path) -> None:
        _published_feature(repo)
        _tree(repo, "a")

        assert _typed(repo, "a") == 1

        assert _has(repo, "a")


class TestLedgeredBranch:
    @pytest.fixture(autouse=True)
    def _ledger_not_cleared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """These tests probe the ledger refusal itself, so the clear-on-merge step is off."""
        monkeypatch.setattr(branch_cleanup, "clear_merged_ledger_entries", lambda *_a, **_k: [])

    @pytest.fixture
    def ledgered(self, repo: Path) -> Path:
        _commit(repo, "wip", "main", "wip work")
        _push(repo, "wip")
        _merge_into_main(repo, "wip")
        add_active_wip(repo, "wip", "seat-a", "still being worked on")
        return repo

    def test_delete_branch_keeps_it_locally(self, ledgered: Path) -> None:
        assert _typed(ledgered, "wip") == 1

        assert _has(ledgered, "wip")

    def test_delete_branch_keeps_it_on_the_remote(self, ledgered: Path) -> None:
        assert _typed(ledgered, "wip", remote=True) == 1

        assert _on_remote(ledgered, "wip")

    def test_the_sweep_keeps_it(self, ledgered: Path) -> None:
        clean_sweep(ledgered, _CONFIG, dry_run=False, live_check=lambda _n, _t: None)
        report = delete_remote_branches(ledgered, _CONFIG, "main", ["wip"])

        assert _has(ledgered, "wip")
        assert report.deleted_remote == ()
        assert _on_remote(ledgered, "wip")

    def test_the_guard_denies_the_local_force_delete(self, ledgered: Path) -> None:
        assert _force_removal_note("git branch -D wip", ledgered, _CONFIG, "fallback") is not None

    def test_the_guard_denies_the_remote_delete(self, ledgered: Path) -> None:
        assert _remote_delete_note("git push origin --delete wip", ledgered, _CONFIG) is not None

    def test_the_approved_delete_refuses_it_even_with_approval(self, ledgered: Path) -> None:
        tip = _git(ledgered, "rev-parse", "wip")

        def never_read(_cite: ApprovalCite) -> VerifiedLine | VerifyFailure:
            raise AssertionError("the approval must not be consulted for a ledgered branch")

        with pytest.raises(branch_approved_delete.ApprovalRefusedError, match="active wip"):
            branch_approved_delete.delete_approved_unmerged(
                ledgered,
                _CONFIG,
                "main",
                "wip",
                tip=tip,
                cite=ApprovalCite(team="t", event_id="$" + "a" * 42),
                read_line=never_read,
                ledger=branch_approved_delete.approval_ledger(ledgered.parent),
            )
        assert _on_remote(ledgered, "wip")


class TestLedgerUnavailable:
    @pytest.fixture
    def merged(self, repo: Path) -> Path:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")
        _git(repo, "remote", "set-url", "origin", str(repo.parent / "missing.git"))
        return repo

    def test_delete_branch_refuses(self, merged: Path) -> None:
        assert _typed(merged, "done") == 1

        assert _has(merged, "done")

    def test_the_guard_denies_the_local_force_delete(self, merged: Path) -> None:
        assert _force_removal_note("git branch -D done", merged, _CONFIG, "fallback") is not None
