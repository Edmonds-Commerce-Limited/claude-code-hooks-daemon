"""A locked worktree's scratch stays where it is until the lock is gone (#1145).

``git worktree lock`` says "leave this alone". The move into ``ttl-24h`` ends in a deletion, so it
must read the lock as the whole reap does. Real repositories and real locks throughout; only the
clock is set ahead, so that every file is long quiet.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_hygiene_runner
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import (
    HygieneRunner,
    sweep_ttl_scratch_quietly,
)
from claude_code_hooks_daemon.core.scratch_ttl_runner import (
    MIGRATION_NOTICE_SECONDS,
    RECORD_NAME,
    TtlRunResult,
    read_or_announce,
)
from tests.support.done_worktree import add_done_worktree, git, git_environment, make_repo, write

_HOUR = 3600.0


class _Clock:
    """The clock of the scratch step, two days past the real one."""

    def __init__(self) -> None:
        self.now = time.time() + 48 * _HOUR

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return time.monotonic()


@pytest.fixture(autouse=True)
def _git_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(branch_hygiene_runner, "time", clock)
    return clock


@pytest.fixture
def repo(tmp_path: Path, clock: _Clock) -> Path:
    """A repository whose migration date has come."""
    repo = make_repo(tmp_path)
    (repo / "untracked" / "scratch").mkdir(parents=True)
    read_or_announce(repo / "untracked" / RECORD_NAME, clock.now - MIGRATION_NOTICE_SECONDS)
    return repo


@pytest.fixture
def own_root(tmp_path: Path, clock: _Clock) -> tuple[Path, Path, Path]:
    """A bare repository, its one worktree (locked) and a note in that worktree's scratch.

    With no main tree the worktree is its own scratch root, and its migration date has come.
    """
    source = make_repo(tmp_path)
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(source), str(bare))
    tree = tmp_path / "tree"
    git(bare, "worktree", "add", "-b", "side", str(tree))
    note = write(tree / "untracked" / "scratch" / "note.md")
    read_or_announce(tree / "untracked" / RECORD_NAME, clock.now - MIGRATION_NOTICE_SECONDS)
    git(bare, "worktree", "lock", str(tree))
    return bare, tree, note


def _tree_with_note(repo: Path, name: str) -> tuple[Path, Path]:
    tree = add_done_worktree(repo, name, tracked=f"{name}.txt")
    return tree, write(tree / "untracked" / "scratch" / "notes" / f"{name}.md")


def _moved(repo: Path) -> list[str]:
    folder = repo / "untracked" / "scratch" / "ttl-24h"
    found = folder.iterdir() if folder.is_dir() else ()
    return sorted(entry.name.partition("-")[2] for entry in found)


def _run(repo: Path) -> TtlRunResult:
    return sweep_ttl_scratch_quietly(repo, None)


class TestTheMove:
    def test_a_locked_worktree_keeps_its_scratch_on_every_run(
        self, repo: Path, clock: _Clock
    ) -> None:
        tree, note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", "--reason", "in use", str(tree))

        for _run_number in range(3):
            result = _run(repo)
            assert note.is_file()
            assert result.migrated == 0
            clock.now += 25 * _HOUR

        assert _moved(repo) == []

    def test_a_lock_with_no_reason_holds_too(self, repo: Path) -> None:
        tree, note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", str(tree))

        _run(repo)

        assert note.is_file()

    def test_an_unlocked_worktree_beside_it_still_moves(self, repo: Path) -> None:
        tree, note = _tree_with_note(repo, "held")
        _other, other_note = _tree_with_note(repo, "free")
        git(repo, "worktree", "lock", str(tree))
        write(repo / "untracked" / "scratch" / "root-note.txt")

        result = _run(repo)

        assert note.is_file()
        assert not other_note.exists()
        assert result.migrated == 2
        assert _moved(repo) == ["notes", "root-note.txt"]

    def test_it_moves_once_the_lock_is_gone(self, repo: Path, clock: _Clock) -> None:
        tree, note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", str(tree))
        _run(repo)
        git(repo, "worktree", "unlock", str(tree))
        clock.now += 30 * _HOUR

        result = _run(repo)

        assert result.migrated == 1
        assert not note.exists()
        assert _moved(repo) == ["notes"]

    def test_a_locked_worktree_that_is_its_own_scratch_root_keeps_it(
        self, own_root: tuple[Path, Path, Path]
    ) -> None:
        bare, tree, note = own_root

        result = _run(tree)

        assert note.is_file()
        assert result.migrated == 0

        git(bare, "worktree", "unlock", str(tree))
        assert _run(tree).migrated == 1


class TestTheWorktreeRecordsCannotBeRead:
    @pytest.fixture(autouse=True)
    def _unreadable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(_repo: Path) -> None:
            raise RuntimeError("git worktree list failed")

        monkeypatch.setattr(branch_hygiene_runner, "classify_worktrees", refuse)

    def test_a_root_that_may_be_a_locked_worktrees_own_keeps_everything(
        self, own_root: tuple[Path, Path, Path]
    ) -> None:
        _bare, tree, note = own_root

        result = _run(tree)

        assert note.is_file()
        assert result.migrated == 0
        assert result.skipped == (
            (tree / "untracked" / "scratch", "the worktree records could not be read"),
        )
        assert "locked" not in str(result.notice)

    def test_the_main_checkouts_own_scratch_still_moves(self, repo: Path) -> None:
        """git cannot lock a main checkout, so nothing about it is in doubt."""
        write(repo / "untracked" / "scratch" / "root-note.txt")

        assert _run(repo).migrated == 1


class TestWhatItSays:
    def test_the_line_names_the_worktree_and_the_way_on(self, repo: Path) -> None:
        tree, _note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", str(tree))

        result = _run(repo)

        assert result.notice is not None
        assert str(tree) in result.notice
        assert "locked" in result.notice
        assert "git worktree unlock" in result.notice
        assert [path for path, _why in result.skipped] == [tree / "untracked" / "scratch"]

    def test_it_is_said_after_the_migration_notice_has_ended(
        self, repo: Path, clock: _Clock
    ) -> None:
        tree, _note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", str(tree))
        _run(repo)
        clock.now += 72 * _HOUR

        notice = _run(repo).notice

        assert notice is not None
        assert str(tree) in notice

    def test_a_locked_worktree_with_nothing_to_move_is_not_named(self, repo: Path) -> None:
        tree = add_done_worktree(repo, "held", tracked="held.txt")
        write(tree / "untracked" / "scratch" / "ttl-24h" / "1-live" / "f")
        git(repo, "worktree", "lock", str(tree))

        result = _run(repo)

        assert result.skipped == ()
        assert str(tree) not in str(result.notice)

    def test_the_prompt_shows_it_once(self, repo: Path) -> None:
        tree, _note = _tree_with_note(repo, "held")
        git(repo, "worktree", "lock", str(tree))
        ticks = iter(float(n) for n in range(0, 100_000, 1_000))
        runner = HygieneRunner(
            sweep=lambda _repo, _config: HandoverRemoval(),
            record=lambda _repo: None,
            reapable=lambda _repo, _config, _skip: 0,
            prune=lambda _repo: (),
            start=lambda job: job(),
            clock=lambda: next(ticks),
        )
        config = BranchesConfig(default="main")

        runner.kick(repo, config)
        first = runner.take_report(repo)
        runner.kick(repo, config)

        assert first is not None
        assert str(tree) in first
        assert runner.take_report(repo) is None
