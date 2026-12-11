"""``scratch-sweep references`` (Plan 00657): read-only list of tracked files naming scratch entries."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import cmd_scratch_sweep


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.md").write_text("intro\nsee untracked/scratch/s-2026-abc/out.txt here\n")
    (tmp_path / "b.md").write_text("Scratch is untracked/scratch/ in general.\n")
    (tmp_path / "c.py").write_text("# untracked/scratch/old-entry/x.py\n")
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01untracked/scratch/zzz\x00")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "untracked").mkdir()
    (tmp_path / "untracked" / "n.md").write_text("untracked/scratch/not-tracked/f\n")
    return tmp_path


def _args(repo: Path) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=repo,
        scratch_action="references",
        apply=False,
        root=None,
        json=False,
        budget_seconds=5.0,
        max_inodes=1000,
    )


def test_lists_tracked_files_with_concrete_references_and_changes_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = sorted(path.name for path in repo.rglob("*") if ".git" not in path.parts)
    assert cmd_scratch_sweep(_args(repo)) == 0
    out = capsys.readouterr().out
    assert "a.md:2: untracked/scratch/s-2026-abc/out.txt" in out
    assert "c.py:1: untracked/scratch/old-entry/x.py" in out
    assert "b.md" not in out
    assert "bin.dat" not in out
    assert "not-tracked" not in out
    assert "2 reference(s) in 2 tracked file(s)" in out
    assert before == sorted(path.name for path in repo.rglob("*") if ".git" not in path.parts)


def test_a_clean_tree_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.md").write_text("nothing\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    assert cmd_scratch_sweep(_args(tmp_path)) == 0
    assert "no tracked file names a scratch entry" in capsys.readouterr().out
