"""A lossless removal re-reads its proof and refuses on any change (Plan 00646 Task 2.2)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    reap_worktree,
)
from claude_code_hooks_daemon.core.worktree_verdict import (
    WorktreeProof,
    proof_change,
    read_proof,
)


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def worktree(tmp_path: Path) -> tuple[Path, Path]:
    """``(main checkout, linked worktree)`` on a branch at the base tip."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / "base.txt").write_text("base\n", encoding="utf-8")
    _git(main, "add", "base.txt")
    _git(main, "commit", "-q", "-m", "base")
    path = main / ".claude" / "worktrees" / "agent-aaa-111"
    _git(main, "worktree", "add", "-q", "-b", "agent-aaa-111", str(path))
    return main, path


def _state(path: Path) -> WorktreeState:
    return WorktreeState(
        name=path.name,
        path=path,
        branch="agent-aaa-111",
        uncommitted_paths=(),
        commits_ahead_of_base=0,
        unlanded_patches=0,
        live_process_pids=(),
        age_seconds=MINIMUM_AGE_SECONDS + 1,
    )


class TestTheProof:
    def test_it_holds_the_tip_the_changes_and_the_untracked_set(
        self, worktree: tuple[Path, Path]
    ) -> None:
        _main, path = worktree
        (path / "base.txt").write_text("edited\n", encoding="utf-8")
        (path / "new.txt").write_text("new\n", encoding="utf-8")
        proof = read_proof(path)
        assert proof is not None
        assert proof.tip == _git(path, "rev-parse", "HEAD").strip()
        assert proof.changed == (" M base.txt",)
        assert proof.untracked == ("?? new.txt",)

    def test_an_unreadable_tree_has_no_proof(self, tmp_path: Path) -> None:
        assert read_proof(tmp_path / "missing") is None

    def test_describe_names_the_tip_and_the_counts(self, worktree: tuple[Path, Path]) -> None:
        _main, path = worktree
        proof = read_proof(path)
        assert proof is not None
        assert proof.describe() == f"tip {proof.tip[:12]}, 0 changed, 0 untracked"

    def test_nothing_changed_is_no_change(self, worktree: tuple[Path, Path]) -> None:
        _main, path = worktree
        assert proof_change(read_proof(path), read_proof(path)) is None

    def test_a_new_commit_is_a_change_of_tip(self, worktree: tuple[Path, Path]) -> None:
        _main, path = worktree
        before = read_proof(path)
        _git(path, "commit", "-q", "--allow-empty", "-m", "more")
        change = proof_change(before, read_proof(path))
        assert change is not None
        assert "tip" in change

    def test_a_new_untracked_file_is_a_change_of_the_untracked_set(
        self, worktree: tuple[Path, Path]
    ) -> None:
        _main, path = worktree
        before = read_proof(path)
        (path / "late.txt").write_text("late\n", encoding="utf-8")
        change = proof_change(before, read_proof(path))
        assert change is not None
        assert "untracked" in change

    def test_an_edit_to_a_tracked_file_is_a_change_of_status(
        self, worktree: tuple[Path, Path]
    ) -> None:
        _main, path = worktree
        before = read_proof(path)
        (path / "base.txt").write_text("edited\n", encoding="utf-8")
        change = proof_change(before, read_proof(path))
        assert change is not None
        assert "changed" in change

    def test_a_proof_that_cannot_be_read_again_is_a_change(
        self, worktree: tuple[Path, Path]
    ) -> None:
        _main, path = worktree
        change = proof_change(read_proof(path), None)
        assert change is not None
        assert "could not be read" in change

    def test_a_proof_value_compares_by_content(self) -> None:
        assert WorktreeProof("a", (), ()) == WorktreeProof("a", (), ())


class TestARemovalReReadsItsProof:
    def test_no_change_removes_and_the_audit_line_names_the_proof(
        self, worktree: tuple[Path, Path]
    ) -> None:
        main, path = worktree
        proof = read_proof(path)
        assert proof is not None
        outcome = reap_worktree(main, _state(path), blockers_fn=lambda _p: (), proof=proof)
        assert outcome.removed
        assert f"proof: {proof.describe()}" in outcome.detail
        assert not path.exists()

    def test_a_write_between_the_proof_and_the_removal_refuses(
        self, worktree: tuple[Path, Path]
    ) -> None:
        main, path = worktree
        proof = read_proof(path)
        assert proof is not None

        def blockers_then_write(_path: Path) -> tuple[str, ...]:
            # The blockers read says nothing is in the way; the file lands right after it.
            (path / "late.txt").write_text("late\n", encoding="utf-8")
            return ()

        outcome = reap_worktree(main, _state(path), blockers_fn=blockers_then_write, proof=proof)
        assert not outcome.removed
        assert outcome.blocked
        assert "proof" in outcome.detail
        assert "untracked" in outcome.detail
        assert (path / "late.txt").read_text(encoding="utf-8") == "late\n"

    def test_a_commit_between_the_proof_and_the_removal_refuses(
        self, worktree: tuple[Path, Path]
    ) -> None:
        main, path = worktree
        proof = read_proof(path)
        assert proof is not None

        def blockers_then_commit(_path: Path) -> tuple[str, ...]:
            _git(path, "commit", "-q", "--allow-empty", "-m", "late work")
            return ()

        outcome = reap_worktree(main, _state(path), blockers_fn=blockers_then_commit, proof=proof)
        assert outcome.blocked
        assert path.exists()
        assert "agent-aaa-111" in _git(main, "branch", "--list", "agent-aaa-111")

    def test_a_dry_run_reads_no_proof(self, worktree: tuple[Path, Path]) -> None:
        main, path = worktree
        outcome = reap_worktree(
            main, _state(path), blockers_fn=lambda _p: (), dry_run=True, proof=None
        )
        assert outcome.detail.startswith("would remove")
