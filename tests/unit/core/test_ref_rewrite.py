"""Typed ref rewrites an agent must not run: the ledger refs and a non-fast-forward branch reset.

Real throwaway repositories. `x` has a commit (`only-on-x`) that `ahead` and `main` lack, and
`ahead` is a fast-forward of `behind`.
"""

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import ref_names
from claude_code_hooks_daemon.core.ref_rewrite import ref_rewrite_refusal
from tests.support.git_fixtures import git_setup_timeout

#: The fake run_git's default: a fixture's own git budget, never the hook-path one.
_FAKE_GIT_TIMEOUT = git_setup_timeout()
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
        "git checkout -fB x main",
        "git checkout -fBx main",
        "git switch -fCx main",
        "git branch -fM behind x",
        "git branch -Mf behind x",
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


@pytest.mark.parametrize("returncode", [124, 128])
def test_a_forced_fetch_whose_branch_check_fails_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch, returncode: int
) -> None:
    """A branch and a tag share the name; the branch check times out or errors."""
    _git(repo, "update-ref", "refs/tags/x", "main")
    real_run_git = ref_names.run_git

    def _branch_check_fails(
        cwd: Path,
        *args: str,
        timeout: float = _FAKE_GIT_TIMEOUT,
        env: Mapping[str, str] | None = None,
        stdin_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if args[:3] == ("show-ref", "--verify", "--quiet") and args[3] == "refs/heads/x":
            return subprocess.CompletedProcess(["git", *args], returncode, "", "")
        return real_run_git(cwd, *args, timeout=timeout, env=env, stdin_text=stdin_text)

    monkeypatch.setattr(ref_names, "run_git", _branch_check_fails)
    assert ref_rewrite_refusal("git fetch -f . main:x", repo) is not None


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


def test_update_ref_of_a_branch_to_an_older_tip_is_refused_in_both_spellings(repo: Path) -> None:
    """`ahead` holds `more`; `behind` lacks it, so either spelling drops that commit."""
    _git(repo, "switch", "-q", "ahead")
    for command in ("git update-ref HEAD behind", "git update-ref refs/heads/ahead behind"):
        refusal = ref_rewrite_refusal(command, repo)
        assert refusal is not None, command
        assert "`ahead`" in refusal


def test_update_ref_head_resolves_the_attached_branch(repo: Path) -> None:
    _git(repo, "switch", "-q", "ahead")
    assert ref_rewrite_refusal("git update-ref HEAD ahead", repo) is None
    _git(repo, "switch", "-q", "behind")
    assert ref_rewrite_refusal("git update-ref HEAD ahead", repo) is None
    assert ref_rewrite_refusal("git update-ref -m why HEAD x", repo) is None


def test_update_ref_no_deref_head_moves_no_branch(repo: Path) -> None:
    """`--no-deref` detaches HEAD at the revision: the attached branch keeps its tip."""
    _git(repo, "switch", "-q", "ahead")
    assert ref_rewrite_refusal("git update-ref --no-deref HEAD behind", repo) is None
    assert ref_rewrite_refusal("git update-ref HEAD behind", repo) is not None


def test_update_ref_head_on_a_detached_head_is_left_to_the_detached_guard(repo: Path) -> None:
    _git(repo, "switch", "-q", "--detach", "ahead")
    assert ref_rewrite_refusal("git update-ref HEAD behind", repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git worktree add -B x ../elsewhere main",
        "git worktree add ../elsewhere -B x main",
        "git worktree add -Bx ../elsewhere main",
        "git worktree add --force -B x ../elsewhere main",
        "git worktree add -B x ../elsewhere",
        "git worktree add -fB x ../elsewhere main",
        "git worktree add -fBx ../elsewhere main",
        "git worktree add -f -fB x ../elsewhere main",
    ],
)
def test_worktree_add_force_branch_that_drops_the_old_tip_is_refused(
    repo: Path, command: str
) -> None:
    refusal = ref_rewrite_refusal(command, repo)
    assert refusal is not None
    assert "`x`" in refusal


@pytest.mark.parametrize(
    "command",
    [
        "git worktree add -B behind ../elsewhere ahead",
        "git worktree add -B brand-new ../elsewhere main",
        "git worktree add -b brand-new ../elsewhere main",
        "git worktree add -fb brand-new ../elsewhere main",
        "git worktree add ../elsewhere main",
        "git worktree list",
    ],
)
def test_worktree_add_that_fast_forwards_or_creates_is_allowed(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git fetch origin +main:refs/heads/x",
        "git fetch origin +main:x",
        "git fetch -f origin main:refs/heads/x",
        "git fetch --force origin main:refs/heads/x",
        "git fetch --depth 1 --force origin main:refs/heads/x",
        "git fetch origin +refs/heads/*:refs/heads/*",
        "git fetch . +main:x",
        "git fetch . -f main:x",
        "git fetch -f origin main:heads/x",
        "git fetch origin +main:heads/x",
        "git fetch origin +main:refs/heads/x",
        "git fetch --force origin main:heads/x",
    ],
)
def test_a_forced_fetch_into_an_existing_branch_is_refused(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git fetch origin main:refs/heads/x",
        "git fetch origin +main:refs/remotes/origin/main",
        "git fetch origin +main:refs/heads/brand-new",
        "git fetch origin",
        "git fetch -f origin",
        "git fetch origin +main:tags/x",
        "git fetch -f origin main:remotes/origin/x",
        "git fetch -f origin main:heads/brand-new",
        "git fetch . +ahead:behind",
        "git fetch --force . ahead:refs/heads/behind",
    ],
)
def test_a_fetch_that_cannot_drop_a_tip_is_allowed(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is None


def test_a_dangling_force_branch_flag_cluster_is_refused(repo: Path) -> None:
    assert ref_rewrite_refusal("git worktree add ../elsewhere -fB", repo) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref heads/x main",
        "git update-ref x main",
        "git symbolic-ref heads/x refs/heads/main",
        "git symbolic-ref x refs/heads/main",
    ],
)
def test_update_ref_and_symbolic_ref_take_a_full_ref_only(repo: Path, command: str) -> None:
    """Neither command expands a short name: `heads/x` is a file in the git dir, no branch."""
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git fetch --fo origin main:x",
        "git fetch --forc . main:x",
        "git fetch --f origin main:x",
        "git fetch --dep 1 --fo origin main:x",
        "git fetch --filter blob:none --force origin main:x",
        "git pull origin +main:x",
        "git pull -f origin main:x",
        "git pull --force origin main:x",
        "git pull --fo origin main:x",
        "git pull . +main:x",
        "git pull -s ours origin +main:x",
        "git pull --rebase origin +main:refs/heads/x",
    ],
)
def test_an_abbreviated_or_pull_forced_write_into_a_branch_is_refused(
    repo: Path, command: str
) -> None:
    assert ref_rewrite_refusal(command, repo) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git pull",
        "git pull origin",
        "git pull origin main",
        "git pull --rebase origin main",
        "git pull --ff-only origin main:refs/heads/brand-new",
        "git pull origin main:x",
        "git pull . +ahead:behind",
        "git pull --no-force origin main:x",
        "git fetch --no-tags origin main:x",
        "git fetch --no-force origin main:x",
    ],
)
def test_a_pull_or_fetch_that_forces_nothing_into_a_branch_is_allowed(
    repo: Path, command: str
) -> None:
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -bnewB ahead",
        "git checkout -fbnewB ahead",
        "git switch -cfixC ahead",
        "git switch -fcfixC ahead",
        "git worktree add -bnewB ../elsewhere ahead",
    ],
)
def test_a_create_flag_takes_the_rest_of_its_cluster_as_the_name(repo: Path, command: str) -> None:
    """`-bnewB` creates `newB`: the `B` inside the name is no force flag."""
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref -dm why refs/heads/x",
        "git update-ref -d -m why refs/heads/x",
    ],
)
def test_update_ref_delete_in_a_cluster_is_no_reset(repo: Path, command: str) -> None:
    assert ref_rewrite_refusal(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git symbolic-ref refs/heads/x refs/heads/main",
        "git symbolic-ref -m why refs/heads/x refs/heads/main",
    ],
)
def test_symbolic_ref_over_an_existing_branch_that_drops_its_tip_is_refused(
    repo: Path, command: str
) -> None:
    refusal = ref_rewrite_refusal(command, repo)
    assert refusal is not None
    assert "`x`" in refusal


def test_symbolic_ref_head_is_refused_only_when_a_detached_tip_would_be_dropped(
    repo: Path,
) -> None:
    assert ref_rewrite_refusal("git symbolic-ref HEAD refs/heads/x", repo) is None
    _git(repo, "switch", "-q", "--detach", "ahead")
    refusal = ref_rewrite_refusal("git symbolic-ref HEAD refs/heads/x", repo)
    assert refusal is not None
    assert "detached HEAD" in refusal
    assert ref_rewrite_refusal("git symbolic-ref HEAD refs/heads/ahead", repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git symbolic-ref refs/heads/behind refs/heads/ahead",
        "git symbolic-ref refs/heads/brand-new refs/heads/main",
        "git symbolic-ref HEAD",
        "git symbolic-ref --short HEAD",
        "git symbolic-ref -q HEAD",
        "git symbolic-ref --delete refs/heads/x",
        "git symbolic-ref -d refs/heads/x",
    ],
)
def test_symbolic_ref_that_fast_forwards_creates_or_reads_is_allowed(
    repo: Path, command: str
) -> None:
    assert ref_rewrite_refusal(command, repo) is None


def test_the_advice_names_the_reject_route_for_unmerged_work(repo: Path) -> None:
    refusal = ref_rewrite_refusal("git branch -f x main", repo)
    assert refusal is not None
    assert "branch-reject request x" in refusal
    assert "delete-branch x" in refusal


def test_reading_a_ledger_ref_is_allowed(repo: Path) -> None:
    assert ref_rewrite_refusal("git rev-parse refs/hooks-daemon/active-wip", repo) is None
    assert ref_rewrite_refusal("git for-each-ref refs/hooks-daemon/", repo) is None
