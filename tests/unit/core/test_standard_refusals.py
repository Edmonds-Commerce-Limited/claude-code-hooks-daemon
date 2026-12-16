"""The standard keep rules every delete route passes to the decision (the ledger)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import add_active_wip, ledger_refusal
from claude_code_hooks_daemon.core.branch_delete_decision import standard_refusals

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
    """Run git in ``cwd``; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin with one commit pushed."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    git(work, "checkout", "-B", "main")
    (work / "a.txt").write_text("a")
    git(work, "add", "a.txt")
    git(work, "commit", "-m", "a")
    git(work, "push", "-u", "origin", "main")
    return work


def test_a_ledgered_branch_is_refused_and_another_is_not(clone: Path) -> None:
    add_active_wip(clone, "feat/x", "seat", "keep it")
    (refuse,) = standard_refusals(clone)
    assert "active wip" in (refuse("feat/x") or "")
    assert refuse("feat/y") is None


def test_the_ledger_is_read_once_per_call(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    real = active_wip.read_active_wip

    def counting(
        repo: Path, *, remote: str | None = None, fetch: bool = True
    ) -> active_wip.LedgerReading:
        reads.append("read")
        return real(repo, remote=remote, fetch=fetch)

    monkeypatch.setattr(active_wip, "read_active_wip", counting)
    (refuse,) = standard_refusals(clone)
    for name in ("a", "b", "c"):
        refuse(name)
    assert len(reads) == 1


def test_an_unavailable_ledger_refuses_every_branch(clone: Path) -> None:
    git(clone, "remote", "set-url", "origin", str(clone.parent / "gone.git"))
    (refuse,) = standard_refusals(clone)
    assert "unavailable" in (refuse("feat/y") or "")


def test_ledger_refusal_agrees_with_the_standard_refusal(clone: Path) -> None:
    add_active_wip(clone, "feat/x", "seat", "keep it")
    (refuse,) = standard_refusals(clone)
    assert ledger_refusal(clone, "feat/x") == refuse("feat/x")
