"""End to end: a merged worktree's untracked leftovers are deleted with it (Plan 00657).

A real repository, a real merged branch and a real linked worktree holding untracked
leftovers (expired scratch and a regenerable ``untracked/qa`` store). ``worktree-reap
--reap`` removes the worktree and the branch and appends one event line; a report or out
file, a live process in it, a git lock or a keep marker keeps it (Plan 00665 O10).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import merged_worktree_disposal
from claude_code_hooks_daemon.core.scratch_deletion import EVENTS_FILE_NAME
from claude_code_hooks_daemon.daemon.cli import cmd_branch_sweep, cmd_worktree_reap
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-leftovers-1"
_EVENTS = Path("untracked") / "scratch-disposal-events.jsonl"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))
    # Plan 00665 O10: scratch is disposed of only past its TTL, so the clock moves forward.
    monkeypatch.setattr(merged_worktree_disposal, "_now", lambda: time.time() + 48 * 3600)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` plus a merged linked worktree holding three kinds of untracked leftovers."""
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text(
        "untracked/\n.claude/worktrees/\n.claude/reports/\n", encoding="utf-8"
    )
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    worktree = path / ".claude" / "worktrees" / _NAME
    _git(path, "worktree", "add", "-b", _NAME, str(worktree))
    (worktree / "work.txt").write_text("done\n", encoding="utf-8")
    _git(worktree, "add", "work.txt")
    _git(worktree, "commit", "-m", "Work")
    _git(path, "merge", "--ff-only", _NAME)
    # Disposal proves the merge against the remote default, so one holds main.
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    _git(path, "fetch", "--quiet", "origin")
    scratch = worktree / "untracked" / "scratch" / "s-20261101T000000Z-abcdefgh" / "notes.md"
    scratch.parent.mkdir(parents=True)
    scratch.write_text("scratch note\n", encoding="utf-8")
    store = worktree / "untracked" / "qa" / "out.json"
    store.parent.mkdir(parents=True)
    store.write_text("{}\n", encoding="utf-8")
    return path


def _worktree(repo: Path) -> Path:
    return repo / ".claude" / "worktrees" / _NAME


def _reap(repo: Path, cwds: dict[int, Path] | None = None) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=True
    )
    return cmd_worktree_reap(
        args,
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=lambda: cwds or {1: Path("/elsewhere")},
    )


def _events(repo: Path) -> list[dict[str, object]]:
    path = repo / _EVENTS
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_a_merged_worktree_with_leftovers_is_removed_with_its_branch_and_events(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _reap(repo) == 0
    assert not _worktree(repo).exists()
    assert _NAME not in _git(repo, "branch", "--list", _NAME)
    events = _events(repo)
    assert len(events) == 1
    assert events[0]["reason"] == "merged-worktree"
    assert events[0]["files"] == 2
    assert "REAPED" in capsys.readouterr().out


def test_a_report_that_is_neither_regenerable_nor_scratch_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plan 00665 O10: the earlier deletion of reports and out files is reversed."""
    report = _worktree(repo) / ".claude" / "reports" / "review.md"
    report.parent.mkdir(parents=True)
    report.write_text("report\n", encoding="utf-8")
    out_file = _worktree(repo) / "untracked" / "out-x.txt"
    out_file.write_text("output\n", encoding="utf-8")
    assert _reap(repo) == 1
    assert report.read_text(encoding="utf-8") == "report\n"
    assert out_file.read_text(encoding="utf-8") == "output\n"
    assert _NAME in _git(repo, "branch", "--list", _NAME)
    assert _events(repo) == []
    assert "KEEP" in capsys.readouterr().out


def _sweep(repo: Path) -> int:
    return cmd_branch_sweep(
        argparse.Namespace(
            budget_ms=None,
            project_root=repo,
            json=False,
            all=False,
            clean=True,
            dry_run=False,
            remote=False,
            apply=True,
        )
    )


def test_branch_sweep_keeps_a_worktree_holding_an_untracked_source_file(repo: Path) -> None:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    moved = repo / "elsewhere" / _NAME
    moved.parent.mkdir()
    _git(repo, "worktree", "move", str(_worktree(repo)), str(moved))
    source = moved / "never_added.py"
    source.write_text("work = 1\n", encoding="utf-8")
    _sweep(repo)
    assert source.read_text(encoding="utf-8") == "work = 1\n"
    assert _events(repo) == []


def test_branch_sweep_clean_apply_disposes_the_same_way(repo: Path) -> None:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    # Under .claude/worktrees Claude Code owns the checkout; the sweep acts elsewhere.
    moved = repo / "elsewhere" / _NAME
    moved.parent.mkdir()
    _git(repo, "worktree", "move", str(_worktree(repo)), str(moved))
    code = cmd_branch_sweep(
        argparse.Namespace(
            budget_ms=None,
            project_root=repo,
            json=False,
            all=False,
            clean=True,
            dry_run=False,
            remote=False,
            apply=True,
        )
    )
    assert code == 0
    assert not moved.exists()
    assert _NAME not in _git(repo, "branch", "--list", _NAME)
    events = get_untracked_dir(repo) / EVENTS_FILE_NAME
    assert len(events.read_text().splitlines()) == 1


def test_a_live_process_inside_the_worktree_refuses(repo: Path) -> None:
    inside = _worktree(repo) / "untracked" / "scratch"
    assert _reap(repo, {42: inside}) == 1
    assert (_worktree(repo) / "untracked" / "qa" / "out.json").read_text() == "{}\n"
    assert _NAME in _git(repo, "branch", "--list", _NAME)
    assert _events(repo) == []


def test_a_git_lock_refuses(repo: Path) -> None:
    _git(repo, "worktree", "lock", str(_worktree(repo)))
    assert _reap(repo) == 1
    assert (_worktree(repo) / "untracked" / "qa" / "out.json").exists()
    assert _events(repo) == []


def test_a_keep_marker_refuses(repo: Path) -> None:
    marker = _worktree(repo) / "untracked" / "scratch" / "s-20261101T000000Z-abcdefgh"
    (marker / ".scratch-keep").write_text("keep\n", encoding="utf-8")
    assert _reap(repo) == 1
    assert (marker / "notes.md").exists()
    assert _events(repo) == []
