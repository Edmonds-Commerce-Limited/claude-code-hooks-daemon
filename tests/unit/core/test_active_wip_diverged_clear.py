"""Merging two diverged ledgers never brings back an entry one side cleared."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import Entry, read_active_wip
from tests.conftest import HERMETIC_GIT_EMAIL


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ},
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(path, "config", "user.name", "t")
    return path


def _entry(name: str, set_at: str = "2026-01-01T00:00:00Z") -> Entry:
    return Entry(name, "seat", "held", set_at)


def _diverge(
    repo: Path,
    base: list[Entry],
    local: list[Entry],
    remote: list[Entry],
) -> set[str]:
    """Commit ``base``, then ``local`` and ``remote`` on it; the merged ledger's names."""
    root = active_wip._commit(repo, {e.branch: e for e in base}, None, "base")
    mine = active_wip._commit(repo, {e.branch: e for e in local}, root, "local")
    theirs = active_wip._commit(repo, {e.branch: e for e in remote}, root, "remote")
    _git(repo, "update-ref", active_wip.ACTIVE_WIP_REF, mine)
    _git(repo, "update-ref", active_wip.tracking_ref("origin"), theirs)
    reading = read_active_wip(repo, remote="origin", fetch=False)
    return {entry.branch for entry in reading.entries}


class TestClearsWinOverTheUnion:
    def test_a_local_clear_beats_the_untouched_remote_copy(self, repo: Path) -> None:
        a, b, c = _entry("a"), _entry("b"), _entry("c")
        assert _diverge(repo, [a, b], [b], [a, b, c]) == {"b", "c"}

    def test_a_remote_clear_beats_the_untouched_local_copy(self, repo: Path) -> None:
        a, b, c = _entry("a"), _entry("b"), _entry("c")
        assert _diverge(repo, [a, b], [a, b, c], [b]) == {"b", "c"}

    def test_an_entry_re_added_after_the_clear_stays(self, repo: Path) -> None:
        old, newer = _entry("a"), _entry("a", "2026-02-01T00:00:00Z")
        assert _diverge(repo, [old], [], [newer]) == {"a"}

    def test_two_additions_still_union(self, repo: Path) -> None:
        assert _diverge(repo, [], [_entry("a")], [_entry("b")]) == {"a", "b"}
