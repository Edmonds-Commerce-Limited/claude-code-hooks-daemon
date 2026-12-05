"""Tests for the pure parsers in ``scripts/measure_daemon_memory.py`` (Plan 00648 Task 1.1)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "measure_daemon_memory.py"

_STATUS = """Name:\tpython
VmPeak:\t  400000 kB
VmHWM:\t  349960 kB
VmRSS:\t  211724 kB
RssAnon:\t  199816 kB
RssFile:\t   11908 kB
Threads:\t3
"""

_ROLLUP = """00400000-ffffffff ---p 00000000 00:00 0   [rollup]
Rss:                 211724 kB
Pss:                 205000 kB
Shared_Clean:          9000 kB
Shared_Dirty:             0 kB
Private_Clean:         3000 kB
Private_Dirty:       199000 kB
"""

_IMPORTTIME = """import time: self [us] | cumulative | imported package
import time:       100 |        100 |   _io
import time:       200 |       5200 | json
import time:      3000 |       5000 |   json.decoder
"""


@pytest.fixture(scope="module")
def measure() -> ModuleType:
    """The script, imported from its path."""
    spec = importlib.util.spec_from_file_location("measure_daemon_memory", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestParseStatus:
    """``/proc/<pid>/status`` fields."""

    def test_reads_the_named_fields(self, measure: ModuleType) -> None:
        parsed = measure.parse_status(_STATUS)

        assert parsed == {
            "VmRSS": 211724,
            "VmHWM": 349960,
            "RssAnon": 199816,
            "Threads": 3,
        }

    def test_a_missing_field_is_absent_not_zero(self, measure: ModuleType) -> None:
        assert "VmHWM" not in measure.parse_status("VmRSS:\t 5 kB\n")


class TestParseSmapsRollup:
    """``/proc/<pid>/smaps_rollup`` Pss and Private (USS)."""

    def test_uss_is_private_clean_plus_private_dirty(self, measure: ModuleType) -> None:
        parsed = measure.parse_smaps_rollup(_ROLLUP)

        assert parsed == {"Pss": 205000, "Uss": 202000}

    def test_unreadable_rollup_gives_an_empty_mapping(self, measure: ModuleType) -> None:
        assert measure.parse_smaps_rollup("") == {}


class TestParseImporttime:
    """``python -X importtime`` stderr."""

    def test_rows_sorted_by_cumulative_descending(self, measure: ModuleType) -> None:
        rows = measure.parse_importtime(_IMPORTTIME)

        assert [row.name for row in rows] == ["json", "json.decoder", "_io"]
        assert rows[0].cumulative_us == 5200
        assert rows[0].self_us == 200

    def test_header_and_noise_lines_are_skipped(self, measure: ModuleType) -> None:
        assert measure.parse_importtime("hello\nimport time: self [us] | cumulative | x\n") == []


class TestRefuseExistingRoot:
    """The daemon mode starts and stops a daemon for --root, so it must be new."""

    def test_a_populated_directory_is_refused(self, measure: ModuleType, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        with pytest.raises(ValueError, match="new, empty directory"):
            measure.refuse_existing_root(tmp_path)

    def test_a_file_is_refused(self, measure: ModuleType, tmp_path: Path) -> None:
        target = tmp_path / "f"
        target.write_text("x")
        with pytest.raises(ValueError, match="new, empty directory"):
            measure.refuse_existing_root(target)

    def test_an_absent_or_empty_root_is_accepted(self, measure: ModuleType, tmp_path: Path) -> None:
        measure.refuse_existing_root(tmp_path / "new")
        measure.refuse_existing_root(tmp_path)

    def test_the_message_names_the_flag(self, measure: ModuleType, tmp_path: Path) -> None:
        (tmp_path / "old.snap").write_text("x")
        with pytest.raises(ValueError, match="--snapshot-dir"):
            measure.refuse_existing_root(tmp_path, "--snapshot-dir")


class TestMeasureReplay:
    """``measure_replay`` end to end, at a size that stays fast."""

    def test_a_populated_snapshot_dir_is_refused(self, measure: ModuleType, tmp_path: Path) -> None:
        snapshots = tmp_path / "snap"
        snapshots.mkdir()
        (snapshots / "before.snap").write_text("old")
        with pytest.raises(ValueError, match="--snapshot-dir"):
            measure.measure_replay(tmp_path / "root", 10, snapshots)
        assert not (tmp_path / "root").exists()

    def test_ten_events_give_snapshots_and_checkpoints(
        self, measure: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(measure, "REPLAY_WARMUP_EVENTS", 0)
        result = measure.measure_replay(tmp_path / "root", 10, tmp_path / "snap")
        assert result["events"] == 10
        assert result["error_responses"] == 0
        checkpoints = result["checkpoints"]
        assert [c["events"] for c in checkpoints] == list(range(11))
        assert (tmp_path / "snap" / "before.snap").is_file()
        assert (tmp_path / "snap" / "after.snap").is_file()
        # The cache is process-wide, so other tests in the same worker may have filled
        # it. The replay adds its own project's entry once, then does not grow it per event.
        sizes = [c["candidates"]["config_cache._CACHE"] for c in checkpoints]
        assert sizes[-1] - sizes[0] == 1
        assert sizes[-1] == sizes[1]


class TestReplayOptions:
    """The untraced and flushed-turn variants of the replay (Plan 00648 Task 2.2)."""

    def test_an_untraced_replay_writes_no_snapshots(
        self, measure: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(measure, "REPLAY_WARMUP_EVENTS", 0)
        result = measure.measure_replay(
            tmp_path / "root", 10, tmp_path / "snap", trace=False, complete_turns=True
        )
        assert result["error_responses"] == 0
        assert not (tmp_path / "snap" / "before.snap").exists()

    def test_a_complete_turn_ends_in_a_text_block(
        self, measure: ModuleType, tmp_path: Path
    ) -> None:
        transcript = tmp_path / "s.jsonl"
        measure.append_requests(transcript, 0, 1, with_text=True)
        measure.append_requests(transcript, 1, 1)
        first, second = (json.loads(line) for line in transcript.read_text().splitlines())
        assert first["message"]["content"][0]["text"] == measure.REPLAY_TURN_TEXT
        assert "content" not in second["message"]


class TestPercentile:
    """The sample-time table's formatting helper."""

    def test_kib_to_mib_one_decimal(self, measure: ModuleType) -> None:
        assert measure.kib_to_mib(211724) == pytest.approx(206.8, abs=0.05)


class TestReplayHelpers:
    """The synthetic-session builders of the ``replay`` mode (Plan 00648 Task 1.2)."""

    def test_each_appended_request_has_a_new_id(self, measure: ModuleType, tmp_path: Path) -> None:
        transcript = tmp_path / "t" / "s.jsonl"
        measure.append_requests(transcript, 0, 2)
        measure.append_requests(transcript, 2, 2)
        ids = [json.loads(line)["requestId"] for line in transcript.read_text().splitlines()]
        assert ids == ["req_0", "req_1", "req_2", "req_3"]

    def test_the_event_cycle_covers_every_kind(self, measure: ModuleType, tmp_path: Path) -> None:
        transcript = tmp_path / "s.jsonl"
        events = [measure.replay_event(i, tmp_path, transcript) for i in range(10)]
        assert [e["event"] for e in events] == [
            "PreToolUse",
            "PostToolUse",
            "PreToolUse",
            "PostToolUse",
            "PreToolUse",
            "PostToolUse",
            "Status",
            "PreToolUse",
            "SubagentStop",
            "Stop",
        ]

    def test_paths_and_agents_are_new_each_cycle(self, measure: ModuleType, tmp_path: Path) -> None:
        transcript = tmp_path / "s.jsonl"
        first = measure.replay_event(8, tmp_path, transcript)["hook_input"]
        second = measure.replay_event(18, tmp_path, transcript)["hook_input"]
        assert first["agent_id"] != second["agent_id"]
        assert first["agent_transcript_path"] != second["agent_transcript_path"]

    def test_diff_ranks_sites_by_growth(self, measure: ModuleType, tmp_path: Path) -> None:
        import tracemalloc

        tracemalloc.start(1)
        try:
            tracemalloc.take_snapshot().dump(str(tmp_path / "a.snap"))
            held = [bytes(1000) for _ in range(200)]
            tracemalloc.take_snapshot().dump(str(tmp_path / "b.snap"))
        finally:
            tracemalloc.stop()
        rows = measure.diff_snapshots(tmp_path / "a.snap", tmp_path / "b.snap", 5)
        assert held
        assert rows[0]["size_diff"] >= 200_000
        assert len(rows) <= 5
