"""The scratch hold store: hold, restore and list, with no delete path (GitHub #1060, S1)."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_hold_store
from claude_code_hooks_daemon.core.scratch_hold_store import (
    HoldBudgetSpent,
    HoldLimits,
    HoldRefused,
    HoldStore,
)

NOW = 1_800_000_000.0


def _events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    root = tmp_path / "main" / "untracked" / "scratch"
    root.mkdir(parents=True)
    return root


@pytest.fixture
def events(tmp_path: Path) -> Path:
    return tmp_path / "main" / "untracked" / "scratch-disposal-events.jsonl"


def _store(tmp_path: Path, events: Path, ids: int = 10, size: int = 10**6) -> HoldStore:
    return HoldStore(
        tmp_path / "main" / "untracked" / "scratch-held", HoldLimits(ids, size), events_path=events
    )


def _entry(scratch: Path, name: str = "note", body: str = "hello") -> Path:
    entry = scratch / name
    entry.mkdir()
    (entry / "a.txt").write_text(body)
    (entry / "sub").mkdir()
    (entry / "sub" / "b.txt").write_text(body * 2)
    return entry


class TestHold:
    def test_hold_moves_the_entry_into_the_store(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        entry = _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        assert not entry.exists()
        assert record.hold_id.startswith("h-")
        assert record.entry_name == "note"
        assert record.bytes == len("hello") * 3
        assert (store.path / record.hold_id / "content" / "a.txt").read_text() == "hello"

    def test_the_hold_is_recorded_and_announced(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        record = _store(tmp_path, events).hold(scratch, "note", now=NOW)
        written = json.loads(
            (tmp_path / "main/untracked/scratch-held" / record.hold_id / "record.json").read_text()
        )
        assert written["state"] == "held"
        assert written["origin_dir"] == str(scratch)
        assert written["entry_name"] == "note"
        lines = [each for each in _events(events) if each["event"] == "scratch-hold"]
        assert len(lines) == 1
        assert lines[0]["id"] == record.hold_id

    def test_a_link_inside_is_moved_as_a_link_and_never_followed(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("precious")
        entry = _entry(scratch)
        (entry / "lnk").symlink_to(outside)
        record = _store(tmp_path, events).hold(scratch, "note", now=NOW)
        moved = tmp_path / "main/untracked/scratch-held" / record.hold_id / "content" / "lnk"
        assert moved.is_symlink()
        assert moved.readlink() == outside
        assert (outside / "keep.txt").read_text() == "precious"

    def test_an_entry_that_is_itself_a_link_is_refused(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        target = tmp_path / "target"
        target.mkdir()
        (target / "f").write_text("x")
        (scratch / "lnk").symlink_to(target)
        with pytest.raises(HoldRefused, match="link"):
            _store(tmp_path, events).hold(scratch, "lnk", now=NOW)
        assert (scratch / "lnk").is_symlink()
        assert (target / "f").read_text() == "x"

    def test_a_missing_entry_is_refused(self, tmp_path: Path, scratch: Path, events: Path) -> None:
        with pytest.raises(HoldRefused, match="not found"):
            _store(tmp_path, events).hold(scratch, "nope", now=NOW)

    def test_a_name_that_is_not_one_plain_entry_is_refused(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        with pytest.raises(HoldRefused, match="name"):
            _store(tmp_path, events).hold(scratch, "../x", now=NOW)


class TestLimits:
    def test_at_the_id_limit_a_hold_is_refused_as_store_full(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events, ids=1)
        _entry(scratch, "one")
        _entry(scratch, "two")
        store.hold(scratch, "one", now=NOW)
        with pytest.raises(HoldRefused, match="store full"):
            store.hold(scratch, "two", now=NOW)
        assert (scratch / "two" / "a.txt").read_text() == "hello"
        refused = [each for each in _events(events) if each["event"] == "scratch-hold-refused"]
        assert len(refused) == 1
        assert "store full" in str(refused[0]["reason"])
        assert refused[0]["name"] == "two"

    def test_a_hold_that_would_pass_the_byte_limit_is_refused_as_store_full(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events, size=20)
        _entry(scratch, "one")
        _entry(scratch, "two")
        store.hold(scratch, "one", now=NOW)  # 15 bytes
        with pytest.raises(HoldRefused, match="store full"):
            store.hold(scratch, "two", now=NOW)
        assert (scratch / "two").is_dir()
        assert store.list().count == 1

    def test_an_entry_exactly_filling_the_byte_limit_is_held(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events, size=15)
        store.hold(scratch, "note", now=NOW)
        assert store.list().bytes == 15

    def test_a_refusal_deletes_nothing_already_held(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events, ids=1)
        _entry(scratch, "one")
        _entry(scratch, "two")
        held = store.hold(scratch, "one", now=NOW)
        with pytest.raises(HoldRefused):
            store.hold(scratch, "two", now=NOW)
        assert (store.path / held.hold_id / "content" / "a.txt").exists()
        assert store.list().count == 1


class TestHeldShare:
    """A full store names the held share and the route out (GitHub #1060, S1)."""

    def test_a_refusal_at_the_byte_limit_names_the_held_share_and_the_route(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events, size=15)
        _entry(scratch, "one")
        _entry(scratch, "two")
        store.hold(scratch, "one", now=NOW)
        with pytest.raises(HoldRefused) as caught:
            store.hold(scratch, "two", now=NOW)
        text = str(caught.value)
        assert "held share" in text
        assert "15 bytes" in text
        assert "restore-held" in text
        assert "nothing expires held content" in text
        reason = str(next(e for e in _events(events) if e["event"] == "scratch-hold-refused"))
        assert "restore-held" in reason

    def test_a_refusal_at_the_id_limit_names_the_route_too(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events, ids=1)
        _entry(scratch, "one")
        _entry(scratch, "two")
        store.hold(scratch, "one", now=NOW)
        with pytest.raises(HoldRefused, match="restore-held"):
            store.hold(scratch, "two", now=NOW)

    def test_the_listing_knows_when_a_limit_is_reached(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch, "one")
        store = _store(tmp_path, events, size=15)
        assert not store.list().full
        store.hold(scratch, "one", now=NOW)
        assert store.list().full

    def test_read_held_share_reads_without_creating_or_locking_the_store(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "main" / "untracked" / "scratch-held"
        listing = scratch_hold_store.read_held_share(path, HoldLimits(3, 9))
        assert (listing.count, listing.bytes, listing.limits) == (0, 0, HoldLimits(3, 9))
        assert not path.exists()

    def test_read_held_share_counts_what_is_held(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch, "one")
        store = _store(tmp_path, events)
        store.hold(scratch, "one", now=NOW)
        listing = scratch_hold_store.read_held_share(store.path, store.limits)
        assert (listing.count, listing.bytes) == (1, 15)

    def test_the_status_line_shows_ids_and_bytes_beside_their_own_limits(self) -> None:
        listing = scratch_hold_store.HoldListing(2, 30, NOW, HoldLimits(500, 1000), ())
        (line,) = scratch_hold_store.hold_status_lines(listing)
        assert "held: 2 ids / 30 bytes (limits 500 ids / 1000 bytes)" in line
        assert "not counted in the scratch cap" in line
        assert "restore-held" not in line

    def test_a_full_store_status_names_the_route_out(self) -> None:
        listing = scratch_hold_store.HoldListing(2, 30, NOW, HoldLimits(2, 1000), ())
        text = " ".join(scratch_hold_store.hold_status_lines(listing))
        assert "restore-held" in text
        assert "nothing expires held content" in text


class TestList:
    def test_an_empty_store_lists_nothing_and_shows_the_limits(
        self, tmp_path: Path, events: Path
    ) -> None:
        listing = _store(tmp_path, events, ids=7, size=99).list()
        assert (listing.count, listing.bytes, listing.oldest_held_at) == (0, 0, None)
        assert listing.limits == HoldLimits(7, 99)
        assert listing.records == ()

    def test_the_listing_shows_count_bytes_and_the_oldest_hold(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        store = _store(tmp_path, events)
        _entry(scratch, "one")
        _entry(scratch, "two")
        store.hold(scratch, "two", now=NOW + 50)
        store.hold(scratch, "one", now=NOW)
        listing = store.list()
        assert listing.count == 2
        assert listing.bytes == 30
        assert listing.oldest_held_at == NOW
        assert {each.entry_name for each in listing.records} == {"one", "two"}

    def test_listing_does_not_create_the_store(self, tmp_path: Path, events: Path) -> None:
        store = _store(tmp_path, events)
        store.list()
        assert not store.path.exists()


class TestRestore:
    def test_restore_is_byte_identical_including_modes_and_times(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        entry = _entry(scratch)
        script = entry / "run.sh"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o750)
        os.utime(script, ns=(1_000_000_000, 1_000_000_000))
        (entry / "ln").symlink_to("a.txt")
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        restored = store.restore(record.hold_id)
        assert restored.path == entry
        assert script.read_text() == "#!/bin/sh\n"
        assert script.stat().st_mode & 0o777 == 0o750
        assert script.stat().st_mtime_ns == 1_000_000_000
        assert (entry / "ln").is_symlink()
        assert restored.changed is False

    def test_restore_leaves_the_record_and_lists_it_no_more(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        store.restore(record.hold_id)
        assert store.list().count == 0
        written = json.loads((store.path / record.hold_id / "record.json").read_text())
        assert written["state"] == "restored"
        assert any(each["event"] == "scratch-held-restore" for each in _events(events))

    def test_a_changed_tree_restores_without_a_flag_and_says_so(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        entry = _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        (store.path / record.hold_id / "content" / "added.txt").write_text("new")
        restored = store.restore(record.hold_id)
        assert restored.changed is True
        assert (entry / "added.txt").read_text() == "new"

    def test_restore_refuses_an_existing_destination(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        (scratch / "note").write_text("someone else's")
        with pytest.raises(HoldRefused, match="exists"):
            store.restore(record.hold_id)
        assert (scratch / "note").read_text() == "someone else's"
        assert (store.path / record.hold_id / "content" / "a.txt").exists()

    def test_a_dangling_link_at_the_destination_counts_as_present(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        (scratch / "note").symlink_to(tmp_path / "gone")
        with pytest.raises(HoldRefused, match="exists"):
            store.restore(record.hold_id)

    def test_restore_refuses_when_the_origin_directory_is_gone(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        scratch.rmdir()
        with pytest.raises(HoldRefused, match="origin"):
            store.restore(record.hold_id)

    def test_restore_to_another_directory_works(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        scratch.rmdir()
        target = tmp_path / "main" / "untracked" / "elsewhere"
        target.mkdir()
        restored = store.restore(record.hold_id, to=target)
        assert restored.path == target / "note"
        assert (target / "note" / "a.txt").read_text() == "hello"

    def test_an_unknown_id_is_refused(self, tmp_path: Path, events: Path) -> None:
        with pytest.raises(HoldRefused, match="unknown"):
            _store(tmp_path, events).restore("h-nope")

    def test_an_id_that_is_a_path_is_refused(self, tmp_path: Path, events: Path) -> None:
        with pytest.raises(HoldRefused, match="id"):
            _store(tmp_path, events).restore("../x")

    def test_a_torn_record_is_refused(self, tmp_path: Path, scratch: Path, events: Path) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        record = store.hold(scratch, "note", now=NOW)
        (store.path / record.hold_id / "record.json").write_text("{not json")
        with pytest.raises(HoldRefused, match="record"):
            store.restore(record.hold_id)


def vanish_on_scan(
    monkeypatch: pytest.MonkeyPatch, dirname: str, victim: str, nth: int
) -> dict[str, int]:
    """On the ``nth`` listing of a directory named ``dirname``, remove ``victim`` right after.

    The entry then names a node that is gone by the time it is read: a node that vanished
    between ``scandir`` and ``lstat``.
    """
    real = os.scandir
    calls = {"n": 0}

    @contextlib.contextmanager
    def fake(path: str | os.PathLike[str]) -> Iterator[Iterator[os.DirEntry[str]]]:
        with real(path) as listing:
            entries = list(listing)
        if Path(path).name == dirname:
            calls["n"] += 1
            if calls["n"] == nth:
                (Path(path) / victim).unlink()
        yield iter(entries)

    monkeypatch.setattr(os, "scandir", fake)
    return calls


class TestANodeVanishesMidWalk:
    def test_before_the_lock_it_is_a_refusal_and_nothing_moves(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        vanish_on_scan(monkeypatch, "sub", "b.txt", nth=1)
        with pytest.raises(HoldRefused, match="changed|vanished|gone"):
            store.hold(scratch, "note", now=NOW)
        monkeypatch.undo()
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert [p for p in store.path.iterdir() if p.name.startswith("h-")] == []

    def test_in_before_move_it_is_a_refusal_and_nothing_moves(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)

        def before_move() -> str:
            vanished = scratch / "note" / "sub" / "b.txt"
            vanished.unlink()
            os.lstat(vanished)  # the walk read the name, then the node was gone
            return ""

        with pytest.raises(HoldRefused, match="changed|vanished|gone"):
            store.hold(scratch, "note", now=NOW, before_move=before_move)
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert [p for p in store.path.iterdir() if p.name.startswith("h-")] == []

    def test_after_the_rename_it_is_put_back_and_never_left_moving(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        vanish_on_scan(monkeypatch, "sub", "b.txt", nth=2)
        with pytest.raises(HoldRefused, match="changed|vanished|gone"):
            store.hold(scratch, "note", now=NOW)
        monkeypatch.undo()
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert store.list().count == 0
        states = [
            json.loads((p / "record.json").read_text())["state"]
            for p in store.path.iterdir()
            if p.name.startswith("h-")
        ]
        assert "moving" not in states

    def test_after_the_rename_with_the_origin_name_taken_it_stays_held_as_contested(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        vanish_on_scan(monkeypatch, "sub", "b.txt", nth=2)
        real_rename = os.rename

        def taking(src: str, dst: str, **kw: int) -> None:
            real_rename(src, dst, **kw)
            if str(dst).endswith("content"):
                Path(src).mkdir()  # someone re-creates the name before the put-back

        monkeypatch.setattr(scratch_hold_store.os, "rename", taking)
        with pytest.raises(HoldRefused, match="contested"):
            store.hold(scratch, "note", now=NOW)
        monkeypatch.undo()
        records = [
            json.loads((p / "record.json").read_text())["state"]
            for p in store.path.iterdir()
            if p.name.startswith("h-")
        ]
        assert records == ["contested"]
        assert not [each for each in store.list().records if each.state == "moving"]


class TestNoDeletePath:
    def test_the_store_offers_only_hold_restore_and_list(self) -> None:
        public = {name for name in dir(HoldStore) if not name.startswith("_")}
        assert public == {"hold", "restore", "list", "path", "limits"}

    def test_the_module_offers_no_removal_function(self) -> None:
        names = {name for name in dir(scratch_hold_store) if not name.startswith("_")}
        assert not {
            name
            for name in names
            if any(w in name for w in ("delete", "remove", "purge", "expire"))
        }


class TestRefusalsLeaveTheEntryIntact:
    def test_another_filesystem_is_refused(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        real = scratch_hold_store._device_of

        def fake(path: Path) -> int:
            return real(path) + (1 if path == store.path else 0)

        monkeypatch.setattr(scratch_hold_store, "_device_of", fake)
        with pytest.raises(HoldRefused, match="filesystem"):
            store.hold(scratch, "note", now=NOW)
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert store.list().count == 0

    def test_a_spent_pass_budget_defers_the_entry_and_records_no_refusal(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        """HoldBudgetSpent is a deferral: nothing moves, no id is made, no refusal is logged."""
        _entry(scratch)
        store = _store(tmp_path, events)
        with pytest.raises(HoldBudgetSpent, match="per-pass byte budget"):
            store.hold(scratch, "note", now=NOW, budget_bytes=3)
        assert (scratch / "note" / "sub" / "b.txt").read_text() == "hellohello"
        assert store.list().count == 0
        assert [p for p in store.path.iterdir() if p.name.startswith("h-")] == []
        assert [e for e in _events(events) if e["event"] == "scratch-hold-refused"] == []
        record = store.hold(scratch, "note", now=NOW, budget_bytes=100)
        assert record.bytes == len("hello") * 3

    def test_a_node_on_another_device_inside_the_entry_refuses_the_whole_entry(
        self, tmp_path: Path, scratch: Path, events: Path
    ) -> None:
        """A real tmpfs mounted inside the entry, in a user and mount namespace of its own."""
        _entry(scratch)
        store = _store(tmp_path, events)
        probe = subprocess.run(["unshare", "-rm", "true"], capture_output=True, check=False)
        if probe.returncode != 0:
            pytest.skip("unshare -rm is not permitted here: no mount namespace to mount a tmpfs in")
        script = (
            "import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from pathlib import Path\n"
            "from claude_code_hooks_daemon.core.scratch_hold_store import "
            "HoldLimits, HoldRefused, HoldStore\n"
            "try:\n"
            "    HoldStore(Path(sys.argv[2]), HoldLimits(10, 10**6)).hold("
            "Path(sys.argv[3]), 'note', now=1.8e9)\n"
            "except HoldRefused as exc:\n"
            "    print('REFUSED', exc)\n"
            "    sys.exit(0)\n"
            "sys.exit(3)\n"
        )
        source_root = Path(scratch_hold_store.__file__).resolve().parents[2]
        done = subprocess.run(
            [
                "unshare",
                "-rm",
                "sh",
                "-c",
                'mount -t tmpfs tmpfs "$1/note/sub" || exit 77; exec "$2" -c "$3" "$4" "$5" "$1"',
                "sh",
                str(scratch),
                sys.executable,
                script,
                str(source_root),
                str(store.path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode == 77:
            pytest.skip("mounting a tmpfs is not permitted in this user namespace")
        assert done.returncode == 0, done.stdout + done.stderr
        assert "another filesystem" in done.stdout
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert store.list().count == 0

    def test_a_cross_device_rename_moves_nothing_and_frees_nothing(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)

        def exdev(src: object, dst: object, **_kw: object) -> None:
            raise OSError(errno.EXDEV, "cross-device")

        monkeypatch.setattr(scratch_hold_store.os, "rename", exdev)
        with pytest.raises(HoldRefused, match="cross-device|filesystem"):
            store.hold(scratch, "note", now=NOW)
        assert (scratch / "note" / "sub" / "b.txt").read_text() == "hellohello"
        assert store.list().count == 0
        assert [p for p in store.path.iterdir() if p.name.startswith("h-")] == []

    def test_a_tree_that_changed_in_the_move_is_put_back_and_refused(
        self, tmp_path: Path, scratch: Path, events: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        store = _store(tmp_path, events)
        real_rename = os.rename

        def racing(src: str, dst: str, **kw: int) -> None:
            real_rename(src, dst, **kw)
            if str(dst).endswith("content"):
                Path(dst, "late.txt").write_text("written during the move")

        monkeypatch.setattr(scratch_hold_store.os, "rename", racing)
        with pytest.raises(HoldRefused, match="changed"):
            store.hold(scratch, "note", now=NOW)
        monkeypatch.undo()
        assert (scratch / "note" / "late.txt").read_text() == "written during the move"
        assert store.list().count == 0
