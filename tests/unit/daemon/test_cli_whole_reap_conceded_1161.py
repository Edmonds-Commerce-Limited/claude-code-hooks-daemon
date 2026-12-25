"""``worktree-reap --whole`` counts a recorded no-value removal as proof (GitHub #1161)."""

import json
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    worktree_of,
    write,
)

from claude_code_hooks_daemon.config.models import BranchesConfig

pytestmark = pytest.mark.usefixtures("default_branch_is_main")


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture
def worktree(repo: Path) -> Path:
    """A clean worktree on its own branch, one commit ahead of the default."""
    path = worktree_of(repo)
    git(repo, "worktree", "add", "-b", NAME, str(path))
    _commit(path, "feature.txt")
    return path


def _commit(path: Path, name: str) -> str:
    write(path / name, "text\n")
    git(path, "add", name)
    git(path, "commit", "-m", f"Add {name}")
    return git(path, "rev-parse", "HEAD").strip()


def _record_removal(repo: Path, tip: str) -> None:
    entry = {
        "schema": 1,
        "branch": NAME,
        "tip": tip,
        "default_sha": "0" * 40,
        "verdict_ids": ["v-1"],
        "reviewer_agent_ids": ["a1"],
        "reviewer_models": ["opus"],
        "reply_sha256s": ["0" * 64],
        "reasons": "superseded on main",
        "removed_at": 1.0,
    }
    write(repo / BranchesConfig().reject.ledger_path, json.dumps(entry) + "\n")


def _delete_branch(repo: Path, worktree: Path) -> str:
    """What ``delete-branch`` leaves: the worktree detached at the judged tip, no branch."""
    tip = git(worktree, "rev-parse", "HEAD").strip()
    git(worktree, "checkout", "--quiet", "--detach")
    git(repo, "branch", "-D", NAME)
    return tip


def test_a_worktree_whose_branch_was_voted_away_is_reaped(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _delete_branch(repo, worktree)
    _record_removal(repo, tip)

    run_reap(repo)

    out = capsys.readouterr().out
    line = line_for(out)
    assert line.startswith("REAPED"), out
    assert "judged no value by the recorded removal" in line
    assert f"tip {tip[:12]} merged" not in line
    assert not worktree.exists()
    pins = git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped").split()
    assert pins == [tip]


def test_a_commit_made_after_the_vote_keeps_it(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _record_removal(repo, _delete_branch(repo, worktree))
    _commit(worktree, "later.txt")

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert "not an ancestor of origin/main" in line_for(out)
    assert worktree.is_dir()


def test_a_detached_tip_with_no_record_keeps_it(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _delete_branch(repo, worktree)

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert "delete-branch" not in line_for(out), "there is no branch to delete"
    assert worktree.is_dir()


def test_a_branch_that_still_stands_is_kept_and_the_next_step_is_named(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("KEEP"), out
    assert f"delete-branch {NAME}" in line_for(out)
    assert worktree.is_dir()


def test_a_branch_made_again_at_the_judged_tip_outlives_its_worktree(
    repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _record_removal(repo, git(worktree, "rev-parse", "HEAD").strip())

    run_reap(repo)

    out = capsys.readouterr().out
    assert line_for(out).startswith("REAPED"), out
    assert NAME in git(repo, "branch", "--list", NAME), "only delete-branch deletes it"
