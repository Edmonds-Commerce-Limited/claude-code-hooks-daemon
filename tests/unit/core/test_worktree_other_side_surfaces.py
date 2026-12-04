"""Prune-judging surfaces read the worktree side (Plan 00646, Task 1.4).

Real git repositories. A foreign-side record is simulated as test_worktree_side.py
does: both link files are rewritten to name another root, so the recorded path
looks missing from here while a worktree holding the branch is on disk.
"""

from __future__ import annotations

import argparse
import dataclasses
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    clean_sweep,
    cleanup_after_merge,
    linked_worktree_classified,
)
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_sweep import _where
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    collect_worktree_states,
    reap_refusal_reason,
)
from claude_code_hooks_daemon.core.worktree_side import (
    COULD_NOT_VERIFY_SIDE,
    JUDGE_FROM_OTHER_SIDE,
    WorktreeSide,
)
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

FOREIGN_ROOT = "/nonexistent-root"
_CONFIG = BranchesConfig(default="main")
_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(cwd)},
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / ".gitignore").write_text("untracked/\n.claude/worktrees/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-m", "init")
    return root


def _foreign_worktree(repo: Path, name: str) -> Path:
    """A merged branch's worktree made on the other side: its recorded path is foreign."""
    _git(repo, "checkout", "-b", name)
    (repo / f"{name}.txt").write_text(name, encoding="utf-8")
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-m", name)
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "-m", f"merge {name}", name)
    wt = repo / ".claude" / "worktrees" / name
    _git(repo, "worktree", "add", str(wt), name)
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = f"{FOREIGN_ROOT}/.claude/worktrees/{name}"
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return wt


def _old(_path: Path) -> float:
    return float(MINIMUM_AGE_SECONDS) + 1.0


class TestReapCollection:
    def test_a_foreign_side_worktree_is_collected_unreapable_with_the_other_side_note(
        self, repo: Path
    ) -> None:
        _foreign_worktree(repo, "agent-far")
        states = collect_worktree_states(repo, "main", age_fn=_old, process_cwds_fn=dict)
        assert [s.name for s in states] == ["agent-far"]
        assert states[0].side is WorktreeSide.FOREIGN_SIDE
        reason = reap_refusal_reason(states[0])
        assert reason is not None
        assert JUDGE_FROM_OTHER_SIDE in reason

    def test_an_unverifiable_worktree_is_never_reapable(self, repo: Path) -> None:
        wt = repo / ".claude" / "worktrees" / "agent-mystery"
        _git(repo, "worktree", "add", "-b", "agent-mystery", str(wt))
        subprocess.run(["rm", "-rf", str(wt)], check=True)
        states = collect_worktree_states(repo, "main", age_fn=_old, process_cwds_fn=dict)
        assert states[0].side is WorktreeSide.UNVERIFIABLE
        reason = reap_refusal_reason(states[0])
        assert reason is not None
        assert COULD_NOT_VERIFY_SIDE in reason
        assert "if this side made it: git worktree remove " in reason
        assert str(states[0].path) in reason

    def test_a_live_worktree_is_unchanged(self, repo: Path) -> None:
        wt = repo / ".claude" / "worktrees" / "agent-live"
        _git(repo, "worktree", "add", "-b", "agent-live", str(wt))
        states = collect_worktree_states(repo, "main", age_fn=_old, process_cwds_fn=dict)
        assert states[0].side is WorktreeSide.LIVE
        assert reap_refusal_reason(states[0]) is None

    def test_no_git_call_is_aimed_at_a_foreign_path(self, repo: Path) -> None:
        _foreign_worktree(repo, "agent-far")
        aimed: list[Path] = []

        def run(cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
            aimed.append(cwd)
            return subprocess.run(
                ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
            )

        collect_worktree_states(repo, "main", run_fn=run, age_fn=_old, process_cwds_fn=dict)
        assert Path(f"{FOREIGN_ROOT}/.claude/worktrees/agent-far") not in aimed


def _unverifiable_worktree(repo: Path, name: str) -> Path:
    """A merged branch whose worktree directory is gone and carries no origin marker."""
    wt = _foreign_worktree(repo, name)
    shutil.rmtree(wt)
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{wt}/.git\n")
    return wt


class TestBranchSweepLabelsTheSide:
    def test_unverifiable_is_labelled_with_its_route(self, repo: Path) -> None:
        wt = _unverifiable_worktree(repo, "mystery")
        record = build_inventory(repo, _CONFIG).records["mystery"]
        assert record.worktree_side == WorktreeSide.UNVERIFIABLE.value
        label = _where(record)
        assert COULD_NOT_VERIFY_SIDE in label
        assert str(wt) in label

    def test_a_missing_side_fails_closed(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        record = build_inventory(repo, _CONFIG).records["far"]
        assert COULD_NOT_VERIFY_SIDE in _where(dataclasses.replace(record, worktree_side=None))

    def test_unreadable_worktree_file_reads_as_worktree_unknown(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import claude_code_hooks_daemon.core.branch_inventory as module

        def boom(*_args: object) -> object:
            raise PermissionError("unreadable gitdir")

        _foreign_worktree(repo, "far")
        monkeypatch.setattr(module, "classify_listing", boom)
        record = build_inventory(repo, _CONFIG).records["far"]
        assert record.worktree_known is False
        assert "worktree unknown" in _where(record)

    def test_inventory_carries_the_side_and_the_path_is_labelled(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        inventory = build_inventory(repo, _CONFIG)
        record = inventory.records["far"]
        assert record.worktree_side == WorktreeSide.FOREIGN_SIDE.value
        assert JUDGE_FROM_OTHER_SIDE in _where(record)

    def test_a_live_worktree_path_is_not_labelled(self, repo: Path) -> None:
        wt = repo / ".claude" / "worktrees" / "here"
        _git(repo, "worktree", "add", "-b", "here", str(wt))
        record = build_inventory(repo, _CONFIG).records["here"]
        assert record.worktree_side == WorktreeSide.LIVE.value
        assert "judge" not in _where(record)


class TestCleanSkipsTheOtherSide:
    def test_classified_listing_names_the_side(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        assert linked_worktree_classified(repo)["far"].side is WorktreeSide.FOREIGN_SIDE

    def test_clean_sweep_skips_it_with_the_other_side_wording(self, repo: Path) -> None:
        wt = _foreign_worktree(repo, "far")
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert any(
            "far" in line and JUDGE_FROM_OTHER_SIDE in line for line in report.skipped
        ), report
        assert "far" in _git(repo, "branch", "--list")
        assert wt.is_dir()
        assert not any("worktree remove" in command for command in report.commands)

    def test_clean_sweep_skips_an_unverifiable_worktree(self, repo: Path) -> None:
        _unverifiable_worktree(repo, "mystery")
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert any(
            "mystery" in line and COULD_NOT_VERIFY_SIDE in line for line in report.skipped
        ), report
        assert "mystery" in _git(repo, "branch", "--list")

    def test_cleanup_after_merge_skips_an_unverifiable_worktree(self, repo: Path) -> None:
        _unverifiable_worktree(repo, "mystery")
        report = cleanup_after_merge(repo, ["mystery"], config=_CONFIG, target="main", mode="act")
        assert any(COULD_NOT_VERIFY_SIDE in line for line in report.skipped)
        assert report.deleted == ()
        assert "mystery" in _git(repo, "branch", "--list")

    def test_cleanup_after_merge_skips_it(self, repo: Path) -> None:
        _foreign_worktree(repo, "far")
        report = cleanup_after_merge(repo, ["far"], config=_CONFIG, target="main", mode="act")
        assert any(JUDGE_FROM_OTHER_SIDE in line for line in report.skipped)
        assert report.deleted == ()
        assert "far" in _git(repo, "branch", "--list")


class TestWorktreeReapCommand:
    def test_reap_keeps_a_foreign_side_worktree_and_names_the_other_side(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        wt = _foreign_worktree(repo, "agent-far")
        exit_code = cmd_worktree_reap(
            argparse.Namespace(
                project_root=str(repo),
                base_branch="main",
                reap=True,
                only=None,
                reap_branches=False,
            ),
            age_fn=_old,
            process_cwds_fn=dict,
        )
        out = capsys.readouterr().out
        assert exit_code == 1
        assert "KEEP" in out and JUDGE_FROM_OTHER_SIDE in out
        assert wt.is_dir()
        assert "agent-far" in _git(repo, "branch", "--list")
