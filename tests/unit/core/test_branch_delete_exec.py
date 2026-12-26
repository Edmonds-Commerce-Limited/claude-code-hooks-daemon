"""The one delete executor: a conditional ref update, so a moved tip is never lost.

Real git with a bare origin. The decision proves a branch at ONE commit; the executor
deletes it only while it is still that commit, so a commit landing between the proof and
the delete keeps the branch (local and remote alike).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_delete_exec as exec_module
from claude_code_hooks_daemon.core.branch_delete_exec import (
    PushFailureKind,
    PushRefusal,
    delete_local_branch,
    delete_proven_ref,
    push_leased_deletes,
)

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return stdout; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _branches(repo: Path) -> set[str]:
    return set(git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _commit(repo: Path, filename: str) -> str:
    (repo / filename).write_text(filename)
    git(repo, "add", filename)
    git(repo, "commit", "-m", f"add {filename}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone of a bare origin with ``main`` and a pushed branch ``topic``."""
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(origin)],
        env=_ENV,
        check=True,
        capture_output=True,
    )
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    git(work, "checkout", "-B", "main")
    _commit(work, "base.txt")
    git(work, "push", "-u", "origin", "main")
    git(work, "checkout", "-b", "topic")
    _commit(work, "t.txt")
    git(work, "push", "-u", "origin", "topic")
    git(work, "checkout", "main")
    return work


def test_deletes_the_branch_at_the_proven_tip_and_its_config(repo: Path) -> None:
    proven = git(repo, "rev-parse", "topic")
    assert delete_local_branch(repo, "topic", proven) is None
    assert "topic" not in _branches(repo)
    listing = subprocess.run(
        ["git", "config", "--local", "--get-regexp", r"^branch\.topic\."],
        cwd=repo,
        env=_ENV,
        capture_output=True,
        text=True,
        check=False,
    )
    assert listing.stdout == ""


def test_a_tip_that_moved_after_the_proof_keeps_the_branch(repo: Path) -> None:
    proven = git(repo, "rev-parse", "topic")
    git(repo, "checkout", "topic")
    moved = _commit(repo, "late.txt")
    git(repo, "checkout", "main")
    reason = delete_local_branch(repo, "topic", proven)
    assert reason is not None
    assert git(repo, "rev-parse", "topic") == moved


def test_a_branch_checked_out_in_a_worktree_is_kept(repo: Path, tmp_path: Path) -> None:
    proven = git(repo, "rev-parse", "topic")
    git(repo, "worktree", "add", str(tmp_path / "wt"), "topic")
    assert delete_local_branch(repo, "topic", proven) is not None
    assert "topic" in _branches(repo)


def test_a_missing_branch_is_reported(repo: Path) -> None:
    assert delete_local_branch(repo, "nope", "1" * 40) is not None


def _leave_lock(repo: Path, ref: str, age: int) -> Path:
    lock = repo / ".git" / f"{ref}.lock"
    lock.touch()
    then = time.time() - age
    os.utime(lock, (then, then))
    return lock


def test_a_leftover_lock_is_named_with_its_age_and_kept(repo: Path) -> None:
    tip = git(repo, "rev-parse", "topic")
    lock = _leave_lock(repo, "refs/heads/topic", 3 * 3600)

    refusal = exec_module.delete_local_branch(repo, "topic", tip) or ""

    assert "topic was not deleted" in refusal
    assert str(lock) in refusal
    assert "3 hours old" in refusal
    assert "still running" in refusal
    assert lock.exists()
    assert "topic" in _branches(repo)


def test_a_leftover_lock_on_another_ref_is_named_too(repo: Path) -> None:
    tip = git(repo, "rev-parse", "topic")
    git(repo, "update-ref", "refs/remotes/gone/topic", tip)
    lock = _leave_lock(repo, "refs/remotes/gone/topic", 90)

    refusal = delete_proven_ref(repo, "refs/remotes/gone/topic", tip) or ""

    assert str(lock) in refusal
    assert "1 minute old" in refusal
    assert lock.exists()


def test_a_refusal_without_a_lock_names_none(repo: Path) -> None:
    refusal = exec_module.delete_local_branch(repo, "topic", "1" * 40) or ""

    assert "topic was not deleted" in refusal
    assert "lock file" not in refusal


class TestDeleteProvenRef:
    """GitHub #1035: the executor owns a proven non-branch ref delete too."""

    _REF = "refs/remotes/backup/x"

    def test_a_plain_ref_goes_at_its_proven_tip(self, repo: Path) -> None:
        tip = git(repo, "rev-parse", "main")
        git(repo, "update-ref", self._REF, tip)
        assert delete_proven_ref(repo, self._REF, tip) is None
        assert git(repo, "for-each-ref", self._REF) == ""

    def test_a_plain_ref_that_moved_is_kept(self, repo: Path) -> None:
        tip = git(repo, "rev-parse", "main")
        moved = git(repo, "rev-parse", "topic")
        git(repo, "update-ref", self._REF, moved)
        assert delete_proven_ref(repo, self._REF, tip) is not None
        assert git(repo, "rev-parse", self._REF) == moved

    def test_a_ref_made_symbolic_since_is_never_followed(self, repo: Path) -> None:
        tip = git(repo, "rev-parse", "main")
        git(repo, "update-ref", "refs/heads/keep", tip)
        git(repo, "symbolic-ref", self._REF, "refs/heads/keep")
        # --no-deref acts on the named ref alone: at most the symbolic ref itself goes.
        delete_proven_ref(repo, self._REF, tip)
        assert git(repo, "rev-parse", "refs/heads/keep") == tip

    def test_a_symbolic_ref_goes_without_touching_its_target(self, repo: Path) -> None:
        git(repo, "symbolic-ref", self._REF, "refs/heads/topic")
        tip = git(repo, "rev-parse", "topic")
        assert delete_proven_ref(repo, self._REF, tip, symbolic=True) is None
        assert git(repo, "for-each-ref", self._REF) == ""
        assert git(repo, "rev-parse", "refs/heads/topic") == tip

    def test_a_symbolic_ref_replaced_by_a_plain_one_is_kept(self, repo: Path) -> None:
        tip = git(repo, "rev-parse", "main")
        git(repo, "update-ref", self._REF, tip)
        assert delete_proven_ref(repo, self._REF, tip, symbolic=True) is not None
        assert git(repo, "rev-parse", self._REF) == tip

    @pytest.mark.parametrize("ref", ["refs/heads/topic", "topic", "HEAD", "refs/remotes"])
    def test_a_branch_or_a_ref_that_is_not_a_full_ref_is_refused(
        self, repo: Path, ref: str
    ) -> None:
        tip = git(repo, "rev-parse", "topic")
        assert delete_proven_ref(repo, ref, tip) is not None
        assert git(repo, "rev-parse", "refs/heads/topic") == tip


def test_a_remote_delete_goes_at_the_proven_tip(repo: Path) -> None:
    proven = git(repo, "rev-parse", "topic")
    gone, refused = push_leased_deletes(repo, "origin", {"topic": proven})
    assert gone == ["topic"]
    assert refused == []
    assert "topic" not in git(repo, "ls-remote", "--heads", "origin")


def test_a_remote_tip_that_moved_after_the_proof_is_kept(repo: Path, tmp_path: Path) -> None:
    proven = git(repo, "rev-parse", "topic")
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    git(other, "checkout", "topic")
    _commit(other, "late.txt")
    git(other, "push", "origin", "topic")
    gone, refused = push_leased_deletes(repo, "origin", {"topic": proven})
    assert gone == []
    assert len(refused) == 1
    assert "refs/heads/topic" in git(repo, "ls-remote", "--heads", "origin")
    assert isinstance(refused[0], PushRefusal)
    assert refused[0].kind is PushFailureKind.REFUSED


_AUTH_STDERRS = [
    "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
    "remote: Invalid username or password.\nfatal: Authentication failed for 'https://x/y.git/'",
    "git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.",
    "git@github.com: Permission denied (publickey,password).\nfatal: Could not read from remote.",
    "git@host: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\nfatal: no remote.",
]


@pytest.mark.parametrize("stderr", _AUTH_STDERRS)
def test_a_missing_credential_is_reported_as_authentication_failed(
    repo: Path, monkeypatch: pytest.MonkeyPatch, stderr: str
) -> None:
    monkeypatch.setattr(
        exec_module,
        "run_git",
        lambda *a, **k: subprocess.CompletedProcess(a, 128, stdout="", stderr=stderr),
    )
    gone, refused = push_leased_deletes(repo, "origin", {"topic": "1" * 40})
    assert gone == []
    assert len(refused) == 1
    assert "origin/topic: authentication failed" in refused[0]
    assert "credential helper" in refused[0]
    assert "ssh remote" in refused[0]
    assert "git refused the remote delete" not in refused[0]
    assert isinstance(refused[0], PushRefusal)
    assert refused[0].kind is PushFailureKind.AUTHENTICATION


def test_a_non_authentication_failure_keeps_the_git_detail(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        exec_module,
        "run_git",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr="fatal: boom"),
    )
    _, refused = push_leased_deletes(repo, "origin", {"topic": "1" * 40})
    assert "git refused the remote delete: fatal: boom" in refused[0]
    assert "authentication failed" not in refused[0]
    assert isinstance(refused[0], PushRefusal)
    assert refused[0].kind is PushFailureKind.REFUSED
