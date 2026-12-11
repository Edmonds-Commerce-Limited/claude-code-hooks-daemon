"""``scratch-sweep purge-archives`` (Plan 00657): dry run by default, --apply empties the store."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore
from claude_code_hooks_daemon.daemon.cli import cmd_scratch_sweep


def _args(repo: Path, *, apply: bool) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=repo,
        scratch_action="purge-archives",
        purge_apply=apply,
        apply=False,
        root=None,
        json=False,
        budget_seconds=5.0,
        max_inodes=1000,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    (tmp_path / "untracked").mkdir()
    store = tmp_path / "untracked" / "scratch-archive"
    with ArchiveStore.open(store):
        pass
    (store / "a.tar").write_bytes(b"z" * 10)
    return tmp_path


def test_dry_run_changes_nothing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cmd_scratch_sweep(_args(repo, apply=False)) == 0
    assert (repo / "untracked" / "scratch-archive" / "a.tar").exists()
    assert "would delete 1 archive" in capsys.readouterr().out


def test_apply_empties_the_store_and_records_one_event(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_scratch_sweep(_args(repo, apply=True)) == 0
    assert not (repo / "untracked" / "scratch-archive" / "a.tar").exists()
    events = (repo / "untracked" / "scratch-disposal-events.jsonl").read_text().splitlines()
    assert len(events) == 1
    assert "deleted 1 archive" in capsys.readouterr().out


def test_refused_outside_the_main_checkout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    (tmp_path / ".git").write_text("gitdir: /elsewhere")
    assert cmd_scratch_sweep(_args(tmp_path, apply=True)) == 1
    assert "main checkout" in capsys.readouterr().err
