"""A prune that spares worktree records live on the other side (Plan 00646, Task 1.2).

``git worktree prune`` has no per-path form, so a record that may be live on
the other side of a shared checkout is locked for the length of the prune (git
skips locked records) and unlocked straight after.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.worktree_side import (
    SPARE_LOCK_REASON,
    mark_origin,
    prune_sparing_other_side,
    release_spare_lock,
)
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain

FOREIGN_ROOT = "/nonexistent-root"
TIMEOUT = 30.0


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _add(repo: Path, name: str) -> Path:
    path = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "-b", name, str(path))
    return path


def _foreign(repo: Path, name: str) -> Path:
    """A worktree recorded in the other side's form: missing here, live there."""
    wt = _add(repo, name)
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = Path(f"{FOREIGN_ROOT}/wts/{name}")
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return recorded


def _records(repo: Path) -> dict[Path, tuple[bool, str | None]]:
    listing = parse_worktree_porcelain(_git(repo, "worktree", "list", "--porcelain"))
    return {r.path: (r.locked, r.lock_reason) for r in listing}


def _gone_marked(repo: Path, name: str) -> Path:
    wt = _add(repo, name)
    mark_origin(wt, repo)
    shutil.rmtree(wt)
    return wt


class TestPruneSparingOtherSide:
    def test_foreign_side_record_survives_and_is_left_unlocked(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert recorded in outcome.spared
        assert _records(main_repo)[recorded] == (False, None)

    def test_unverifiable_record_survives(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-unmarked")
        shutil.rmtree(wt)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt in _records(main_repo)
        assert wt in outcome.spared

    def test_truly_gone_record_is_pruned(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-gone")
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is True
        assert wt not in _records(main_repo)
        assert outcome.spared == ()

    def test_live_worktree_untouched(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-live")
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert _records(main_repo)[wt] == (False, None)

    def test_someone_elses_lock_is_kept(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-held")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(recorded))
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert _records(main_repo)[recorded] == (True, "owner hold")

    def test_stale_spare_lock_on_a_truly_gone_record_is_lifted_and_pruned(
        self, main_repo: Path
    ) -> None:
        wt = _gone_marked(main_repo, "wt-stale")
        _git(main_repo, "worktree", "lock", "--reason", SPARE_LOCK_REASON, str(wt))
        prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert wt not in _records(main_repo)

    def test_from_a_linked_worktree(self, main_repo: Path) -> None:
        recorded = _foreign(main_repo, "wt-far")
        here = _add(main_repo, "wt-here")
        prune_sparing_other_side(here, timeout=TIMEOUT)
        assert _records(main_repo)[recorded] == (False, None)

    def test_unclassifiable_repository_is_not_pruned(self, tmp_path: Path) -> None:
        outcome = prune_sparing_other_side(tmp_path / "not-a-repo", timeout=TIMEOUT)
        assert outcome.pruned is False
        assert outcome.problems

    def test_a_failed_lock_cancels_the_prune_and_undoes_earlier_locks(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _foreign(main_repo, "wt-a")
        second = _foreign(main_repo, "wt-b")
        real = worktree_side.run_git

        def failing(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "lock") and args[-1] == str(second):
                return subprocess.CompletedProcess(list(args), 128, "", "fatal: injected")
            if args[:2] == ("worktree", "prune"):
                raise AssertionError("prune must not run after a failed lock")
            return real(cwd, *args, timeout=timeout)

        monkeypatch.setattr(worktree_side, "run_git", failing)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("injected" in p for p in outcome.problems)
        records = _records(main_repo)
        assert records[first] == (False, None)
        assert records[second] == (False, None)

    def test_a_passed_deadline_prunes_nothing(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-late")
        outcome = prune_sparing_other_side(
            main_repo, timeout=TIMEOUT, deadline=time.monotonic() - 1
        )
        assert outcome.pruned is False
        assert outcome.problems
        assert wt in _records(main_repo)

    def test_the_deadline_running_out_after_a_lock_still_unlocks(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded = _foreign(main_repo, "wt-slow")
        real = worktree_side.run_git
        now = [0.0]

        def slow(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "lock"):
                now[0] = 100.0
            return real(cwd, *args, timeout=TIMEOUT)

        monkeypatch.setattr(worktree_side, "run_git", slow)
        monkeypatch.setattr(worktree_side, "time", SimpleNamespace(monotonic=lambda: now[0]))
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT, deadline=50.0)
        assert outcome.pruned is False
        assert any("deadline" in p for p in outcome.problems)
        assert _records(main_repo)[recorded] == (False, None)

    def test_a_failed_prune_still_unlocks(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded = _foreign(main_repo, "wt-c")
        real = worktree_side.run_git

        def failing(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "prune"):
                return subprocess.CompletedProcess(list(args), 128, "", "fatal: prune broke")
            return real(cwd, *args, timeout=timeout)

        monkeypatch.setattr(worktree_side, "run_git", failing)
        outcome = prune_sparing_other_side(main_repo, timeout=TIMEOUT)
        assert outcome.pruned is False
        assert any("prune broke" in p for p in outcome.problems)
        assert _records(main_repo)[recorded] == (False, None)


class TestReleaseSpareLock:
    def test_releases_the_daemon_lock(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-r1")
        _git(main_repo, "worktree", "lock", "--reason", SPARE_LOCK_REASON, str(wt))
        assert release_spare_lock(main_repo, wt, timeout=TIMEOUT) is True
        assert _records(main_repo)[wt] == (False, None)

    def test_keeps_any_other_lock(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-r2")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(wt))
        assert release_spare_lock(main_repo, wt, timeout=TIMEOUT) is False
        assert _records(main_repo)[wt] == (True, "owner hold")

    def test_unlocked_worktree_is_a_no_op(self, main_repo: Path) -> None:
        wt = _add(main_repo, "wt-r3")
        assert release_spare_lock(main_repo, wt, timeout=TIMEOUT) is False


class TestMarkOrigin:
    def test_marked_then_deleted_worktree_is_truly_gone(self, main_repo: Path) -> None:
        wt = _gone_marked(main_repo, "wt-m")
        sides = {c.record.path: c.side for c in worktree_side.classify_worktrees(main_repo)}
        assert sides[wt] is worktree_side.WorktreeSide.TRULY_GONE

    def test_missing_git_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            mark_origin(tmp_path / "nowhere", tmp_path)
