"""What the scratch sweep, the move into ``ttl-24h`` and the whole reap must leave alone (Plan 00665).

A repository in any shape, a mount, another checkout reached through a link, an entry still being
written, and a commit only a gone worktree's record holds. Real trees and real git throughout; the
clock, the change times and the mount table are injected.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.branch_hygiene_runner import _worktree_scratches
from claude_code_hooks_daemon.core.scratch_ttl import (
    OUTCOME_UNFINISHED,
    QUIET_SECONDS,
    collect_mount_points,
    migrate_scratch,
    sweep_scratch,
)
from claude_code_hooks_daemon.core.whole_worktree_reap import (
    PIN_DAYS,
    AutomaticWholeReap,
    OpenFiles,
)
from claude_code_hooks_daemon.core.worktree_side import write_origin_marker
from tests.support.done_worktree import (
    add_done_worktree,
    git,
    git_environment,
    make_repo,
    run_reap,
    write,
)

_NOW = 1_800_000_000
_MINUTE = 60
_DAY = 86_400
CONFIG = BranchesConfig(default="main")


def _file(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _bare(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-q", "--bare", str(path)], check=True, timeout=Timeout.GIT_WORKTREE
    )
    return path


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def _long_quiet(_path: Path) -> float:
    return float(_NOW - 30 * _DAY)


class TestABareRepositoryIsARepository:
    @pytest.mark.parametrize("inside", ["", "repo.git"])
    def test_the_sweep_leaves_it(self, tmp_path: Path, inside: str) -> None:
        entry = tmp_path / "ttl-24h" / f"{_NOW - 3 * _DAY}-mirror"
        _bare(entry / inside)

        report = sweep_scratch(tmp_path, now=float(_NOW))

        assert report.removed == ()
        assert report.left_for_the_worktree_rule == (entry,)
        assert (entry / inside / "HEAD").is_file()

    def test_the_move_leaves_it(self, tmp_path: Path) -> None:
        old = _bare(tmp_path / "old.git")

        report = migrate_scratch(
            tmp_path, (), now=float(_NOW), process_cwds=(), written_at=_long_quiet
        )

        assert report.moved == ()
        assert [path for path, _why in report.skipped] == [old]

    def test_a_directory_that_only_has_a_file_named_head_still_goes(self, tmp_path: Path) -> None:
        entry = tmp_path / "ttl-5m" / f"{_NOW - _DAY}-notes"
        _file(entry / "HEAD")

        assert sweep_scratch(tmp_path, now=float(_NOW)).removed == (entry,)


class TestAMountOnTheSameFilesystem:
    def test_the_sweep_fails_the_entry_with_nothing_removed(self, tmp_path: Path) -> None:
        entry = tmp_path / "ttl-5m" / f"{_NOW - _DAY}-box"
        precious = _file(entry / "mnt" / "precious")
        beside = _file(entry / "beside")

        report = sweep_scratch(
            tmp_path, now=float(_NOW), mount_points=lambda: (Path("/"), entry / "mnt")
        )

        assert report.failed == (entry,)
        assert report.removed == ()
        assert precious.is_file()
        assert beside.is_file()

    def test_a_mount_above_or_beside_an_entry_does_not_hold_it(self, tmp_path: Path) -> None:
        entry = tmp_path / "ttl-5m" / f"{_NOW - _DAY}-box"
        _file(entry / "f")
        mounts = (Path("/"), tmp_path, tmp_path / "ttl-5m" / f"{_NOW - _DAY}-box2")

        report = sweep_scratch(tmp_path, now=float(_NOW), mount_points=lambda: mounts)

        assert report.removed == (entry,)

    def test_a_mount_is_found_when_the_scratch_root_is_reached_through_a_link(
        self, tmp_path: Path
    ) -> None:
        """The table holds real paths, with a space written as an escape."""
        real = tmp_path / "real place" / "scratch"
        name = f"{_NOW - _DAY}-box"
        precious = _file(real / "ttl-5m" / name / "mnt" / "precious")
        (tmp_path / "linked").symlink_to(real.parent)
        linked = tmp_path / "linked" / "scratch"
        table = _file(
            tmp_path / "mountinfo",
            f"36 35 98:0 / {real / 'ttl-5m' / name / 'mnt'}".replace(" place", "\\040place")
            + " rw - ext4 /dev/root rw\n",
        )

        report = sweep_scratch(
            linked, now=float(_NOW), mount_points=lambda: collect_mount_points(table)
        )

        assert precious.is_file()
        assert report.failed == (linked / "ttl-5m" / name,)

    def test_a_mount_table_that_cannot_be_read_fails_the_entry(self, tmp_path: Path) -> None:
        entry = tmp_path / "ttl-5m" / f"{_NOW - _DAY}-box"
        _file(entry / "f")

        def unreadable() -> tuple[Path, ...]:
            raise PermissionError("no mount table")

        report = sweep_scratch(tmp_path, now=float(_NOW), mount_points=unreadable)

        assert report.failed == (entry,)
        assert (entry / "f").is_file()

    def test_the_mount_table_is_read_with_its_escapes(self, tmp_path: Path) -> None:
        table = _file(
            tmp_path / "mountinfo",
            "36 35 98:0 / /plain rw,noatime master:1 - ext4 /dev/root rw\n"
            "37 35 98:0 /a /with\\040space rw shared:2 - ext4 /dev/root rw\n",
        )

        assert collect_mount_points(table) == (Path("/plain"), Path("/with space"))

    @pytest.mark.parametrize("odd", ["\u2028", "\x85", "\x0c", "\x1c"])
    def test_only_a_newline_ends_a_line_of_the_mount_table(self, tmp_path: Path, odd: str) -> None:
        """The kernel escapes a space, a tab, a newline and a backslash, and nothing else."""
        table = _file(tmp_path / "mountinfo", f"36 35 98:0 / /u{odd}v rw - ext4 /dev/root rw\n")

        assert collect_mount_points(table) == (Path(f"/u{odd}v"),)

    def test_a_system_without_a_mount_table_has_none(self, tmp_path: Path) -> None:
        assert collect_mount_points(tmp_path / "absent") == ()


class TestOneSlowEntryNeverStopsTheOthers:
    def test_a_repository_is_recognised_before_its_tree_is_walked(self, tmp_path: Path) -> None:
        clone = tmp_path / "ttl-1m" / f"{_NOW - _DAY}-clone"
        _bare(clone / ".git")
        for n in range(60):
            _file(clone / f"d{n}" / "f")
        small = tmp_path / "ttl-5m" / f"{_NOW - _DAY}-small"
        _file(small / "f")
        ticks = iter(range(10_000))

        report = sweep_scratch(
            tmp_path, now=float(_NOW), clock=lambda: float(next(ticks)), budget_seconds=20.0
        )

        assert report.removed == (small,)
        assert report.left_for_the_worktree_rule == (clone,)

    def test_an_entry_too_large_to_walk_is_named_and_later_runs_reach_the_rest(
        self, tmp_path: Path
    ) -> None:
        huge = tmp_path / "ttl-1m" / f"{_NOW - _DAY}-huge"
        for n in range(60):
            _file(huge / f"d{n}" / "f")
        others = [tmp_path / "ttl-5m" / f"{_NOW - _DAY}-e{n}" for n in range(3)]
        for other in others:
            _file(other / "f")

        named = []
        for run in range(4):
            ticks = iter(range(10_000))
            report = sweep_scratch(
                tmp_path,
                now=float(_NOW + run),
                clock=lambda ticks=ticks: float(next(ticks)),
                budget_seconds=20.0,
            )
            named += [
                path for path, outcome, _age in report.events if outcome == OUTCOME_UNFINISHED
            ]

        assert [other for other in others if other.exists()] == []
        assert huge in named


class TestAnEntryStillBeingWrittenStays:
    """The move is repeated at each cleanup, so a path must not vanish under a running script."""

    @staticmethod
    def _written(fresh: Path, at: float) -> Callable[[Path], float]:
        return lambda path: at if path == fresh else _long_quiet(path)

    @pytest.mark.parametrize("fresh", ["", "a/b/deep.txt"])
    def test_one_written_a_minute_ago_stays_also_when_only_a_deep_file_is_new(
        self, tmp_path: Path, fresh: str
    ) -> None:
        entry = tmp_path / "work"
        _file(entry / "a" / "b" / "deep.txt")

        report = migrate_scratch(
            tmp_path,
            (),
            now=float(_NOW),
            process_cwds=(),
            written_at=self._written(entry / fresh, _NOW - _MINUTE),
        )

        assert report.moved == ()
        assert report.skipped == ((entry, "written to in the last 60 minutes"),)
        assert (entry / "a" / "b" / "deep.txt").is_file()

    def test_it_moves_once_quiet_for_over_60_minutes_stamped_with_that_time(
        self, tmp_path: Path
    ) -> None:
        entry = tmp_path / "work"
        deep = _file(entry / "a" / "deep.txt")
        written = self._written(deep, float(_NOW))

        at_the_limit = migrate_scratch(
            tmp_path, (), now=_NOW + QUIET_SECONDS, process_cwds=(), written_at=written
        )
        after = migrate_scratch(
            tmp_path, (), now=_NOW + QUIET_SECONDS + 1, process_cwds=(), written_at=written
        )

        assert at_the_limit.moved == ()
        assert len(after.moved) == 1
        assert _names(tmp_path / "ttl-24h") == [f"{_NOW + 3601}-work"]

    def test_the_walk_ends_at_the_first_path_that_was_just_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The move runs at every clean-up and has no budget, so a busy tree is not walked whole."""
        entry = tmp_path / "suite"
        for n in range(200):
            _file(entry / f"d{n}" / "f")
        real_scandir = os.scandir
        listed: list[object] = []

        def scandir(directory: Path) -> object:
            listed.append(directory)
            return real_scandir(directory)

        monkeypatch.setattr("os.scandir", scandir)
        report = migrate_scratch(
            tmp_path, (), now=float(_NOW), process_cwds=(), written_at=lambda _path: float(_NOW - 1)
        )

        assert report.moved == ()
        assert [each for each in listed if Path(str(each)).is_relative_to(entry)] == []

    def test_a_loose_file_just_written_stays_too(self, tmp_path: Path) -> None:
        loose = _file(tmp_path / "run.log")

        report = migrate_scratch(
            tmp_path,
            (),
            now=float(_NOW),
            process_cwds=(),
            written_at=self._written(loose, _NOW - 1),
        )

        assert report.moved == ()
        assert loose.is_file()

    def test_the_real_change_time_is_what_counts_never_an_old_mtime(self, tmp_path: Path) -> None:
        copied = _file(tmp_path / "copied-with-times")
        os.utime(copied, (1_000_000_000, 1_000_000_000))

        report = migrate_scratch(tmp_path, (), now=time.time(), process_cwds=())

        assert report.moved == ()
        assert copied.is_file()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_environment(monkeypatch, tmp_path)
    made = make_repo(tmp_path)
    git(made, "remote", "set-head", "origin", "main")
    return made


def _reaper(
    repo: Path, *, now: float, mounts: Callable[[], tuple[Path, ...]] = tuple
) -> AutomaticWholeReap:
    return AutomaticWholeReap(
        repo,
        CONFIG,
        "main",
        process_cwds=lambda: {1: Path("/elsewhere")},
        open_files_fn=OpenFiles,
        now_fn=lambda: now,
        mount_points_fn=mounts,
    )


def _later() -> float:
    return time.time() + 2 * _DAY


class TestAnotherCheckoutBehindALink:
    @pytest.fixture
    def linked(self, repo: Path, tmp_path: Path) -> tuple[Path, Path]:
        """A done worktree whose ``untracked`` is a link to another project's."""
        theirs = _file(tmp_path / "other" / "untracked" / "scratch" / "ttl-60m" / "1-live" / "f")
        _file(tmp_path / "other" / "untracked" / "scratch" / "their-notes")
        with (repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as exclude:
            exclude.write("untracked\n")
        tree = add_done_worktree(repo, "feature-1", tracked="feature-1.txt")
        if (tree / "untracked").is_dir():
            shutil.rmtree(tree / "untracked")
        (tree / "untracked").symlink_to(tmp_path / "other" / "untracked")
        return tree, theirs

    def test_the_whole_reap_moves_nothing_through_it(
        self, repo: Path, linked: tuple[Path, Path]
    ) -> None:
        tree, theirs = linked

        outcome = _reaper(repo, now=_later()).reap(tree)

        assert theirs.is_file(), outcome.line
        assert not outcome.removed
        assert "untracked is a link" in outcome.line
        assert f"rm {tree / 'untracked'}" in outcome.line, "it names the way on"
        assert _names(repo / "untracked" / "scratch" / "ttl-24h") == []

    def test_the_move_into_ttl_24h_does_not_take_it_as_a_source(
        self, repo: Path, linked: tuple[Path, Path]
    ) -> None:
        assert _worktree_scratches(repo, repo / "untracked" / "scratch").beside == ()

    def test_a_worktrees_own_plain_scratch_is_still_a_source(self, repo: Path) -> None:
        tree = add_done_worktree(repo, "feature-2", tracked="feature-2.txt")
        _file(tree / "untracked" / "scratch" / "note")

        assert _worktree_scratches(repo, repo / "untracked" / "scratch").beside == (
            tree / "untracked" / "scratch",
        )


class TestTheWholeReapAndMounts:
    def test_a_mount_inside_the_worktree_keeps_it(self, repo: Path) -> None:
        tree = add_done_worktree(repo, "feature-1", tracked="feature-1.txt")
        note = write(tree / "untracked" / "box" / "note")
        mount = tree / "untracked" / "box"

        outcome = _reaper(repo, now=_later(), mounts=lambda: (mount,)).reap(tree)

        assert not outcome.removed
        assert "a mount" in outcome.line
        assert (tree / "untracked" / "box" / "note").is_file(), note

    def test_a_mount_table_that_cannot_be_read_keeps_it_and_says_so(self, repo: Path) -> None:
        tree = add_done_worktree(repo, "feature-1", tracked="feature-1.txt")

        def unreadable() -> tuple[Path, ...]:
            raise PermissionError("no mount table")

        outcome = _reaper(repo, now=_later(), mounts=unreadable).reap(tree)

        assert not outcome.removed
        assert tree.is_dir()
        assert "the mount table could not be read" in outcome.line


class TestCommitsThatOnlyARecordHolds:
    def _only_here(self, tree: Path, message: str) -> str:
        return git(tree, "commit-tree", "-p", "HEAD", "-m", message, "HEAD^{tree}").strip()

    def test_a_gone_worktrees_own_ref_keeps_its_registration(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree = add_done_worktree(repo, "feature-1", tracked="feature-1.txt")
        only = self._only_here(tree, "only here")
        git(tree, "update-ref", "refs/worktree/keep", only)
        write_origin_marker(repo / ".git", tree.name, repo)
        shutil.rmtree(tree)

        run_reap(repo)

        said = capsys.readouterr().out
        assert only in said
        assert "KEEP" in said
        assert str(tree) in git(repo, "worktree", "list", "--porcelain")

    def test_a_gone_worktree_with_nothing_of_its_own_still_goes(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree = add_done_worktree(repo, "feature-1", tracked="feature-1.txt")
        write_origin_marker(repo / ".git", tree.name, repo)
        shutil.rmtree(tree)

        run_reap(repo)

        assert "REAPED feature-1: directory gone" in capsys.readouterr().out
        assert str(tree) not in git(repo, "worktree", "list", "--porcelain")

    def test_a_commit_another_reap_pinned_gets_its_own_14_days(self, repo: Path) -> None:
        trees = [add_done_worktree(repo, n, tracked=f"{n}.txt") for n in ("one", "two", "three")]
        shared = self._only_here(trees[0], "shared")
        for tree in trees:
            tip = git(tree, "rev-parse", "HEAD").strip()
            git(tree, "reset", "--quiet", "--hard", shared)
            git(tree, "reset", "--quiet", "--hard", tip)
        start = _later()

        assert _reaper(repo, now=start).reap(trees[0]).removed
        assert _reaper(repo, now=start + (PIN_DAYS - 1) * _DAY).reap(trees[1]).removed
        third = _reaper(repo, now=start + (PIN_DAYS + 1) * _DAY).reap(trees[2])

        assert third.removed, third.line
        refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/reaped").split()
        assert "refs/reaped/two/1" in refs
        assert git(repo, "rev-parse", "refs/reaped/two/1").strip() == shared

    def test_a_reap_that_is_tried_again_renews_its_pin_and_makes_no_second_one(
        self, repo: Path
    ) -> None:
        tree = add_done_worktree(repo, "one", tracked="one.txt")
        lost = self._only_here(tree, "lost")
        tip = git(tree, "rev-parse", "HEAD").strip()
        git(tree, "reset", "--quiet", "--hard", lost)
        git(tree, "reset", "--quiet", "--hard", tip)
        only = self._only_here(tree, "only here")
        # Refused only after the pins, unlike a refs/worktree/ one.
        git(tree, "update-ref", "refs/rewritten/keep", only)

        for day in range(3):
            outcome = _reaper(repo, now=_later() + day * _DAY).reap(tree)
            assert not outcome.removed
            assert only in outcome.line

        refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/reaped").split()
        assert refs == ["refs/reaped/one/1"]
