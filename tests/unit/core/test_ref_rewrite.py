"""Typed ref rewrites an agent must not run: the ledger refs and a non-fast-forward branch reset.

Real throwaway repositories. `x` has a commit (`only-on-x`) that `ahead` and `main` lack, and
`ahead` is a fast-forward of `behind`.
"""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.ref_rewrite import ref_rewrite_refusal

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """main (base); x = base + only-on-x; behind = base; ahead = base + more."""
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _commit(work, "base")
    _git(work, "branch", "behind")
    _git(work, "switch", "-q", "-c", "x")
    _commit(work, "only-on-x")
    _git(work, "switch", "-q", "main")
    _git(work, "switch", "-q", "-c", "ahead")
    _commit(work, "more")
    _git(work, "switch", "-q", "main")
    return work


@pytest.mark.parametrize(
    "command",
    [
        "git branch -f x main",
        "git branch --force x main",
        "git branch --forc x main",
        "git branch -M behind x",
        "git branch -Mf behind x",
        "git branch -m -f behind x",
        "git branch --move --force behind x",
        "git branch -C behind x",
        "git checkout -B x main",
        "git switch -C x main",
        "git switch --force-create x main",
        "git switch --force-c x main",
        "git update-ref refs/heads/x main",
        "git update-ref -m reset refs/heads/x main",
        "git --no-pager branch -f x main",
    ],
)
def test_a_reset_that_drops_the_old_tip_is_refused(repo: Path, command: str) -> None:
    refusal = ref_rewrite_refusal(command, repo)
    assert refusal is not None
    assert "`x`" in refusal


def test_branch_f_without_a_start_point_resets_to_head(repo: Path) -> None:
    assert ref_rewrite_refusal("git branch -f x", repo) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git branch -f behind ahead",
        "git branch -f behind main",
        "git branch -f behind behind",
        "git branch -M ahead behind",
        "git switch -C behind ahead",
        "git checkout -B behind ahead",
        "git update-ref refs/heads/behind ahead",
    ],
)
def test_a_fast_forward_is_allowed(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git branch -f brand-new main",
        "git switch -C brand-new main",
        "git checkout -B brand-new",
        "git update-ref refs/heads/brand-new main",
        "git branch -M behind brand-new",
        "git branch new-one main",
        "git switch -c new-one main",
        "git status",
        "git update-ref refs/tags/v1 main",
    ],
)
def test_a_branch_that_does_not_exist_or_is_no_reset_is_allowed(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git branch -f x no-such-rev",
        "git switch -C x no-such-rev",
        "git update-ref refs/heads/x --stdin",
        "git update-ref --stdin",
        "git branch -f x -- main",
        "git switch -fC x main",
    ],
)
def test_what_cannot_be_resolved_is_refused(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is not None


def test_the_directory_is_placed_by_dash_c(repo: Path, tmp_path: Path) -> None:
    refusal = ref_rewrite_refusal(f"git -C {repo} branch -f x main", tmp_path)
    assert refusal is not None


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref -d refs/hooks-daemon/active-wip",
        "git update-ref -d refs/hooks-daemon/active-wip HEAD",
        "git update-ref refs/hooks-daemon/active-wip HEAD",
        "git update-ref --no-deref refs/hooks-daemon/handover/guard-unit main",
        "git update-ref -m note refs/hooks-daemon/active-wip main",
    ],
)
def test_the_ledger_refs_change_only_through_daemon_commands(repo: Path, command: str) -> None:
    refusal = ref_rewrite_refusal(command, repo)
    assert refusal is not None
    assert "hooks-daemon" in refusal
    assert "active-wip" in refusal


def test_reading_a_ledger_ref_is_allowed(repo: Path) -> None:
    assert ref_rewrite_refusal("git rev-parse refs/hooks-daemon/active-wip", repo) is None
    assert ref_rewrite_refusal("git for-each-ref refs/hooks-daemon/", repo) is None
