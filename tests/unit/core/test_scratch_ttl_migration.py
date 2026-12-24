"""Scratch by declared time limit: the one-off migration (Plan 00665 DESIGN-scratch-ttl.md sections 6 and 8).

Every existing entry, in the main checkout's scratch and in each worktree's, is renamed into the main
``ttl-24h/`` as ``<migration time>-<name>``, so everything gets exactly 24 hours. An entry holding a
``.git``, one with a process inside, or one on another filesystem is skipped and named.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

from claude_code_hooks_daemon.core import scratch_ttl
from claude_code_hooks_daemon.core.scratch_ttl import migration_notice

_NOW = 1_800_000_000

#: Every path here was last written a month ago; the quiet rule has its own tests.
migrate_scratch = functools.partial(
    scratch_ttl.migrate_scratch, written_at=lambda _path: float(_NOW - 30 * 86_400)
)


def _write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class TestWhatMoves:
    def test_every_entry_of_the_main_scratch_is_stamped_into_ttl_24h_whole(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        _write(main / "old-notes" / "a.txt", "kept\n")
        _write(main / "loose.log")

        report = migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert _names(main / "ttl-24h") == [f"{_NOW}-loose.log", f"{_NOW}-old-notes"]
        assert (main / "ttl-24h" / f"{_NOW}-old-notes" / "a.txt").read_text(
            encoding="utf-8"
        ) == "kept\n"
        assert sorted(p.name for p in main.iterdir()) == ["ttl-24h"]
        assert len(report.moved) == 2

    def test_a_worktrees_scratch_moves_into_the_main_ttl_24h(self, tmp_path: Path) -> None:
        main = tmp_path / "main-scratch"
        main.mkdir()
        inner = tmp_path / "wt" / "untracked" / "scratch"
        _write(inner / "s-20261220T191049Z-aaaaaaaa" / "capture.txt")

        migrate_scratch(main, (inner,), now=float(_NOW), process_cwds=())

        assert _names(main / "ttl-24h") == [f"{_NOW}-s-20261220T191049Z-aaaaaaaa"]
        assert _names(inner) == []

    def test_the_same_name_from_two_places_gets_a_suffix_never_a_merge(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        _write(main / "notes" / "from-main.txt")
        inner = tmp_path / "wt" / "untracked" / "scratch"
        _write(inner / "notes" / "from-worktree.txt")

        migrate_scratch(main, (inner,), now=float(_NOW), process_cwds=())

        assert _names(main / "ttl-24h") == [f"{_NOW}-notes", f"{_NOW}-notes-2"]
        assert _names(main / "ttl-24h" / f"{_NOW}-notes") == ["from-main.txt"]
        assert _names(main / "ttl-24h" / f"{_NOW}-notes-2") == ["from-worktree.txt"]

    def test_an_empty_directory_already_at_the_target_name_is_never_replaced(
        self, tmp_path: Path
    ) -> None:
        # A plain rename onto an EMPTY directory replaces it silently; the claim must not.
        main = tmp_path / "main-scratch"
        _write(main / "x" / "mine.txt")
        (main / "ttl-24h" / f"{_NOW}-x").mkdir(parents=True)
        inode = os.lstat(main / "ttl-24h" / f"{_NOW}-x").st_ino

        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert os.lstat(main / "ttl-24h" / f"{_NOW}-x").st_ino == inode
        assert _names(main / "ttl-24h" / f"{_NOW}-x") == []
        assert _names(main / "ttl-24h" / f"{_NOW}-x-2") == ["mine.txt"]

    def test_a_file_already_at_the_target_name_is_never_replaced(self, tmp_path: Path) -> None:
        main = tmp_path / "main-scratch"
        _write(main / "x", "new\n")
        _write(main / "ttl-24h" / f"{_NOW}-x", "already here\n")

        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert (main / "ttl-24h" / f"{_NOW}-x").read_text(encoding="utf-8") == "already here\n"
        assert (main / "ttl-24h" / f"{_NOW}-x-2").read_text(encoding="utf-8") == "new\n"

    def test_an_entry_already_in_a_ttl_folder_is_left_exactly_as_it_is(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        stamped = _write(main / "ttl-5m" / f"{_NOW - 60}-probe" / "p.txt").parent
        _write(main / "loose")

        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert stamped.is_dir()
        assert _names(main / "ttl-5m") == [f"{_NOW - 60}-probe"]
        assert _names(main / "ttl-24h") == [f"{_NOW}-loose"]

    def test_the_stamp_is_the_migration_time_never_the_entrys_old_mtime(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        old = _write(main / "ancient").parent / "ancient"
        long_ago = float(_NOW - 400 * 86400)
        os.utime(old, (long_ago, long_ago))

        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert _names(main / "ttl-24h") == [f"{_NOW}-ancient"]

    def test_a_second_run_moves_nothing(self, tmp_path: Path) -> None:
        main = tmp_path / "main-scratch"
        _write(main / "one")
        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        again = migrate_scratch(main, (), now=float(_NOW + 3600), process_cwds=())

        assert again.moved == ()
        assert _names(main / "ttl-24h") == [f"{_NOW}-one"]

    def test_a_symlink_entry_moves_as_a_link_and_its_target_is_untouched(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        main.mkdir()
        target = _write(tmp_path / "elsewhere" / "keep.txt").parent
        (main / "link").symlink_to(target)

        migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        moved = main / "ttl-24h" / f"{_NOW}-link"
        assert moved.is_symlink()
        assert _names(target) == ["keep.txt"]


class TestWhatIsSkippedAndNamed:
    def test_an_entry_holding_a_git_is_left_in_place_and_named(self, tmp_path: Path) -> None:
        main = tmp_path / "main-scratch"
        clone = _write(main / "a-clone" / ".git" / "HEAD").parent.parent

        report = migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert clone.is_dir()
        assert report.skipped == ((clone, "holds a git repository: left for the worktree rule"),)

    def test_an_entry_with_a_process_inside_is_left_in_place_and_named(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        busy = _write(main / "busy" / "deep" / "f.txt").parent.parent

        report = migrate_scratch(main, (), now=float(_NOW), process_cwds=(busy / "deep",))

        assert busy.is_dir()
        assert report.skipped == ((busy, "a process has its working directory inside"),)

    def test_an_entry_on_another_filesystem_is_left_in_place_and_named(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        main.mkdir()
        inner = tmp_path / "wt" / "untracked" / "scratch"
        far = _write(inner / "far" / "f.txt").parent
        main_device = os.lstat(tmp_path).st_dev

        def device_of(path: Path) -> int:
            return main_device + 1 if path == far or far in path.parents else main_device

        report = migrate_scratch(
            main, (inner,), now=float(_NOW), process_cwds=(), device_of=device_of
        )

        assert far.is_dir()
        assert report.skipped == ((far, "on another filesystem"),)

    def test_a_rename_that_fails_is_reported_and_the_entry_is_left_never_deleted(
        self, tmp_path: Path
    ) -> None:
        main = tmp_path / "main-scratch"
        stuck = _write(main / "stuck" / "f.txt", "still here\n").parent
        _write(main / "fine")

        def rename(source: Path, target: Path) -> None:
            if source == stuck:
                raise PermissionError(source)
            source.rename(target)

        report = migrate_scratch(main, (), now=float(_NOW), process_cwds=(), rename=rename)

        assert (stuck / "f.txt").read_text(encoding="utf-8") == "still here\n"
        assert report.skipped == ((stuck, "could not be renamed: PermissionError"),)
        assert _names(main / "ttl-24h") == [f"{_NOW}-fine"]

    def test_a_live_sessions_own_directory_waits_for_that_session_to_end(
        self, tmp_path: Path
    ) -> None:
        # The session writes there by a cached absolute path, so no cwd is inside it.
        main = tmp_path / "main-scratch"
        live = _write(main / "s-20261220T191049Z-aaaaaaaa" / "reply.txt").parent
        ended = _write(main / "s-20261219T101010Z-bbbbbbbb" / "old.txt").parent

        first = migrate_scratch(
            main,
            (),
            now=float(_NOW),
            process_cwds=(),
            live_session_ids=("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",),
        )

        assert live.is_dir()
        assert first.skipped == ((live, "its session is still live: moved once it ends"),)
        assert _names(main / "ttl-24h") == [f"{_NOW}-{ended.name}"]

        later = migrate_scratch(
            main, (), now=float(_NOW + 3600), process_cwds=(), live_session_ids=()
        )

        assert not live.exists()
        assert later.skipped == ()
        assert f"{_NOW + 3600}-{live.name}" in _names(main / "ttl-24h")

    def test_a_cwd_given_as_the_real_path_is_found_through_a_symlinked_root(
        self, tmp_path: Path
    ) -> None:
        # /proc/<pid>/cwd is a REAL path; the configured root may run through a link.
        real = tmp_path / "real-workspace"
        _write(real / "scratch" / "busy" / "f.txt")
        linked = tmp_path / "workspace"
        linked.symlink_to(real)
        main = linked / "scratch"

        report = migrate_scratch(
            main, (), now=float(_NOW), process_cwds=(real / "scratch" / "busy",)
        )

        assert (real / "scratch" / "busy").is_dir()
        assert report.skipped == ((main / "busy", "a process has its working directory inside"),)

    def test_skips_never_stop_the_rest(self, tmp_path: Path) -> None:
        main = tmp_path / "main-scratch"
        _write(main / "a-clone" / ".git" / "HEAD")
        _write(main / "plain")

        report = migrate_scratch(main, (), now=float(_NOW), process_cwds=())

        assert len(report.skipped) == 1
        assert _names(main / "ttl-24h") == [f"{_NOW}-plain"]


class TestTheNotice:
    """The line SessionStart and the upgrade notes carry: what happened, and when it all goes."""

    def test_it_names_the_stamp_time_and_the_removal_time_in_utc(self) -> None:
        # 1_800_000_000 is 2027-01-15T08:00:00Z.
        notice = migration_notice(float(_NOW))

        assert "2027-01-15T08:00:00Z" in notice
        assert "2027-01-16T08:00:00Z" in notice
        assert "declared time limit" in notice
        assert "scratch new <name> --ttl" in notice

    def test_it_says_what_happens_to_what_is_made_straight_in_scratch_later(self) -> None:
        notice = migration_notice(float(_NOW))

        assert "quiet for 60 minutes" in notice
        assert "untracked/scratch/ttl-24h/<unix time>-<name>" in notice

    def test_it_says_there_is_no_keep(self) -> None:
        notice = migration_notice(float(_NOW))

        assert "file anything worth keeping where git carries it" in notice
