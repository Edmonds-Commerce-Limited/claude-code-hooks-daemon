"""The expired-scratch apply core returns a typed result and prints nothing (Plan 00656 Task 2.8).

A real git project and the real sweep, as ``housekeeping --run scratch-sweep-apply`` runs
them; the only difference is that the core hands back what it did instead of printing it.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_archive_facts, scratch_sweep
from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_AUTO_APPLY_MAX_INODES,
    SCRATCH_AUTO_APPLY_SECONDS,
    SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    SCRATCH_SWEEP_DEFAULT_SECONDS,
    ScratchApplyResult,
    ScratchSources,
    apply_expired_scratch,
    project_config,
)
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.birth_time import BirthStamp
from tests.support.scratch_tree import ScratchTree, build_git_project

_DAY = 86400.0


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _due(tree: ScratchTree, rel: str, now: float) -> None:
    # A log file: proven to hold no value (P1), so a due entry is DISPOSABLE (#857).
    tree.file(f"{rel}/sub/a.log", b"alpha")
    tree.set_tree_mtime(rel, now - 5 * _DAY)


def _apply(
    tree: ScratchTree, now: float, cwds: dict[int, Path] | None = None
) -> ScratchApplyResult:
    return apply_expired_scratch(
        _project(tree),
        wall_clock=lambda: now,
        process_cwds=lambda: cwds or {1: Path("/elsewhere")},
    )


def test_the_result_names_what_was_removed_and_nothing_is_printed(
    tree: ScratchTree, capsys: pytest.CaptureFixture[str]
) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "old", now)
    result = _apply(tree, now)
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert result.refusal == ""
    assert result.removed == ("old",)
    assert result.deleted == 1
    assert result.freed_bytes > 0
    assert result.skipped == ()
    assert result.errors == ()
    assert not (tree.root / "old").exists()


def test_an_entry_inside_its_ttl_is_left_and_the_result_is_empty(tree: ScratchTree) -> None:
    tree.file("fresh/a.txt", b"x")
    result = _apply(tree, time.time())
    assert result.removed == ()
    assert result.deleted == 0
    assert (tree.root / "fresh").exists()


def test_a_keep_marker_and_a_live_entry_are_left(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "kept", now)
    tree.file("kept/.scratch-keep", b"keep")
    tree.set_tree_mtime("kept", now - 5 * _DAY)
    _due(tree, "busy", now)
    result = _apply(tree, now, cwds={1: tree.root / "busy"})
    assert result.removed == ()
    assert (tree.root / "kept").exists()
    assert (tree.root / "busy").exists()


def test_an_entry_that_turns_live_just_before_its_deletion_is_skipped_with_the_reason(
    tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "old", now)
    monkeypatch.setattr(scratch_archive_facts, "entry_in_use", lambda *a, **k: True)
    result = _apply(tree, now)
    assert result.removed == ()
    assert result.skipped == (("old", "in use"),)
    assert (tree.root / "old").exists()


class TestALifetimeOnlyEntryWithAnUnreadableOwnProcess:
    """An entry due only by its maximum lifetime is never deleted while one of our own
    processes cannot be read: the unreadable agent may be writing in it."""

    def _lifetime_only(self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch) -> float:
        tree.file("busy/a.log", b"alpha")
        now = time.time() + 3600
        tree.set_tree_mtime("busy", now - 60)
        tree.set_tree_mtime("busy/a.log", now - 60)

        def stamp(_fd: int, _name: str) -> BirthStamp:
            return BirthStamp(birth_ns=int((now - 200 * 3600) * 1_000_000_000), ino=1, dev=1)

        monkeypatch.setattr(scratch_sweep, "birth_stamp", stamp)
        return now

    def _readings(self, monkeypatch: pytest.MonkeyPatch, *, unreadable_from_call: int) -> list[int]:
        calls: list[int] = []

        def cwds(_self: ScratchSources) -> ProcessCwdReading:
            calls.append(1)
            own = (41,) if len(calls) >= unreadable_from_call else ()
            return ProcessCwdReading({1: Path("/elsewhere")}, (), unreadable_own=own)

        monkeypatch.setattr(ScratchSources, "cwds", cwds)
        return calls

    def test_it_is_deleted_when_every_own_process_is_readable(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = self._lifetime_only(tree, monkeypatch)
        self._readings(monkeypatch, unreadable_from_call=10_000)
        assert _apply(tree, now).removed == ("busy",)

    def test_it_is_left_when_an_unreadable_own_process_is_there_from_the_start(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = self._lifetime_only(tree, monkeypatch)
        self._readings(monkeypatch, unreadable_from_call=1)
        result = _apply(tree, now)
        assert result.removed == ()
        assert (tree.root / "busy").exists()

    def test_it_is_skipped_when_one_appears_after_the_classification(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = self._lifetime_only(tree, monkeypatch)
        self._readings(monkeypatch, unreadable_from_call=2)
        result = _apply(tree, now)
        assert result.removed == ()
        assert result.skipped == (("busy", "in use"),)
        assert (tree.root / "busy").exists()


def test_a_removal_that_fails_is_an_error_in_the_result_not_output(
    tree: ScratchTree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from claude_code_hooks_daemon.core import scratch_deletion

    def refuse(fd: int, name: str) -> None:
        raise RemoveRefused("test refusal")

    monkeypatch.setattr(scratch_deletion, "delete_unarchived", refuse)
    now = time.time() + 3 * _DAY
    _due(tree, "old", now)
    result = _apply(tree, now)
    assert result.removed == ()
    assert len(result.errors) == 1
    assert "old" in result.errors[0]
    assert "test refusal" in result.errors[0]
    assert capsys.readouterr().out == ""


def test_an_unreadable_config_refuses_and_removes_nothing(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "old", now)
    (_project(tree) / ".claude" / "hooks-daemon.yaml").write_text("scratch: [not, a, mapping]\n")
    result = _apply(tree, now)
    assert "config could not be read" in result.refusal
    assert result.removed == ()
    assert (tree.root / "old").exists()


_SESSION_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_SESSION_DIR = "s-20200101T000000Z-aaaaaaaa"
_OTHER_SESSION = "bbbbbbbb-bbbb"


def _apply_as(tree: ScratchTree, now: float, own_session: str | None) -> ScratchApplyResult:
    return apply_expired_scratch(
        _project(tree),
        own_session=own_session,
        wall_clock=lambda: now,
        process_cwds=lambda: {1: Path("/elsewhere")},
    )


class TestTheOwningSessionIsAParameter:
    """Review r1 finding 1: core never reads the environment; the caller names the session."""

    def _session_entry(self, tree: ScratchTree, now: float) -> str:
        rel = f"{_SESSION_DIR}/due"
        _due(tree, rel, now)
        tree.set_tree_mtime(_SESSION_DIR, now - 5 * _DAY)
        return rel

    def test_the_named_session_keeps_its_own_due_entry_by_its_full_id(
        self, tree: ScratchTree
    ) -> None:
        now = time.time() + 3 * _DAY
        rel = self._session_entry(tree, now)
        result = _apply_as(tree, now, _SESSION_ID)
        assert result.removed == ()
        assert (tree.root / rel).exists()

    def test_an_unknown_session_skips_every_session_directory(self, tree: ScratchTree) -> None:
        now = time.time() + 3 * _DAY
        rel = self._session_entry(tree, now)
        _due(tree, "old", now)
        result = _apply_as(tree, now, None)
        assert result.removed == ("old",)
        assert (tree.root / rel).exists()

    def test_another_session_s_due_entry_is_removed(self, tree: ScratchTree) -> None:
        now = time.time() + 3 * _DAY
        rel = self._session_entry(tree, now)
        result = _apply_as(tree, now, _OTHER_SESSION)
        assert result.removed == (rel,)

    def test_the_environment_is_never_read(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = time.time() + 3 * _DAY
        rel = self._session_entry(tree, now)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", _SESSION_ID)
        result = _apply_as(tree, now, _OTHER_SESSION)
        assert result.removed == (rel,)


class TestTheAutomaticBudget:
    """Review r1 finding 2: a caller sets the walk budget, and one run classifies once."""

    def test_the_budget_reaches_the_classification_and_it_runs_once(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[tuple[float, int]] = []
        real = ScratchSources.classify

        def spy(self: ScratchSources, sweep_root: object) -> object:
            seen.append((self.budget_seconds, self.max_inodes))
            return real(self, sweep_root)

        monkeypatch.setattr(ScratchSources, "classify", spy)
        now = time.time() + 3 * _DAY
        _due(tree, "old", now)
        apply_expired_scratch(
            _project(tree),
            own_session="",
            budget_seconds=7.0,
            max_inodes=1234,
            wall_clock=lambda: now,
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
        assert seen == [(7.0, 1234)]

    def test_the_defaults_are_the_cli_budget(self) -> None:
        assert SCRATCH_SWEEP_DEFAULT_SECONDS == 300.0
        assert SCRATCH_SWEEP_DEFAULT_MAX_INODES == 5_000_000

    def test_the_automatic_budget_is_small(self) -> None:
        assert 0 < SCRATCH_AUTO_APPLY_SECONDS <= 10.0
        assert 0 < SCRATCH_AUTO_APPLY_MAX_INODES <= 200_000


def test_a_root_that_is_never_cleared_skips_the_empty_session_pass(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    (_project(tree) / ".claude" / "hooks-daemon.yaml").write_text(
        'version: "2.0"\nscratch:\n  untracked_ttl:\n    scratch: "*"\n'
    )
    tree.directory(_SESSION_DIR)
    tree.set_tree_mtime(_SESSION_DIR, now - 5 * _DAY)
    result = _apply_as(tree, now, "")
    assert result.empty_sessions == ()
    assert (tree.root / _SESSION_DIR).exists()


class TestTheEmptySessionPassHonoursTheOwner:
    """An idle session past its TTL keeps its own empty directory; another session's goes."""

    def _empty_old_session(self, tree: ScratchTree, session_id: str) -> Path:
        born = datetime(2026, 11, 1, tzinfo=UTC)
        made = ensure_session_dir(tree.root, session_id, now=born, checkout="c", branch=None)
        return made.path

    def test_the_owner_s_own_empty_directory_is_kept(self, tree: ScratchTree) -> None:
        own = self._empty_old_session(tree, _SESSION_ID)
        result = _apply_as(tree, time.time(), _SESSION_ID)
        assert result.empty_sessions == ()
        assert own.exists()

    def test_another_session_s_empty_directory_is_removed(self, tree: ScratchTree) -> None:
        other = self._empty_old_session(tree, _OTHER_SESSION)
        result = _apply_as(tree, time.time(), _SESSION_ID)
        assert result.empty_sessions == (other.name,)
        assert not other.exists()

    def test_an_unnamed_owner_removes_any_empty_directory(self, tree: ScratchTree) -> None:
        other = self._empty_old_session(tree, _OTHER_SESSION)
        result = _apply_as(tree, time.time(), "")
        assert result.empty_sessions == (other.name,)


class TestFinishedQuietSecondsReachesTheClassification:
    """Task 2.9: ``scratch.finished_quiet_seconds`` decides when a finished command lets go."""

    def _record_finished_command(self, tree: ScratchTree, now: float) -> None:
        tracker = get_untracked_dir(_project(tree)) / "background-processes.jsonl"
        tracker.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "command": f"nohup make > {tree.root}/old/eh.txt &",
            "run_in_background": False,
            "recorded_at": now - 60,
        }
        tracker.write_text(json.dumps(record) + "\n")

    def _config(self, tree: ScratchTree, body: str) -> None:
        (_project(tree) / ".claude" / "hooks-daemon.yaml").write_text(
            f'version: "2.0"\nscratch:\n{body}'
        )

    def test_unset_a_finished_command_holds_its_entry_as_before(self, tree: ScratchTree) -> None:
        now = time.time() + 3 * _DAY
        _due(tree, "old", now)
        self._record_finished_command(tree, now)
        assert _apply(tree, now).removed == ()
        assert (tree.root / "old").exists()

    def test_set_an_entry_quiet_past_the_window_is_released_and_removed(
        self, tree: ScratchTree
    ) -> None:
        now = time.time() + 3 * _DAY
        _due(tree, "old", now)
        self._record_finished_command(tree, now)
        self._config(tree, "  finished_quiet_seconds: 3600\n")
        assert _apply(tree, now).removed == ("old",)

    def test_set_an_entry_changed_inside_the_window_is_still_held(self, tree: ScratchTree) -> None:
        now = time.time() + 3 * _DAY
        _due(tree, "old", now)
        self._record_finished_command(tree, now)
        self._config(tree, f"  finished_quiet_seconds: {int(10 * _DAY)}\n")
        assert _apply(tree, now).removed == ()
        assert (tree.root / "old").exists()


def test_emit_receives_the_per_entry_lines(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "old", now)
    lines: list[str] = []
    apply_expired_scratch(
        _project(tree),
        wall_clock=lambda: now,
        process_cwds=lambda: {1: Path("/elsewhere")},
        emit=lines.append,
    )
    assert any("deleted old" in line for line in lines)


class TestTheScanCacheIsPerClassification:
    """The shared scan cache belongs to one dry report; it is never a field of the sources."""

    def test_the_sources_hold_no_scan_cache_field(self) -> None:
        import dataclasses

        assert "scan_cache" not in {f.name for f in dataclasses.fields(ScratchSources)}

    def test_each_classification_builds_a_fresh_cache(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import scratch_repos
        from claude_code_hooks_daemon.core.scratch_repos import ScanCache

        seen: list[object] = []
        real = scratch_repos.build_project_git

        def spy(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("scan_cache"))
            return real(*args, **kwargs)

        monkeypatch.setattr(scratch_repos, "build_project_git", spy)
        now = time.time()
        _apply(tree, now)
        _apply(tree, now)
        assert seen
        assert all(isinstance(cache, ScanCache) for cache in seen)
        assert len({id(cache) for cache in seen}) == len(seen)

    def test_a_cache_passed_to_classify_is_the_one_used(self, tree: ScratchTree) -> None:
        from claude_code_hooks_daemon.core.scratch_repos import ScanCache

        sources = ScratchSources(
            repo=_project(tree),
            config=project_config(_project(tree)),
            budget_seconds=SCRATCH_SWEEP_DEFAULT_SECONDS,
            max_inodes=SCRATCH_SWEEP_DEFAULT_MAX_INODES,
            scandir=os.scandir,
            wall_clock=time.time,
            budget_clock=time.monotonic,
            process_cwds=None,
            git_runner=None,
        )
        cache = ScanCache()
        assert sources.project_git(cache).scan_cache is cache
        assert sources.project_git().scan_cache is not cache


class TestEveryDeletionCallerPassesTheSweptRoot:
    """Fail safe: the marker check on the way to a deletion always knows the swept root."""

    def test_the_apply_core_and_the_sweep_verdict_pass_the_root(
        self, tree: ScratchTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import scratch_sweep, scratch_verdict

        real = scratch_verdict.keep_marker_present
        roots: list[Path | None] = []

        def spy(*args: Any, **kwargs: Any) -> bool:
            roots.append(args[1] if len(args) > 1 else kwargs.get("root"))
            return real(*args, **kwargs)

        monkeypatch.setattr(scratch_verdict, "keep_marker_present", spy)
        monkeypatch.setattr(scratch_sweep, "keep_marker_present", spy)
        now = time.time() + 3 * _DAY
        _due(tree, f"{_SESSION_DIR}/due", now)
        tree.set_tree_mtime(_SESSION_DIR, now - 5 * _DAY)
        _apply_as(tree, now, _OTHER_SESSION)
        assert roots
        assert None not in roots
