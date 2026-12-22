"""The refusals in front of a hold: side, cwd, open files, TTL, background (GitHub #1060, S1)."""

from __future__ import annotations

import ctypes
import json
import mmap
import os
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core import scratch_hold
from claude_code_hooks_daemon.core.merged_worktree_disposal import scratch_keeper
from claude_code_hooks_daemon.core.scratch_hold import hold_linked_entry
from claude_code_hooks_daemon.core.scratch_hold_store import HoldLimits, HoldRefused, HoldStore
from claude_code_hooks_daemon.core.worktree_side import ORIGIN_MARKER_FILE, mark_origin
from tests.unit.core.test_scratch_hold_store import vanish_on_scan

NOW = time.time() + 30 * 86_400  # a month on: every entry written by a test is long past its TTL
TTL = 24.0


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def main(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-m", "init")
    (repo / "untracked").mkdir()
    return repo


@pytest.fixture
def worktree(main: Path) -> Path:
    path = main / "wts" / "feature"
    _git(main, "worktree", "add", "-b", "feature", str(path))
    mark_origin(path, main)
    (path / "untracked" / "scratch").mkdir(parents=True)
    return path


@pytest.fixture
def events(main: Path) -> Path:
    return main / "untracked" / "scratch-disposal-events.jsonl"


@pytest.fixture
def store(main: Path, events: Path) -> HoldStore:
    return HoldStore(main / "untracked" / "scratch-held", HoldLimits(10, 10**6), events_path=events)


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    root.mkdir()
    return root


def _entry(worktree: Path, name: str = "note") -> Path:
    entry = worktree / "untracked" / "scratch" / name
    entry.mkdir()
    (entry / "a.txt").write_text("hello")
    return entry


def _hold(
    store: HoldStore,
    main: Path,
    worktree: Path,
    proc: Path,
    *,
    ttl: float | None = TTL,
    background: tuple[str, ...] = (),
) -> None:
    hold_linked_entry(
        store,
        main_checkout=main,
        worktree=worktree,
        name="note",
        now=NOW,
        ttl_hours=ttl,
        proc_root=proc,
        background_texts=background,
    )


def self_as_a_process(proc: Path) -> None:
    """Make this test process one entry of the fake process table, read through ``/proc/self``."""
    (proc / str(os.getpid())).symlink_to("/proc/self")


def _refused(events: Path) -> list[dict[str, object]]:
    if not events.exists():
        return []
    lines = [json.loads(line) for line in events.read_text().splitlines() if line]
    return [each for each in lines if each["event"] == "scratch-hold-refused"]


class TestSide:
    def test_a_linked_worktree_entry_marked_for_this_side_is_held(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        _hold(store, main, worktree, proc)
        assert not entry.exists()
        assert store.list().count == 1

    def test_the_main_checkouts_scratch_root_is_refused(
        self, store: HoldStore, main: Path, proc: Path, events: Path
    ) -> None:
        entry = main / "untracked" / "scratch" / "note"
        entry.mkdir(parents=True)
        (entry / "a.txt").write_text("hello")
        with pytest.raises(HoldRefused, match="main checkout"):
            _hold(store, main, main, proc)
        assert (entry / "a.txt").read_text() == "hello"
        assert len(_refused(events)) == 1

    def test_a_worktree_with_no_origin_marker_is_refused(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        for marker in (main / ".git" / "worktrees").glob(f"*/{ORIGIN_MARKER_FILE}"):
            marker.unlink()
        with pytest.raises(HoldRefused, match="origin"):
            _hold(store, main, worktree, proc)
        assert entry.exists()

    def test_a_marker_naming_another_side_is_refused(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, tmp_path: Path
    ) -> None:
        entry = _entry(worktree)
        mark_origin(worktree, tmp_path / "some-other-side" / "checkout")
        with pytest.raises(HoldRefused, match="origin"):
            _hold(store, main, worktree, proc)
        assert entry.exists()

    def test_a_directory_that_is_no_worktree_is_refused(
        self, store: HoldStore, main: Path, proc: Path, tmp_path: Path
    ) -> None:
        plain = tmp_path / "plain"
        (plain / "untracked" / "scratch" / "note").mkdir(parents=True)
        with pytest.raises(HoldRefused, match="linked worktree"):
            _hold(store, main, plain, proc)
        assert (plain / "untracked" / "scratch" / "note").is_dir()


class TestProcesses:
    def test_a_process_cwd_anywhere_in_the_worktree_keeps_the_entry(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, events: Path
    ) -> None:
        entry = _entry(worktree)
        (worktree / "src").mkdir()
        (proc / "4242").mkdir()
        (proc / "4242" / "cwd").symlink_to(worktree / "src")
        with pytest.raises(HoldRefused, match="cwd"):
            _hold(store, main, worktree, proc)
        assert entry.exists()
        assert len(_refused(events)) == 1

    def test_a_process_cwd_elsewhere_does_not_keep_it(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, tmp_path: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "4242").mkdir()
        (proc / "4242" / "cwd").symlink_to(tmp_path)
        _hold(store, main, worktree, proc)
        assert not entry.exists()

    def test_an_open_file_under_the_entry_refuses_the_hold(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "77" / "fd").mkdir(parents=True)
        (proc / "77" / "fd" / "3").symlink_to(entry / "a.txt")
        with pytest.raises(HoldRefused, match="open"):
            _hold(store, main, worktree, proc)
        assert (entry / "a.txt").read_text() == "hello"

    def test_an_open_file_the_process_deleted_still_refuses(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "77" / "fd").mkdir(parents=True)
        (proc / "77" / "fd" / "3").symlink_to(f"{entry}/gone.txt (deleted)")
        with pytest.raises(HoldRefused, match="open"):
            _hold(store, main, worktree, proc)

    def test_an_open_file_elsewhere_does_not_refuse(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, tmp_path: Path
    ) -> None:
        entry = _entry(worktree)
        (tmp_path / "other.txt").write_text("o")
        (proc / "77" / "fd").mkdir(parents=True)
        (proc / "77" / "fd" / "3").symlink_to(tmp_path / "other.txt")
        (proc / "77" / "fd" / "4").symlink_to("socket:[1234]")
        _hold(store, main, worktree, proc)
        assert not entry.exists()

    def test_a_sibling_entry_with_a_similar_name_is_not_under_the_entry(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree, "note")
        sibling = _entry(worktree, "note-two")
        (proc / "77" / "fd").mkdir(parents=True)
        (proc / "77" / "fd" / "3").symlink_to(sibling / "a.txt")
        _hold(store, main, worktree, proc)
        assert not entry.exists()

    def test_a_background_command_naming_the_worktree_keeps_the_entry(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        with pytest.raises(HoldRefused, match="background"):
            _hold(store, main, worktree, proc, background=(f"make -C {worktree} build",))
        assert entry.exists()

    def test_an_unrelated_background_command_does_not(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        _hold(store, main, worktree, proc, background=("sleep 100",))
        assert not entry.exists()

    def test_an_unreadable_proc_listing_refuses(
        self, store: HoldStore, main: Path, worktree: Path, tmp_path: Path
    ) -> None:
        entry = _entry(worktree)
        with pytest.raises(HoldRefused, match="process"):
            _hold(store, main, worktree, tmp_path / "no-such-proc")
        assert entry.exists()


class TestTtl:
    @pytest.mark.parametrize("ttl", [None, 0.0, -1.0, float("nan"), float("inf")])
    def test_a_never_or_unusable_ttl_keeps_everything(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, ttl: float | None
    ) -> None:
        entry = _entry(worktree)
        with pytest.raises(HoldRefused, match="TTL"):
            _hold(store, main, worktree, proc, ttl=ttl)
        assert (entry / "a.txt").read_text() == "hello"
        assert store.list().count == 0

    def test_an_entry_inside_its_ttl_is_kept(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        with pytest.raises(HoldRefused, match="TTL"):
            hold_linked_entry(
                store,
                main_checkout=main,
                worktree=worktree,
                name="note",
                now=time.time(),
                ttl_hours=TTL,
                proc_root=proc,
            )
        assert entry.exists()


class TestMappedFiles:
    def test_a_file_mapped_under_the_entry_refuses_the_hold(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "88").mkdir()
        (proc / "88" / "maps").write_text(
            f"7f00-7f01 r--p 00000000 08:01 123                  {entry}/a.txt\n"
        )
        with pytest.raises(HoldRefused, match="mapped"):
            _hold(store, main, worktree, proc)
        assert entry.exists()

    def test_a_deleted_mapping_under_the_entry_still_refuses(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "88").mkdir()
        (proc / "88" / "maps").write_text(
            f"7f00-7f01 r--p 00000000 08:01 123    {entry}/gone.txt (deleted)\n"
        )
        with pytest.raises(HoldRefused, match="mapped"):
            _hold(store, main, worktree, proc)

    def test_a_mapping_elsewhere_or_anonymous_does_not_refuse(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path, tmp_path: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "88").mkdir()
        (proc / "88" / "maps").write_text(
            f"7f00-7f01 r--p 00000000 08:01 123    {tmp_path}/lib.so\n"
            "7f02-7f03 rw-p 00000000 00:00 0\n"
            "7f04-7f05 rw-p 00000000 00:00 0          [heap]\n"
        )
        _hold(store, main, worktree, proc)
        assert not entry.exists()

    def test_a_real_mmap_of_a_file_under_the_entry_refuses(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        self_as_a_process(proc)
        # mmap.mmap keeps a duplicate descriptor of its own, which would be refused as an open
        # file; map through libc and close the descriptor so only the mapping keeps the file.
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mmap.restype = ctypes.c_void_p
        libc.mmap.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_long,
        ]
        libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        length = mmap.PAGESIZE
        fd = os.open(entry / "a.txt", os.O_RDONLY)
        try:
            address = libc.mmap(None, length, mmap.PROT_READ, mmap.MAP_SHARED, fd, 0)
        finally:
            os.close(fd)
        assert address not in (None, ctypes.c_void_p(-1).value)
        try:
            with pytest.raises(HoldRefused, match="mapped"):
                _hold(store, main, worktree, proc)
        finally:
            libc.munmap(address, length)
        assert entry.exists()


class TestRealProcessState:
    def test_a_real_open_descriptor_under_the_entry_refuses(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        self_as_a_process(proc)
        with (entry / "a.txt").open("rb"):
            with pytest.raises(HoldRefused, match="open"):
                _hold(store, main, worktree, proc)
        assert (entry / "a.txt").read_text() == "hello"

    def test_the_same_process_with_no_file_open_does_not_refuse(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        self_as_a_process(proc)
        _hold(store, main, worktree, proc)
        assert not entry.exists()


class TestVanishAndBudget:
    def test_a_node_gone_while_the_ttl_is_judged_is_a_refusal(
        self,
        store: HoldStore,
        main: Path,
        worktree: Path,
        proc: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        entry = _entry(worktree)
        (entry / "sub").mkdir()
        (entry / "sub" / "b.txt").write_text("b")
        vanish_on_scan(monkeypatch, "sub", "b.txt", nth=2)
        with pytest.raises(HoldRefused, match="changed|vanished|gone"):
            _hold(store, main, worktree, proc)
        monkeypatch.undo()
        assert (entry / "a.txt").read_text() == "hello"
        assert store.list().count == 0

    def test_a_ttl_walk_cut_short_is_a_refusal(
        self,
        store: HoldStore,
        main: Path,
        worktree: Path,
        proc: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        entry = _entry(worktree)
        for index in range(5):
            (entry / f"f{index}").write_text("x")
        monkeypatch.setattr(scratch_hold, "MAX_PLAIN_NODES", 2)
        with pytest.raises(HoldRefused, match="walk|inode"):
            _hold(store, main, worktree, proc)
        assert entry.exists()
        assert store.list().count == 0


class TestReap:
    def test_scratch_keeper_names_nothing_once_the_entry_is_held(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        _entry(worktree)
        config = ScratchConfig()
        before = scratch_keeper(worktree, config, NOW)
        assert before is not None
        _hold(store, main, worktree, proc)
        assert scratch_keeper(worktree, config, NOW) is None

    def test_a_refused_hold_frees_nothing_for_the_reap(
        self, store: HoldStore, main: Path, worktree: Path, proc: Path
    ) -> None:
        entry = _entry(worktree)
        (proc / "77" / "fd").mkdir(parents=True)
        (proc / "77" / "fd" / "3").symlink_to(entry / "a.txt")
        config = ScratchConfig()
        before = scratch_keeper(worktree, config, NOW)
        with pytest.raises(HoldRefused):
            _hold(store, main, worktree, proc)
        assert scratch_keeper(worktree, config, NOW) == before
