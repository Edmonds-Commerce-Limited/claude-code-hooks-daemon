"""The expired-scratch apply core returns a typed result and prints nothing (Plan 00656 Task 2.8).

A real git project and the real sweep, as ``housekeeping --run scratch-sweep-apply`` runs
them; the only difference is that the core hands back what it did instead of printing it.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_archive_facts
from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult, apply_expired_scratch
from claude_code_hooks_daemon.core.scratch_archive_remove import RemoveRefused
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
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
    tree.file(f"{rel}/sub/a.txt", b"alpha")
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
