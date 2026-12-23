"""Retire's cost does not grow with the entries it was not asked about (Plan 00671 Task 2.6, #1051).

A scoped retire still walks every other entry of the scratch root for the git pointers that
could lead into a named entry. A per-entry record of that walk spares the next retire the
walk, for an entry the retire KEEPS only. An entry about to be removed is always walked live:
a directory's mtime does not change when a file in a subdirectory does, so a record can be
stale while an agent writes inside the entry. That is the data-loss invariant pinned here.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_sweep, scratch_walk
from claude_code_hooks_daemon.core.scratch_apply import ScratchSources, project_config
from claude_code_hooks_daemon.core.scratch_pointer_records import PointerRecords
from claude_code_hooks_daemon.core.scratch_retire import (
    RetireResult,
    judge_scratch_root,
    retire_entries,
)
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, pending_verdict
from claude_code_hooks_daemon.core.scratch_verdict import Verdict
from tests.support.scratch_tree import GitProject, build_git_project, commit_file
from tests.unit.core.test_scratch_retire_scoped_1051 import _SHAPES, _noise_elsewhere

_SESSION = "s-20200101T000000Z-aaaaaaaa"
_SIBLING = "s-20190101T000000Z-cccccccc"
_OTHER = "s-20180101T000000Z-dddddddd"
_CWD = Path("/elsewhere")
_DAY = 86400.0
#: A walk clock far enough ahead that files made by the test are outside the racy window.
_SETTLED = 100.0


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _retire(
    gp: GitProject,
    *entries: str,
    cwds: dict[int, Path] | None = None,
    dry_run: bool = True,
    scandir: Any = os.scandir,
    offset: float = 0.0,
) -> RetireResult:
    """Retire ``entries``; ``offset`` shifts the walk clock past the racy-timestamp window."""
    return retire_entries(
        gp.project,
        gp.tree.root / _SESSION,
        list(entries),
        dry_run=dry_run,
        process_cwds=lambda: cwds or {1: _CWD},
        scandir=scandir,
        wall_clock=lambda: time.time() + offset,
    )


def _text(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


def _unrelated(gp: GitProject, count: int) -> None:
    for index in range(count):
        for leaf in ("a.log", "sub/b.log", "sub/deep/c.log"):
            gp.tree.file(f"{_SIBLING}/e{index:03d}/{leaf}", b"noise\n", mtime=time.time() - _DAY)
        gp.tree.file(f"{_OTHER}/n{index:03d}/x.log", b"noise\n", mtime=time.time() - _DAY)


class TestWarmRecordsSpareTheWalkOfKeptEntries:
    def test_a_second_retire_walks_only_the_named_entry_and_the_session(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _unrelated(gp, 6)
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "done.log", offset=_SETTLED)
        walked: list[tuple[str, str]] = []
        original = scratch_walk.walk_entry

        def counting(root: Path, name: str, **kwargs: Any) -> Any:
            walked.append((root.name, name))
            return original(root, name, **kwargs)

        monkeypatch.setattr(scratch_sweep, "walk_entry", counting, raising=True)

        result = _retire(gp, "done.log", offset=_SETTLED)

        assert "would retire" in _text(result, "done.log")
        assert set(walked) <= {("scratch", _SESSION), (_SESSION, "done.log")}, walked

    def test_the_cost_of_a_warm_retire_does_not_grow_with_unrelated_entries(
        self, tmp_path: Path
    ) -> None:
        listings: dict[int, int] = {}
        for count in (3, 30):
            gp = build_git_project(tmp_path / f"n{count}")
            (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
            _unrelated(gp, count)
            gp.tree.file(f"{_SESSION}/done.log", b"noise\n", mtime=time.time() - _DAY)
            _retire(gp, "done.log", offset=_SETTLED)
            calls: list[str] = []

            def counting(path: str, calls: list[str] = calls) -> Any:
                calls.append(path)
                return os.scandir(path)

            result = _retire(gp, "done.log", scandir=counting, offset=_SETTLED)
            assert "would retire" in _text(result, "done.log")
            listings[count] = len(calls)

        assert listings[30] == listings[3], listings


class TestARecordNeverSparesTheWalkOfAnEntryAboutToGo:
    def test_a_fresh_file_deep_in_a_recorded_entry_stops_its_removal(self, gp: GitProject) -> None:
        """Data-loss invariant: a record says "safe", a file then lands deep inside the entry."""
        old = time.time() - _DAY
        gp.tree.file(f"{_SESSION}/subject/a/b/old.log", b"noise\n", mtime=old)
        gp.tree.file(f"{_SESSION}/other.log", b"noise\n", mtime=old)
        gp.tree.set_tree_mtime(f"{_SESSION}/subject", old)
        # The first retire keeps ``subject`` (it names ``other.log``) and so may record it.
        assert "would retire" in _text(_retire(gp, "other.log"), "other.log")
        top = (gp.tree.root / _SESSION / "subject").stat().st_mtime_ns
        # A repository made deep inside moves its own parents' mtimes, never the entry's.
        nested = gp.clone(f"{_SESSION}/subject/a/b/repo")
        commit_file(nested, "new.txt", "unpushed work\n")
        assert (gp.tree.root / _SESSION / "subject").stat().st_mtime_ns == top

        result = _retire(gp, "subject", dry_run=False)

        assert result.refused
        assert (nested / "new.txt").exists()
        assert (gp.tree.root / _SESSION / "subject" / "a" / "b" / "old.log").exists()


def _whole_root_row(gp: GitProject, cwds: dict[int, Path]) -> EntryRow:
    sources = ScratchSources(
        repo=gp.project,
        config=project_config(gp.project),
        budget_seconds=60.0,
        max_inodes=100000,
        scandir=os.scandir,
        wall_clock=time.time,
        budget_clock=time.monotonic,
        process_cwds=lambda: cwds,
        git_runner=None,
        classify_young_repos=True,
        retiring=True,
        priority_session=_SESSION,
    )
    report, why = judge_scratch_root(sources)
    assert report is not None, why
    sub = next(sub for sub in report.sessions if Path(sub.root).name == _SESSION)
    return next(row for row in sub.rows if row.name == "subject")


def _in_ttl(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/a.log", b"noise\n")


def _expired(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/a.log", b"noise\n", mtime=time.time() - 30 * _DAY)
    gp.tree.set_tree_mtime(f"{_SESSION}/subject", time.time() - 30 * _DAY)


_DIFFERENTIAL_SHAPES = {**_SHAPES, "in-ttl": _in_ttl, "expired": _expired}


class TestTheWarmVerdictEqualsTheWholeRootOne:
    @pytest.mark.parametrize("shape", sorted(_DIFFERENTIAL_SHAPES))
    @pytest.mark.parametrize("noisy", [False, True])
    def test_the_named_entrys_verdict_is_the_same_with_records(
        self, gp: GitProject, shape: str, noisy: bool
    ) -> None:
        _DIFFERENTIAL_SHAPES[shape](gp)
        if noisy:
            _noise_elsewhere(gp)
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        cwds = {1: gp.tree.root / _SESSION / "subject"} if shape == "in-use" else {1: _CWD}
        _retire(gp, "warmer.log", cwds=cwds)
        row = _whole_root_row(gp, cwds)

        text = _text(_retire(gp, "subject", cwds=cwds), "subject")

        verdict = pending_verdict(row)
        if verdict is Verdict.DISPOSABLE:
            assert text == "would retire subject"
        elif verdict is Verdict.UNCERTAIN and row.plain_nodes:
            assert text.startswith("would retire subject (own plain") or "changed" in text
        else:
            from claude_code_hooks_daemon.core.scratch_retire import held_description

            assert held_description(row) in text

    def test_another_sessions_entry_is_still_refused_with_records_present(
        self, gp: GitProject
    ) -> None:
        gp.tree.file(f"{_SIBLING}/other.log", b"noise\n", mtime=time.time() - _DAY)
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log")

        result = _retire(gp, str(gp.tree.root / _SIBLING / "other.log"))

        assert result.refused
        assert (gp.tree.root / _SIBLING / "other.log").exists()

    def test_a_pointer_into_the_named_entry_from_a_recorded_sibling_still_holds(
        self, gp: GitProject
    ) -> None:
        gp.tree.file(f"{_SESSION}/store/HEAD", b"ref: refs/heads/main\n")
        gp.tree.git_marker(f"{_SIBLING}/wt", gitdir=str(gp.tree.root / _SESSION / "store"))
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log")

        result = _retire(gp, "store")

        assert result.refused
        assert "depends on" in _text(result, "store")


def _root_identity(path: Path) -> tuple[int, int, int]:
    info = os.lstat(path)
    return info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _old_store(gp: GitProject) -> Path:
    """An entry far older than any age hold, with an object store to be pointed at."""
    old = time.time() - 30 * _DAY
    gp.tree.file(f"{_SESSION}/store/a.log", b"noise\n", mtime=old)
    gp.tree.file(f"{_SESSION}/store/objects/pack/p.log", b"noise\n", mtime=old)
    gp.tree.set_tree_mtime(f"{_SESSION}/store", old)
    return gp.tree.root / _SESSION / "store"


def _spy_lookups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []
    original = PointerRecords.lookup

    def spying(self: PointerRecords, root: str, name: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(name)
        return original(self, root, name, *args, **kwargs)

    monkeypatch.setattr(PointerRecords, "lookup", spying)
    return asked


def _assert_refused_for_the_pointer(
    gp: GitProject, asked: list[str], sibling_root: Path, before: tuple[int, int, int]
) -> None:
    assert _root_identity(sibling_root) == before, "the sibling's root must look untouched"
    asked.clear()
    result = _retire(gp, "store", dry_run=False)
    assert _SIBLING in asked, "the second retire must consult the sibling's record"
    assert result.refused
    assert "depends on" in _text(result, "store")
    assert (gp.tree.root / _SESSION / "store" / "a.log").exists()


class TestARecordProvesTheWholeSiblingTreeUnchanged:
    """A pointer made deep inside a recorded sibling moves no ancestor-of-root time."""

    def test_a_marker_written_in_an_existing_deep_directory_is_seen(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _old_store(gp)
        gp.tree.file(f"{_SIBLING}/wt/a.log", b"noise\n", mtime=time.time() - _DAY)
        gp.tree.directory(f"{_SIBLING}/wt/deep/inner", mtime=time.time() - _DAY)
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log")
        sibling = gp.tree.root / _SIBLING
        before = _root_identity(sibling)
        (sibling / "wt" / "deep" / "inner" / ".git").write_text(f"gitdir: {store}\n")

        _assert_refused_for_the_pointer(gp, _spy_lookups(monkeypatch), sibling, before)

    def test_an_alternates_file_written_in_a_recorded_clone_is_seen(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _old_store(gp)
        gp.tree.file(f"{_SIBLING}/wt/a.log", b"noise\n", mtime=time.time() - _DAY)
        clone = gp.clone(f"{_SIBLING}/wt/clone")
        assert (clone / ".git" / "objects" / "info").is_dir()
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log")
        sibling = gp.tree.root / _SIBLING
        before = _root_identity(sibling)
        (clone / ".git" / "objects" / "info" / "alternates").write_text(f"{store}/objects\n")

        _assert_refused_for_the_pointer(gp, _spy_lookups(monkeypatch), sibling, before)

    def test_an_existing_marker_rewritten_to_point_into_the_entry_is_seen(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _old_store(gp)
        gp.tree.file(f"{_SIBLING}/wt/a.log", b"noise\n", mtime=time.time() - _DAY)
        marker = gp.tree.git_marker(
            f"{_SIBLING}/wt/sub", gitdir=str(gp.tree.root / _OTHER / "elsewhere")
        )
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log")
        sibling = gp.tree.root / _SIBLING
        before = _root_identity(sibling)
        marker.write_text(f"gitdir: {store}\n")

        _assert_refused_for_the_pointer(gp, _spy_lookups(monkeypatch), sibling, before)


def _count_walks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    walked: list[str] = []
    original = scratch_walk.walk_entry

    def counting(root: Path, name: str, **kwargs: Any) -> Any:
        walked.append(name)
        return original(root, name, **kwargs)

    monkeypatch.setattr(scratch_sweep, "walk_entry", counting, raising=True)
    return walked


class TestARacyTimestampIsNeverRecorded:
    """A file changed within the timestamp resolution of the walk could change again unseen."""

    def test_a_sibling_changed_just_before_the_walk_gets_no_record(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _old_store(gp)
        gp.tree.file(f"{_SIBLING}/wt/a.log", b"noise\n", mtime=time.time())
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        stored: list[str] = []
        original = PointerRecords.store

        def spying(self: PointerRecords, root: str, name: str, record: Any) -> None:
            stored.append(name)
            original(self, root, name, record)

        monkeypatch.setattr(PointerRecords, "store", spying)
        _retire(gp, "warmer.log")
        assert _SIBLING not in stored, "a racy-timestamp entry must not be recorded"
        walked = _count_walks(monkeypatch)
        (gp.tree.root / _SIBLING / "wt" / ".git").write_text(f"gitdir: {store}\n")

        result = _retire(gp, "store", dry_run=False)

        assert _SIBLING in walked, walked
        assert result.refused
        assert (gp.tree.root / _SESSION / "store" / "a.log").exists()

    def test_a_sibling_older_than_the_window_is_recorded_and_skipped(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gp.tree.file(f"{_SIBLING}/wt/a.log", b"noise\n", mtime=time.time() - _DAY)
        gp.tree.file(f"{_SESSION}/warmer.log", b"noise\n", mtime=time.time() - _DAY)
        _retire(gp, "warmer.log", offset=_SETTLED)
        walked = _count_walks(monkeypatch)

        _retire(gp, "warmer.log", offset=_SETTLED)

        assert _SIBLING not in walked, walked
