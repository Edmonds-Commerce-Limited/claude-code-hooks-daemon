"""The KEEP line of ``worktree-reap`` names what holds the worktree (GitHub #1061)."""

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
from claude_code_hooks_daemon.core.branch_cleanup import blockers_line

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_SCRATCH = "untracked/scratch/"


def test_the_scratch_entries_are_named_with_their_folder(tmp_path: Path) -> None:
    write(tmp_path / "untracked/scratch/ttl-24h/17-probe/a.txt", "x\n")
    write(tmp_path / "untracked/scratch/notes.txt", "x\n")
    said = blockers_line(tmp_path, [_SCRATCH])
    assert "holds 1 path(s)" in said
    assert "untracked/scratch/ (notes.txt, ttl-24h/17-probe)" in said


def test_many_entries_are_shortened(tmp_path: Path) -> None:
    for number in range(40):
        write(tmp_path / f"untracked/scratch/ttl-1m/{number:02}-x", "x\n")
    said = blockers_line(tmp_path, [_SCRATCH])
    assert "ttl-1m/00-x" in said
    assert "ttl-1m/39-x" not in said
    assert " more)" in said


def test_an_absent_scratch_folder_is_named_alone(tmp_path: Path) -> None:
    assert f"would lose: {_SCRATCH}" in blockers_line(tmp_path, [_SCRATCH])


def test_another_path_is_left_as_it_is(tmp_path: Path) -> None:
    write(tmp_path / "untracked/scratch/notes.txt", "x\n")
    assert "notes.txt" not in blockers_line(tmp_path, ["cache/"])


def test_a_recorded_removal_that_cleared_the_commits_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git_environment(monkeypatch, tmp_path)
    repo = make_repo(tmp_path)
    worktree = worktree_of(repo)
    git(repo, "worktree", "add", "-b", NAME, str(worktree))
    write(worktree / "feature.txt", "text\n")
    git(worktree, "add", "feature.txt")
    git(worktree, "commit", "-m", "Add feature.txt")
    tip = git(worktree, "rev-parse", "HEAD").strip()
    git(worktree, "checkout", "--quiet", "--detach")
    git(repo, "branch", "-D", NAME)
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
    write(worktree / "untracked/scratch/notes.txt", "x\n")

    run_reap(repo, whole=False)

    line = line_for(capsys.readouterr().out)
    assert line.startswith("KEEP")
    assert "notes.txt" in line
    assert f"judged no value by the recorded removal of {NAME} at {tip[:12]}" in line
    assert worktree.exists()
