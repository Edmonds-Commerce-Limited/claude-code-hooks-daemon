"""``is_clean_merge``: a two-parent merge whose tree is exactly git's re-merge of its parents."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.clean_merge import is_clean_merge

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=repo, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str, text: str | None = None) -> None:
    (repo / name).write_text(text if text is not None else name)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", f"add {name}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """main with one commit, and ``side`` one commit off it."""
    _git(tmp_path, "init", "-b", "main")
    _commit(tmp_path, "base.txt")
    _git(tmp_path, "checkout", "-b", "side")
    _commit(tmp_path, "side.txt")
    _git(tmp_path, "checkout", "main")
    _commit(tmp_path, "main.txt")
    return tmp_path


def test_a_plain_merge_is_clean(repo: Path) -> None:
    _git(repo, "merge", "--no-ff", "-m", "m", "side")
    assert is_clean_merge(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_merge_with_a_change_folded_in_is_not_clean(repo: Path) -> None:
    _git(repo, "merge", "--no-ff", "--no-commit", "side")
    _commit(repo, "extra.txt")
    assert not is_clean_merge(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_conflict_resolved_by_hand_is_not_clean(repo: Path) -> None:
    _git(repo, "checkout", "side")
    _commit(repo, "both.txt", "side\n")
    _git(repo, "checkout", "main")
    _commit(repo, "both.txt", "main\n")
    done = subprocess.run(
        ["git", "merge", "--no-ff", "-m", "m", "side"], cwd=repo, env=_ENV, capture_output=True
    )
    assert done.returncode != 0
    (repo / "both.txt").write_text("resolved\n")
    _git(repo, "add", "both.txt")
    _git(repo, "commit", "--no-edit")
    assert not is_clean_merge(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_single_parent_commit_is_not_a_clean_merge(repo: Path) -> None:
    assert not is_clean_merge(repo, _git(repo, "rev-parse", "HEAD"))


def test_an_octopus_is_not_a_clean_merge(repo: Path) -> None:
    _git(repo, "checkout", "-b", "third", "main~1")
    _commit(repo, "third.txt")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "-m", "octopus", "side", "third")
    assert not is_clean_merge(repo, _git(repo, "rev-parse", "HEAD"))


def test_an_unknown_commit_is_not_a_clean_merge(repo: Path) -> None:
    assert not is_clean_merge(repo, "0" * 40)
