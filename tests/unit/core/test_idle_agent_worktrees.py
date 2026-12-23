"""Idle sub-agent worktrees are reaped by the daemon's own disposal path (Plan 00665 B5)."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import idle_agent_worktrees
from claude_code_hooks_daemon.core.branch_handover import WORKTREE_GRACE_SECONDS
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.utils.work_queue import WORK_QUEUE_FILENAME, add_record

LATER = time.time() + 2 * WORKTREE_GRACE_SECONDS
CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _idle() -> dict[int, Path]:
    return {1: Path("/")}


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


def _agent_tree(repo: Path, name: str = "agent-a1") -> Path:
    tree = repo / ".claude" / "worktrees" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    return tree


def _reap(
    repo: Path,
    *,
    keep: frozenset[str] = frozenset(),
    cwds: Callable[[], dict[int, Path]] = _idle,
    now: float = LATER,
) -> tuple[Path, ...]:
    removal = reap_idle_agent_worktrees(repo, CONFIG, "main", keep=keep, process_cwds=cwds, now=now)
    return removal.worktrees


def test_removes_a_stopped_clean_merged_agent_worktree(repo: Path) -> None:
    tree = _agent_tree(repo)
    assert _reap(repo) == (tree,)
    assert not tree.exists()


def test_removes_an_agent_named_worktree_outside_the_harness_directory(
    repo: Path, tmp_path: Path
) -> None:
    tree = tmp_path / "agent-zz"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    assert _reap(repo) == (tree,)


def test_a_plain_worktree_elsewhere_is_not_a_candidate(repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "plain"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    assert _reap(repo) == ()
    assert tree.exists()


def test_kept_when_its_commit_is_unmerged(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "config", "user.email", "t@example.com")
    _git(tree, "config", "user.name", "t")
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    assert _reap(repo) == ()
    assert tree.exists()


def test_kept_when_its_commit_is_pushed_only_to_an_unmerged_branch(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    _git(tree, "push", "-q", "origin", "HEAD:refs/heads/side")
    _git(repo, "fetch", "-q", "origin")
    assert _reap(repo) == ()
    assert tree.exists()


def test_removed_when_its_commit_was_merged_into_the_default(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    _git(repo, "merge", "-q", "--ff-only", _git(tree, "rev-parse", "HEAD"))
    _git(repo, "push", "-q", "origin", "main")
    assert _reap(repo) == (tree,)


def test_kept_when_only_an_integration_line_holds_its_commit(repo: Path) -> None:
    """Removing a worktree needs the default itself to hold the commit (Plan 00665 O10)."""
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    _git(tree, "push", "-q", "origin", "HEAD:refs/heads/release/x")
    _git(repo, "fetch", "-q", "origin")
    config = BranchesConfig(integration_lines=["release/*"])
    removal = reap_idle_agent_worktrees(
        repo, config, "main", keep=frozenset(), process_cwds=_idle, now=LATER
    )
    assert removal.worktrees == ()
    assert tree.exists()
    assert any("default" in line for line in removal.kept)


def test_kept_when_dirty(repo: Path) -> None:
    tree = _agent_tree(repo)
    (tree / "new.txt").write_text("work", encoding="utf-8")
    assert _reap(repo) == ()
    assert (tree / "new.txt").exists()


def test_kept_when_a_note_lands_after_the_check(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.core import branch_cleanup

    tree = _agent_tree(repo)
    # The reaper's own check finds nothing; the removal's last read finds a note.
    monkeypatch.setattr(idle_agent_worktrees, "removal_blockers", lambda *_a: ())
    monkeypatch.setattr(branch_cleanup, "worktree_blockers", lambda *_a: ("untracked/scratch/",))
    assert _reap(repo) == ()
    assert tree.exists()


def _ignore_untracked(repo: Path) -> None:
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("untracked/\n", encoding="utf-8")


def test_a_detached_worktree_made_today_keeps_its_ignored_files(repo: Path) -> None:
    """The whole reap spares one inside ``branches.unstarted_grace_hours`` (24)."""
    _ignore_untracked(repo)
    tree = _agent_tree(repo)
    (tree / "untracked").mkdir()
    report = tree / "untracked" / "report.txt"
    report.write_text("old\n", encoding="utf-8")
    assert _reap(repo) == ()
    assert report.read_text(encoding="utf-8") == "old\n"


def test_past_that_grace_it_goes_with_its_report_and_its_scratch_is_kept_a_day(
    repo: Path,
) -> None:
    _ignore_untracked(repo)
    tree = _agent_tree(repo)
    (tree / "untracked" / "scratch").mkdir(parents=True)
    (tree / "untracked" / "report.txt").write_text("old\n", encoding="utf-8")
    (tree / "untracked" / "scratch" / "note.md").write_text("note\n", encoding="utf-8")
    assert _reap(repo, now=time.time() + 30 * 3600) == (tree,)
    assert not tree.exists()
    (note,) = (repo / "untracked" / "scratch" / "ttl-24h").glob("*-note.md")
    assert note.read_text(encoding="utf-8") == "note\n"


def test_scratch_of_a_worktree_made_today_stays_where_it_is(repo: Path) -> None:
    _ignore_untracked(repo)
    tree = _agent_tree(repo)
    note = tree / "untracked" / "scratch" / "s" / "note.md"
    note.parent.mkdir(parents=True)
    note.write_text("fresh\n", encoding="utf-8")
    assert _reap(repo) == ()
    assert note.read_text(encoding="utf-8") == "fresh\n"


def test_kept_when_a_live_process_works_inside_it(repo: Path) -> None:
    tree = _agent_tree(repo)
    assert _reap(repo, cwds=lambda: {42: tree / "sub"}) == ()
    assert tree.exists()


def test_kept_when_the_process_table_is_unreadable(repo: Path) -> None:
    tree = _agent_tree(repo)
    assert _reap(repo, cwds=dict) == ()
    assert tree.exists()


def test_kept_when_a_running_work_queue_agent_owns_it(repo: Path) -> None:
    tree = _agent_tree(repo)
    untracked = repo / "untracked"
    untracked.mkdir()
    add_record(
        untracked / WORK_QUEUE_FILENAME,
        "agent",
        worktree=str(tree),
        branch="",
        brief="b",
        brief_file=None,
        last_sha="",
        now=1.0,
    )
    removal = reap_idle_agent_worktrees(
        repo, CONFIG, "main", keep=frozenset(), process_cwds=_idle, now=LATER, untracked=untracked
    )
    assert removal.worktrees == ()
    assert tree.exists()


def test_kept_when_the_work_queue_is_unreadable(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An unreadable queue cannot say that no agent is running (B10): keep, never remove.
    tree = _agent_tree(repo)
    monkeypatch.setattr(idle_agent_worktrees, "read_running_holds", lambda untracked, root: None)
    assert _reap(repo) == ()
    assert tree.exists()


def test_kept_when_locked(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(repo, "worktree", "lock", str(tree))
    assert _reap(repo) == ()
    assert tree.exists()


def test_kept_within_the_grace_period(repo: Path) -> None:
    tree = _agent_tree(repo)
    assert _reap(repo, now=time.time()) == ()
    assert tree.exists()


def test_kept_when_it_holds_the_head_of_an_open_pull_request(repo: Path) -> None:
    tree = repo / ".claude" / "worktrees" / "agent-pr"
    _git(repo, "worktree", "add", "-q", "-b", "pr-branch", str(tree), "main")
    assert _reap(repo, keep=frozenset({"pr-branch"})) == ()
    assert tree.exists()


def test_kept_when_the_live_remote_no_longer_holds_the_head(repo: Path, tmp_path: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    _git(repo, "merge", "-q", "--ff-only", _git(tree, "rev-parse", "HEAD"))
    _git(repo, "push", "-q", "origin", "main")
    # The tracking ref says merged; rewrite the remote so the live default lacks it.
    _git(
        tmp_path / "remote.git", "update-ref", "refs/heads/main", _git(repo, "rev-parse", "main~1")
    )
    assert _reap(repo) == ()
    assert tree.exists()


def test_kept_when_only_its_head_reflog_holds_a_commit(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    lost = _git(tree, "rev-parse", "HEAD")
    _git(tree, "checkout", "-q", "--detach", "main")
    assert _reap(repo) == ()
    assert tree.exists()
    assert lost in _git(tree, "log", "-g", "--format=%H", "HEAD").split()


def test_past_the_grace_a_commit_only_its_reflog_holds_is_pinned_and_it_goes(repo: Path) -> None:
    tree = _agent_tree(repo)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "agent work")
    lost = _git(tree, "rev-parse", "HEAD")
    _git(tree, "checkout", "-q", "--detach", "main")
    assert _reap(repo, now=time.time() + 30 * 3600) == (tree,)
    assert _git(repo, "rev-parse", f"refs/reaped/{tree.name}/1") == lost


def test_kept_when_the_head_reflog_cannot_be_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = _agent_tree(repo)
    monkeypatch.setattr(idle_agent_worktrees, "unheld_reflog_commit", lambda run: None)
    assert _reap(repo) == ()
    assert tree.exists()


@pytest.fixture(params=["files", "reftable"])
def backend_repo(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """A repository on each ref backend, with the default branch pushed to a remote."""
    fmt = str(request.param)
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", f"--ref-format={fmt}", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _per_worktree_commit(tree: Path, ref: str) -> str:
    """A commit only ``ref`` (a per-worktree ref of ``tree``) names; HEAD never moves to it."""
    sha = _git(tree, "commit-tree", "-p", "main", "-m", "agent work", "main^{tree}")
    _git(tree, "update-ref", ref, sha)
    return sha


@pytest.mark.parametrize("ref", ["refs/worktree/keep", "refs/bisect/bad", "refs/rewritten/x"])
def test_kept_when_only_a_per_worktree_ref_holds_a_commit(backend_repo: Path, ref: str) -> None:
    tree = _agent_tree(backend_repo)
    sha = _per_worktree_commit(tree, ref)
    assert _reap(backend_repo) == ()
    assert tree.exists()
    assert _git(tree, "rev-parse", "--verify", ref) == sha
    _git(backend_repo, "cat-file", "-e", f"{sha}^{{commit}}")


def test_removed_when_the_per_worktree_commit_is_held_elsewhere(backend_repo: Path) -> None:
    tree = _agent_tree(backend_repo)
    sha = _per_worktree_commit(tree, "refs/worktree/keep")
    _git(backend_repo, "branch", "saved", sha)
    assert _reap(backend_repo) == (tree,)


def test_removed_when_nothing_is_unique_on_either_backend(backend_repo: Path) -> None:
    tree = _agent_tree(backend_repo)
    assert _reap(backend_repo) == (tree,)
    assert not tree.exists()


def test_kept_when_the_per_worktree_record_cannot_be_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = _agent_tree(repo)
    monkeypatch.setattr(
        idle_agent_worktrees, "unique_commit_reason", lambda *a, **k: "it could not be read"
    )
    assert _reap(repo) == ()
    assert tree.exists()
