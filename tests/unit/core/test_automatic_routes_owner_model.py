"""The automatic delete routes follow the one owner model (real git, bare origins).

The handover sweep and the worktree reaper both ask the one delete decision: a branch
goes only when it is an ancestor of the remote default, or of a live, up-to-date remote
holder; a branch checked out in an idle, clean worktree is detached first when the
default or a pushed, declared integration line proves it, and kept when only an
ordinary holder does; protected, release, default and
active-wip branches always stay, and an unreadable ledger keeps everything.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup, branch_handover
from claude_code_hooks_daemon.core.active_wip import (
    ActiveWipError,
    WriteResult,
    active_wip_entries,
    add_active_wip,
)
from claude_code_hooks_daemon.core.branch_cleanup import (
    clean_sweep,
    cleanup_after_merge,
    clear_release_ledger,
    delete_if_merged,
    release_kept_branch,
)
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision, detach_for_delete
from claude_code_hooks_daemon.core.branch_handover import (
    WORKTREE_GRACE_SECONDS,
    HandoverRemoval,
    handed_over,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.branch_inventory import Pool, build_inventory
from claude_code_hooks_daemon.core.branch_sweep import ledger_extra, pool_count
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.core.worktree_reaping import (
    CommitVerdict,
    LandedProof,
    landed_proof_fn,
)
from tests.support.commit_refusal import assert_commits_refused
from tests.support.git_fixtures import content_tree

_CONFIG = BranchesConfig()
_LATER = time.time() + 2 * WORKTREE_GRACE_SECONDS
_TARGETS = ("refs/remotes/origin/main", "main")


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


def _sweep(repo: Path) -> HandoverRemoval:
    found = handed_over(repo, _CONFIG, "main")
    return remove_handed_over(
        repo, _CONFIG, "main", found, now=_LATER, live_check=lambda _name, _tree: None
    )


def _reap_proof(repo: Path, name: str) -> LandedProof | CommitVerdict | None:
    return landed_proof_fn(repo, _TARGETS, config=_CONFIG)(name)


class TestUnmergedReleaseLine:
    """The shape that lost a release line: unmerged release/x, a fix on it, release/x checked out."""

    @pytest.fixture
    def shaped(self, repo: Path) -> Path:
        _commit(repo, "release/x", "main", "release work")
        _push(repo, "release/x")
        _commit(repo, "fix", "release/x", "fix on the release")
        _push(repo, "fix")
        _tree(repo, "release/x")
        return repo

    def test_the_handover_sweep_leaves_everything_intact(self, shaped: Path) -> None:
        _sweep(shaped)

        assert _has(shaped, "release/x")
        assert _has(shaped, "fix")
        assert _on_remote(shaped, "release/x")
        assert _on_remote(shaped, "fix")

    def test_the_reaper_proves_neither_branch(self, shaped: Path) -> None:
        # A refusal may carry the decision's words (a CommitVerdict with a reason); never a proof.
        assert_commits_refused(_reap_proof(shaped, "release/x"))
        assert_commits_refused(_reap_proof(shaped, "fix"))


class TestHolderProof:
    def _held(self, repo: Path) -> None:
        _commit(repo, "feat", "main", "feat work")
        _push(repo, "feat")
        _commit(repo, "feature", "feat", "more work on top")
        _push(repo, "feature")

    def test_a_branch_merged_into_an_up_to_date_remote_holder_is_deleted_locally(
        self, repo: Path
    ) -> None:
        self._held(repo)

        removal = _sweep(repo)

        assert "feat" in removal.local
        assert not _has(repo, "feat")
        assert _has(repo, "feature")
        assert _on_remote(repo, "feat"), "a holder never proves a REMOTE delete"

    def test_a_stale_holder_proves_nothing(self, repo: Path) -> None:
        self._held(repo)
        # The remote's holder moves on without this clone fetching it.
        other = repo.parent / "other"
        _git(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
        _git(other, "config", "user.email", "t@example.com")
        _git(other, "config", "user.name", "t")
        _git(other, "checkout", "-q", "-B", "feature", "origin/main")
        _git(other, "commit", "-q", "--allow-empty", "-m", "rewritten")
        _git(other, "push", "-q", "--force", "origin", "feature")

        removal = _sweep(repo)

        assert removal.local == ()
        assert _has(repo, "feat")

    def test_a_holder_proven_branch_checked_out_anywhere_is_refused(self, repo: Path) -> None:
        self._held(repo)
        tree = _tree(repo, "feat")

        removal = _sweep(repo)

        assert removal.local == ()
        assert _has(repo, "feat")
        assert tree.exists()


class TestDefaultProofAndCheckout:
    def test_an_idle_clean_default_proven_worktree_is_detached_then_deleted(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")
        _tree(repo, "done")
        detached: list[str] = []
        real = detach_for_delete

        def spy(repo_path: Path, decision: DeleteDecision) -> str | None:
            detached.append(decision.name)
            return real(repo_path, decision)

        monkeypatch.setattr(branch_handover, "detach_for_delete", spy)

        removal = _sweep(repo)

        assert detached == ["done"]
        assert "done" in removal.local
        assert not _has(repo, "done")

    def test_a_dirty_default_proven_worktree_is_kept(self, repo: Path) -> None:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")
        tree = _tree(repo, "done")
        (tree / "scratch.txt").write_text("unsaved\n")

        removal = _sweep(repo)

        assert "done" not in removal.local
        assert _has(repo, "done")
        assert (tree / "scratch.txt").exists()

    def test_the_reaper_proves_a_default_merged_branch(self, repo: Path) -> None:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")

        proof = _reap_proof(repo, "done")

        assert proof is not None


class TestLedgeredBranchSurvives:
    @pytest.fixture
    def ledgered(self, repo: Path) -> Path:
        _commit(repo, "wip", "main", "wip work")
        _push(repo, "wip")
        _merge_into_main(repo, "wip")
        add_active_wip(repo, "wip", "seat-a", "still being worked on")
        return repo

    def test_the_handover_sweep_keeps_it(self, ledgered: Path) -> None:
        removal = _sweep(ledgered)

        assert "wip" not in removal.local
        assert "wip" not in removal.remote
        assert _has(ledgered, "wip")
        assert _on_remote(ledgered, "wip")

    def test_the_reaper_does_not_prove_it(self, ledgered: Path) -> None:
        assert _reap_proof(ledgered, "wip") is None


class TestLedgerUnavailable:
    @pytest.fixture
    def merged(self, repo: Path) -> Path:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")
        _git(repo, "remote", "set-url", "origin", str(repo.parent / "missing.git"))
        return repo

    def test_the_reaper_refuses_when_the_ledger_cannot_be_read(self, merged: Path) -> None:
        assert _reap_proof(merged, "done") is None

    def test_the_handover_sweep_deletes_nothing(self, merged: Path) -> None:
        removal = _sweep(merged)

        assert removal.local == ()
        assert _has(merged, "done")

    def test_the_cleanup_deletes_nothing(self, merged: Path) -> None:
        report = delete_if_merged(merged, "done", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert "could not be read" in report.skipped[0]
        assert _has(merged, "done")

    def test_the_bulk_clean_deletes_nothing(self, merged: Path) -> None:
        report = clean_sweep(merged, _CONFIG, dry_run=False, live_check=_idle)

        assert report.deleted == ()
        assert _has(merged, "done")


def _idle(_name: str, _tree: Path | None) -> str | None:
    return None


def _other_processes() -> dict[int, Path]:
    """A readable process table with nothing inside any worktree."""
    return {1: Path("/")}


class TestCleanupRoutesKeepThe0450Shape:
    @pytest.fixture
    def shaped(self, repo: Path) -> Path:
        _commit(repo, "release/x", "main", "release work")
        _push(repo, "release/x")
        _commit(repo, "fix", "release/x", "fix on the release")
        _push(repo, "fix")
        _tree(repo, "release/x")
        return repo

    def test_every_cleanup_route_leaves_everything_intact(self, shaped: Path) -> None:
        for name in ("release/x", "fix"):
            report = delete_if_merged(shaped, name, config=_CONFIG, default="main")
            assert report.deleted == ()
        clean_sweep(shaped, _CONFIG, dry_run=False, live_check=_idle)

        assert _has(shaped, "release/x")
        assert _has(shaped, "fix")
        assert _on_remote(shaped, "release/x")
        assert _on_remote(shaped, "fix")


class TestCleanupHolderProof:
    def _held(self, repo: Path) -> None:
        _commit(repo, "feat", "main", "feat work")
        _push(repo, "feat")
        _commit(repo, "feature", "feat", "more work on top")
        _push(repo, "feature")

    def test_a_branch_held_by_an_up_to_date_remote_branch_is_deleted_locally(
        self, repo: Path
    ) -> None:
        self._held(repo)

        report = delete_if_merged(repo, "feat", config=_CONFIG, default="main")

        assert report.deleted == ("feat",)
        assert not _has(repo, "feat")
        assert _has(repo, "feature")
        assert _on_remote(repo, "feat")

    def test_a_stale_holder_proves_nothing(self, repo: Path) -> None:
        self._held(repo)
        other = repo.parent / "other"
        _git(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
        _git(other, "config", "user.email", "t@example.com")
        _git(other, "config", "user.name", "t")
        _git(other, "checkout", "-q", "-B", "feature", "origin/main")
        _git(other, "commit", "-q", "--allow-empty", "-m", "rewritten")
        _git(other, "push", "-q", "--force", "origin", "feature")

        report = delete_if_merged(repo, "feat", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert _has(repo, "feat")

    def test_a_holder_proven_branch_checked_out_in_a_worktree_is_kept(self, repo: Path) -> None:
        self._held(repo)
        _tree(repo, "feat")

        report = delete_if_merged(repo, "feat", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert _has(repo, "feat")


class TestIdleDefaultProvenWorktree:
    def test_the_branch_is_detached_then_deleted_and_the_worktree_stays(self, repo: Path) -> None:
        _commit(repo, "done", "main", "done work")
        _push(repo, "done")
        _merge_into_main(repo, "done")
        tree = _tree(repo, "done")

        note = release_kept_branch(
            repo, tree, config=_CONFIG, default="main", process_cwds=_other_processes
        )

        assert note is not None
        assert not _has(repo, "done")
        assert tree.exists()
        assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"

    def test_a_holder_proven_branch_is_not_detached(self, repo: Path) -> None:
        _commit(repo, "feat", "main", "feat work")
        _push(repo, "feat")
        _commit(repo, "feature", "feat", "more work on top")
        _push(repo, "feature")
        tree = _tree(repo, "feat")

        note = release_kept_branch(
            repo, tree, config=_CONFIG, default="main", process_cwds=_other_processes
        )

        assert note is None
        assert _has(repo, "feat")
        assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "feat"


_LINES = BranchesConfig(integration_lines=["release/*"])


class TestIdleLineProvenWorktree:
    """A fix merged into the pushed, declared line is finished work (owner ruling Q33)."""

    @pytest.fixture
    def line_held(self, repo: Path) -> Path:
        _commit(repo, "fix", "main", "fix work")
        _push(repo, "fix")
        _commit(repo, "release/1", "fix", "the batch moves on")
        _push(repo, "release/1")
        return _tree(repo, "fix")

    def test_the_kept_worktree_release_detaches_and_deletes(
        self, repo: Path, line_held: Path
    ) -> None:
        note = release_kept_branch(
            repo, line_held, config=_LINES, default="main", process_cwds=_other_processes
        )

        assert note is not None
        assert not _has(repo, "fix")
        assert line_held.exists()
        assert _git(line_held, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"

    def test_an_undeclared_line_keeps_the_worktree_branch(
        self, repo: Path, line_held: Path
    ) -> None:
        note = release_kept_branch(
            repo, line_held, config=_CONFIG, default="main", process_cwds=_other_processes
        )

        assert note is None
        assert _has(repo, "fix")
        assert _git(line_held, "rev-parse", "--abbrev-ref", "HEAD") == "fix"

    def test_the_handover_sweep_detaches_and_deletes(self, repo: Path, line_held: Path) -> None:
        found = handed_over(repo, _LINES, "main")
        removal = remove_handed_over(
            repo, _LINES, "main", found, now=_LATER, live_check=lambda _name, _tree: None
        )

        assert "fix" in removal.local, removal.kept
        assert not _has(repo, "fix")


class TestLedgeredBranchSurvivesTheCleanupRoutes:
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

    def test_the_cleanup_keeps_it(self, ledgered: Path) -> None:
        report = delete_if_merged(ledgered, "wip", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert "active wip" in report.skipped[0]
        assert _has(ledgered, "wip")

    def test_the_bulk_clean_keeps_it(self, ledgered: Path) -> None:
        report = clean_sweep(ledgered, _CONFIG, dry_run=False, live_check=_idle)

        assert report.deleted == ()
        assert _has(ledgered, "wip")

    def test_the_cleanup_after_a_merge_keeps_it(self, ledgered: Path) -> None:
        report = cleanup_after_merge(
            ledgered, ["wip"], config=_CONFIG, target="main", mode="act", default="main"
        )

        assert report.deleted == ()
        assert _has(ledgered, "wip")

    def test_the_release_of_a_kept_worktree_keeps_it(self, ledgered: Path) -> None:
        tree = _tree(ledgered, "wip")

        note = release_kept_branch(
            ledgered, tree, config=_CONFIG, default="main", process_cwds=_other_processes
        )

        assert note is None
        assert _has(ledgered, "wip")

    def test_the_idle_reaper_keeps_its_worktree(self, ledgered: Path) -> None:
        tree = ledgered.parent / "agent-wip"
        _git(ledgered, "worktree", "add", "-q", str(tree), "wip")

        removal = reap_idle_agent_worktrees(
            ledgered,
            _CONFIG,
            "main",
            keep=(),
            process_cwds=_other_processes,
            now=_LATER,
            untracked=ledgered.parent / "untracked",
        )

        assert removal.worktrees == ()
        assert tree.exists()

    def test_the_sweep_keeps_it(self, ledgered: Path) -> None:
        removal = _sweep(ledgered)

        assert "wip" not in removal.local
        assert _has(ledgered, "wip")


class TestPoolCountChargesTheLedger:
    def test_a_ledgered_branch_outside_the_open_pool_adds_to_the_open_count(
        self, repo: Path
    ) -> None:
        _commit(repo, "wip", "main", "wip work")
        _push(repo, "wip")
        _merge_into_main(repo, "wip")
        add_active_wip(repo, "wip", "seat-a", "still being worked on")
        inventory = build_inventory(repo, _CONFIG)

        assert ledger_extra(inventory) == 1
        assert pool_count(inventory, Pool.OPEN) == 1

    def test_a_branch_already_in_the_open_pool_is_not_charged_twice(self, repo: Path) -> None:
        _commit(repo, "open", "main", "unmerged work")
        _push(repo, "open")
        add_active_wip(repo, "open", "seat-a", "still being worked on")
        inventory = build_inventory(repo, _CONFIG)

        assert ledger_extra(inventory) == 0

    def test_without_a_ledger_nothing_is_added(self, repo: Path) -> None:
        assert ledger_extra(build_inventory(repo, _CONFIG)) == 0


class TestReleaseLedgerEntry:
    def test_the_entry_of_a_deleted_release_branch_is_cleared(self, repo: Path) -> None:
        add_active_wip(repo, "release/1.0", "seat-a", "cutting the release")

        note = clear_release_ledger(repo, _CONFIG, "release/1.0")

        assert note is None
        assert all(e.branch != "release/1.0" for e in active_wip_entries(repo))

    def test_a_branch_that_is_not_ledgered_is_no_failure(self, repo: Path) -> None:
        assert clear_release_ledger(repo, _CONFIG, "release/1.0") is None

    def test_another_branch_is_left_alone(self, repo: Path) -> None:
        add_active_wip(repo, "wip", "seat-a", "still being worked on")

        assert clear_release_ledger(repo, _CONFIG, "wip") is None
        assert [e.branch for e in active_wip_entries(repo)] == ["wip"]

    def test_a_failing_ledger_write_is_reported_and_never_raises(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*_args: object, **_kwargs: object) -> object:
            raise ActiveWipError("the ledger cannot be written")

        monkeypatch.setattr(branch_cleanup, "clear_active_wip", broken)

        note = clear_release_ledger(repo, _CONFIG, "release/1.0")

        assert note is not None
        assert "release/1.0" in note
        assert "cannot be written" in note

    def test_a_refused_push_is_reported(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        refused = WriteResult(False, "the remote refused it", "retry it")
        monkeypatch.setattr(branch_cleanup, "clear_active_wip", lambda *_a, **_k: refused)

        note = clear_release_ledger(repo, _CONFIG, "release/1.0")

        assert note is not None
        assert "the remote refused it" in note
