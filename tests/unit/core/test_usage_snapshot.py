"""Tests for the subscription-usage snapshot (Plan 00479 Task 2.1)."""

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.data_layer import get_data_layer, latest_usage, reset_data_layer
from claude_code_hooks_daemon.core.usage_snapshot import (
    HISTORY_FILE_NAME,
    MAX_HISTORY_LINES,
    TRIMMED_HISTORY_LINES,
    UsageSnapshot,
    UsageTracker,
    UsageWindow,
    read_recent_history,
    usage_state_file,
)
from tests.support.status_usage import (
    FIVE_HOUR_RESETS_AT,
    NOW,
    SEVEN_DAY_RESETS_AT,
    load_status_payload,
)


def _without_history(state_file: Path) -> list[str]:
    """File names beside the state file, less the usage history file."""
    return [p.name for p in state_file.parent.iterdir() if p.name != HISTORY_FILE_NAME]


@pytest.fixture
def state_file(tmp_path: Path) -> Path:
    """A state file path in a not-yet-created directory."""
    return tmp_path / "state" / "usage-snapshot.json"


class TestUpdate:
    """What a Status event contributes to the snapshot."""

    def test_integer_percentages_are_kept_per_window(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        snap = tracker.latest(now=NOW)
        assert snap == UsageSnapshot(
            five_hour=UsageWindow(13.0, FIVE_HOUR_RESETS_AT, NOW),
            seven_day=UsageWindow(3.0, SEVEN_DAY_RESETS_AT, NOW),
        )

    def test_fractional_percentages_are_kept(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_fractional.json"), now=NOW
        )
        snap = tracker.latest(now=NOW)
        assert snap is not None
        assert snap.five_hour is not None and snap.five_hour.used_percentage == 67.4
        assert snap.seven_day is not None and snap.seven_day.used_percentage == 81.9

    def test_agent_thread_payload_is_read_like_the_main_thread(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("agent_thread.json"), now=NOW)
        snap = tracker.latest(now=NOW)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.used_percentage == 13.0

    def test_payload_before_first_response_leaves_no_snapshot(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("before_first_response.json"), now=NOW)
        assert tracker.latest(now=NOW) is None

    def test_payload_without_rate_limits_keeps_the_previous_snapshot(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        tracker.update_from_status_event(
            load_status_payload("before_first_response.json"), now=NOW + 5
        )
        snap = tracker.latest(now=NOW + 5)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.observed_at == NOW

    def test_one_window_absent_updates_only_the_other(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        tracker.update_from_status_event(load_status_payload("seven_day_only.json"), now=NOW + 5)
        snap = tracker.latest(now=NOW + 5)
        assert snap is not None
        assert snap.five_hour == UsageWindow(13.0, FIVE_HOUR_RESETS_AT, NOW)
        assert snap.seven_day == UsageWindow(42.0, SEVEN_DAY_RESETS_AT, NOW + 5)

    def test_newer_event_replaces_older_values(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        tracker.update_from_status_event(
            load_status_payload("main_thread_fractional.json"), now=NOW + 9
        )
        snap = tracker.latest(now=NOW + 9)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.used_percentage == 67.4
        assert snap.five_hour.observed_at == NOW + 9

    @pytest.mark.parametrize(
        "window",
        [
            {"used_percentage": "13", "resets_at": 1800010800},
            {"used_percentage": True, "resets_at": 1800010800},
            {"used_percentage": -1, "resets_at": 1800010800},
            {"used_percentage": 101, "resets_at": 1800010800},
            {"used_percentage": float("nan"), "resets_at": 1800010800},
            {"used_percentage": 13, "resets_at": "soon"},
            {"used_percentage": 13, "resets_at": 0},
            {"used_percentage": 13},
            {"resets_at": 1800010800},
            "not-a-dict",
            None,
        ],
    )
    def test_malformed_window_is_ignored(self, window: Any) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event({"rate_limits": {"five_hour": window}}, now=NOW)
        assert tracker.latest(now=NOW) is None

    def test_non_dict_rate_limits_is_ignored(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event({"rate_limits": "x"}, now=NOW)
        assert tracker.latest(now=NOW) is None

    def test_unknown_keys_are_ignored(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            {"rate_limits": {"mystery": {"used_percentage": 40, "resets_at": 1800010800}}},
            now=NOW,
        )
        assert tracker.latest(now=NOW) is None

    def test_reset_clears_memory(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        tracker.reset()
        assert tracker.latest(now=NOW) is None


class TestExpiry:
    """A window past its ``resets_at`` reads as absent."""

    def test_expired_window_is_absent_and_the_other_survives(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("five_hour_expired.json"), now=NOW)
        snap = tracker.latest(now=NOW)
        assert snap is not None
        assert snap.five_hour is None
        assert snap.seven_day is not None

    def test_window_expires_when_time_passes(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        later = FIVE_HOUR_RESETS_AT + 1
        snap = tracker.latest(now=later)
        assert snap is not None
        assert snap.five_hour is None
        assert snap.seven_day is not None

    def test_reset_instant_itself_counts_as_expired(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        snap = tracker.latest(now=float(FIVE_HOUR_RESETS_AT))
        assert snap is not None and snap.five_hour is None

    def test_all_windows_expired_gives_none(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(load_status_payload("main_thread_integer.json"), now=NOW)
        assert tracker.latest(now=SEVEN_DAY_RESETS_AT + 1.0) is None


class TestWindowHelpers:
    """Small accessors a later handler relies on."""

    def test_seconds_until_reset(self) -> None:
        window = UsageWindow(13.0, FIVE_HOUR_RESETS_AT, NOW)
        assert window.seconds_until_reset(NOW) == 10_800

    def test_seconds_until_reset_never_negative(self) -> None:
        window = UsageWindow(13.0, FIVE_HOUR_RESETS_AT, NOW)
        assert window.seconds_until_reset(FIVE_HOUR_RESETS_AT + 50.0) == 0

    def test_highest_used_percentage(self) -> None:
        snap = UsageSnapshot(UsageWindow(10.0, 5, 0.0), UsageWindow(80.0, 5, 0.0))
        assert snap.highest_used_percentage() == 80.0

    def test_highest_used_percentage_with_one_window(self) -> None:
        assert UsageSnapshot(None, UsageWindow(7.0, 5, 0.0)).highest_used_percentage() == 7.0


class TestPersistence:
    """The snapshot is persisted host-wide, atomically, and fails open."""

    def test_update_writes_the_file(self, state_file: Path) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        data = json.loads(state_file.read_text("utf-8"))
        assert data["five_hour"] == {
            "used_percentage": 13.0,
            "resets_at": FIVE_HOUR_RESETS_AT,
            "observed_at": NOW,
        }
        assert data["seven_day"]["used_percentage"] == 3.0

    def test_no_temp_files_left_behind(self, state_file: Path) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        assert _without_history(state_file) == [state_file.name]

    def test_failed_rename_leaves_no_temp_file_behind(
        self, state_file: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A non-empty directory where the snapshot belongs makes the rename fail.
        state_file.mkdir(parents=True)
        (state_file / "occupant").write_text("x", "utf-8")
        tracker = UsageTracker()
        with caplog.at_level("WARNING"):
            tracker.update_from_status_event(
                load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
            )
        assert "usage snapshot" in caplog.text.lower()
        assert _without_history(state_file) == [state_file.name]

    def test_fresh_tracker_reads_the_file(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        snap = UsageTracker().latest(now=NOW + 1, state_file=state_file)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.used_percentage == 13.0
        assert snap.five_hour.observed_at == NOW

    def test_file_window_past_its_reset_is_absent(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        snap = UsageTracker().latest(now=FIVE_HOUR_RESETS_AT + 1.0, state_file=state_file)
        assert snap is not None and snap.five_hour is None

    def test_memory_wins_over_the_file(self, state_file: Path) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        state_file.write_text(json.dumps({"five_hour": {"used_percentage": 99}}), "utf-8")
        snap = tracker.latest(now=NOW, state_file=state_file)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.used_percentage == 13.0

    def test_unchanged_snapshot_is_not_rewritten_within_the_heartbeat(
        self, state_file: Path
    ) -> None:
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        tracker.update_from_status_event(payload, now=NOW, state_file=state_file)
        state_file.write_text("sentinel", "utf-8")
        tracker.update_from_status_event(payload, now=NOW + 1, state_file=state_file)
        assert state_file.read_text("utf-8") == "sentinel"

    def test_unchanged_snapshot_is_rewritten_after_the_heartbeat(self, state_file: Path) -> None:
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        tracker.update_from_status_event(payload, now=NOW, state_file=state_file)
        state_file.write_text("sentinel", "utf-8")
        tracker.update_from_status_event(payload, now=NOW + 61, state_file=state_file)
        data = json.loads(state_file.read_text("utf-8"))
        assert data["five_hour"]["observed_at"] == NOW + 61

    def test_changed_snapshot_is_rewritten_at_once(self, state_file: Path) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        tracker.update_from_status_event(
            load_status_payload("main_thread_fractional.json"), now=NOW + 1, state_file=state_file
        )
        data = json.loads(state_file.read_text("utf-8"))
        assert data["five_hour"]["used_percentage"] == 67.4

    def test_event_without_usage_writes_nothing(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("before_first_response.json"), now=NOW, state_file=state_file
        )
        assert not state_file.exists()

    @pytest.mark.parametrize(
        "text",
        ["", "not json", "[]", '{"five_hour": "x"}', '{"five_hour": {"used_percentage": 5}}'],
    )
    def test_unreadable_file_reads_as_no_data(self, state_file: Path, text: str) -> None:
        state_file.parent.mkdir(parents=True)
        state_file.write_text(text, "utf-8")
        assert UsageTracker().latest(now=NOW, state_file=state_file) is None

    def test_missing_file_reads_as_no_data(self, state_file: Path) -> None:
        assert UsageTracker().latest(now=NOW, state_file=state_file) is None

    def test_write_failure_fails_open_and_keeps_memory(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        blocker = tmp_path / "blocker"
        blocker.write_text("a file where a directory is needed", "utf-8")
        tracker = UsageTracker()
        with caplog.at_level("WARNING"):
            tracker.update_from_status_event(
                load_status_payload("main_thread_integer.json"),
                now=NOW,
                state_file=blocker / "usage-snapshot.json",
            )
        assert "usage snapshot" in caplog.text.lower()
        assert tracker.latest(now=NOW) is not None

    def test_write_failure_is_not_retried_every_event(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        blocker = tmp_path / "blocker"
        blocker.write_text("x", "utf-8")
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        with caplog.at_level("WARNING"):
            for offset in range(5):
                tracker.update_from_status_event(
                    payload, now=NOW + offset, state_file=blocker / "u.json"
                )
        assert caplog.text.lower().count("usage snapshot") == 1

    def test_concurrent_updates_do_not_corrupt_the_file(self, state_file: Path) -> None:
        tracker = UsageTracker()
        payloads = [
            load_status_payload("main_thread_integer.json"),
            load_status_payload("agent_thread.json"),
        ]

        def worker(index: int) -> None:
            for step in range(20):
                tracker.update_from_status_event(
                    payloads[index], now=NOW + step * 100, state_file=state_file
                )

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert json.loads(state_file.read_text("utf-8"))["five_hour"]["used_percentage"] == 13.0


class TestStateFile:
    """Where the host-wide file lives."""

    def test_lives_directly_in_the_daemon_untracked_dir(self, tmp_path: Path) -> None:
        assert usage_state_file(tmp_path) == tmp_path / "usage-snapshot.json"


class TestSpendLimit:
    """``rate_limits.spend_limit`` (gateway spend limit; percentage may exceed 100)."""

    @staticmethod
    def _payload(spend: Any) -> dict[str, Any]:
        return {"rate_limits": {"spend_limit": spend}}

    def test_spend_limit_alone_gives_a_snapshot(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            self._payload({"used_percentage": 62.8, "resets_at": 1800010800, "used_usd": 3}),
            now=NOW,
        )
        snap = tracker.latest(now=NOW)
        assert snap is not None
        assert snap.five_hour is None and snap.seven_day is None
        assert snap.spend_limit == UsageWindow(62.8, 1800010800, NOW)

    def test_percentage_above_100_is_kept(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            self._payload({"used_percentage": 140, "resets_at": 1800010800}), now=NOW
        )
        snap = tracker.latest(now=NOW)
        assert snap is not None and snap.spend_limit is not None
        assert snap.spend_limit.used_percentage == 140.0

    def test_spend_limit_sits_beside_the_subscription_windows(self) -> None:
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        payload["rate_limits"]["spend_limit"] = {"used_percentage": 5, "resets_at": 1800010800}
        tracker.update_from_status_event(payload, now=NOW)
        snap = tracker.latest(now=NOW)
        assert snap is not None
        assert snap.five_hour is not None and snap.spend_limit is not None

    def test_spend_limit_does_not_feed_the_subscription_ceiling_figure(self) -> None:
        snap = UsageSnapshot(None, None, spend_limit=UsageWindow(140.0, 5, 0.0))
        assert snap.highest_used_percentage() is None

    @pytest.mark.parametrize(
        "spend",
        [
            {"used_percentage": -1, "resets_at": 1800010800},
            {"used_percentage": "x", "resets_at": 1800010800},
            {"used_percentage": float("inf"), "resets_at": 1800010800},
            {"used_percentage": 1e308, "resets_at": 1800010800},
            {"used_percentage": 10000.5, "resets_at": 1800010800},
            {"used_percentage": 10},
            "not-a-dict",
            None,
        ],
    )
    def test_malformed_spend_limit_is_ignored(self, spend: Any) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(self._payload(spend), now=NOW)
        assert tracker.latest(now=NOW) is None

    def test_percentage_at_the_cap_is_kept(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            self._payload({"used_percentage": 10000, "resets_at": 1800010800}), now=NOW
        )
        snap = tracker.latest(now=NOW)
        assert snap is not None and snap.spend_limit is not None

    @pytest.mark.parametrize("value", [1e308, 10000.5])
    def test_file_with_an_absurd_spend_percentage_is_ignored(
        self, state_file: Path, value: float
    ) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        data = json.loads(state_file.read_text("utf-8"))
        data["spend_limit"] = {
            "used_percentage": value,
            "resets_at": 1800010800,
            "observed_at": NOW,
        }
        state_file.write_text(json.dumps(data), "utf-8")
        snap = UsageTracker().latest(now=NOW, state_file=state_file)
        assert snap is not None and snap.five_hour is not None and snap.spend_limit is None

    def test_malformed_spend_limit_keeps_the_good_windows(self) -> None:
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        payload["rate_limits"]["spend_limit"] = "junk"
        tracker.update_from_status_event(payload, now=NOW)
        snap = tracker.latest(now=NOW)
        assert snap is not None and snap.five_hour is not None and snap.spend_limit is None

    def test_expired_spend_limit_is_absent(self) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            self._payload({"used_percentage": 50, "resets_at": 1800010800}), now=NOW
        )
        assert tracker.latest(now=NOW + 20000) is None

    def test_spend_limit_survives_a_restart_through_the_file(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            self._payload({"used_percentage": 140, "resets_at": 1800010800}),
            now=NOW,
            state_file=state_file,
        )
        snap = UsageTracker().latest(now=NOW, state_file=state_file)
        assert snap is not None and snap.spend_limit is not None
        assert snap.spend_limit.used_percentage == 140.0

    def test_file_with_malformed_spend_limit_keeps_the_other_windows(
        self, state_file: Path
    ) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        data = json.loads(state_file.read_text("utf-8"))
        data["spend_limit"] = {"used_percentage": "x"}
        state_file.write_text(json.dumps(data), "utf-8")
        snap = UsageTracker().latest(now=NOW, state_file=state_file)
        assert snap is not None and snap.five_hour is not None and snap.spend_limit is None


class TestDataLayerAccessor:
    """``latest_usage()`` is the accessor later handlers call."""

    @pytest.fixture(autouse=True)
    def _fresh_layer(self) -> Any:
        reset_data_layer()
        yield
        reset_data_layer()

    def test_returns_none_before_any_event(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.data_layer.resolve_usage_state_file", lambda: None
        )
        assert latest_usage(now=NOW) is None

    def test_returns_what_the_data_layer_tracker_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.data_layer.resolve_usage_state_file", lambda: None
        )
        get_data_layer().usage.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW
        )
        snap = latest_usage(now=NOW)
        assert snap is not None and snap.five_hour is not None
        assert snap.five_hour.used_percentage == 13.0

    def test_falls_back_to_the_host_wide_file(
        self, monkeypatch: pytest.MonkeyPatch, state_file: Path
    ) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.data_layer.resolve_usage_state_file",
            lambda: state_file,
        )
        snap = latest_usage(now=NOW + 1)
        assert snap is not None and snap.seven_day is not None
        assert snap.seven_day.used_percentage == 3.0


class TestUsageHistory:
    """Plan 00479 Task 9.6: each usage change is appended to a bounded JSONL history."""

    @staticmethod
    def _lines(state_file: Path) -> list[dict[str, Any]]:
        path = state_file.parent / HISTORY_FILE_NAME
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()]

    def test_a_change_appends_one_line_keyed_by_the_weekly_reset(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        (line,) = self._lines(state_file)
        assert line["weekly_resets_at"] == SEVEN_DAY_RESETS_AT
        assert line["observed_at"] == NOW
        assert line["seven_day"]["used_percentage"] == 3.0
        assert line["five_hour"]["used_percentage"] == 13.0

    def test_unchanged_readings_and_heartbeats_append_nothing(self, state_file: Path) -> None:
        tracker = UsageTracker()
        payload = load_status_payload("main_thread_integer.json")
        tracker.update_from_status_event(payload, now=NOW, state_file=state_file)
        tracker.update_from_status_event(payload, now=NOW + 1, state_file=state_file)
        tracker.update_from_status_event(payload, now=NOW + 61, state_file=state_file)
        assert len(self._lines(state_file)) == 1

    def test_a_changed_reading_appends_another_line(self, state_file: Path) -> None:
        tracker = UsageTracker()
        tracker.update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        tracker.update_from_status_event(
            load_status_payload("main_thread_fractional.json"), now=NOW + 1, state_file=state_file
        )
        assert len(self._lines(state_file)) == 2

    def test_a_restart_does_not_repeat_the_last_reading(self, state_file: Path) -> None:
        payload = load_status_payload("main_thread_integer.json")
        UsageTracker().update_from_status_event(payload, now=NOW, state_file=state_file)
        UsageTracker().update_from_status_event(payload, now=NOW + 5, state_file=state_file)
        assert len(self._lines(state_file)) == 1

    def test_the_history_is_bounded_to_the_newest_lines(
        self, state_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("claude_code_hooks_daemon.core.usage_snapshot.MAX_HISTORY_LINES", 6)
        monkeypatch.setattr("claude_code_hooks_daemon.core.usage_snapshot.TRIMMED_HISTORY_LINES", 4)
        tracker = UsageTracker()
        for step in range(9):
            self._feed(tracker, state_file, step)
        lines = self._lines(state_file)
        assert len(lines) <= 6
        assert [line["seven_day"]["used_percentage"] for line in lines] == [13, 14, 15, 16, 17, 18]

    @staticmethod
    def _feed(tracker: UsageTracker, state_file: Path, step: int) -> None:
        payload = load_status_payload("main_thread_integer.json")
        payload["rate_limits"]["seven_day"]["used_percentage"] = 10 + step
        tracker.update_from_status_event(payload, now=NOW + step, state_file=state_file)

    def test_trimming_leaves_headroom_so_the_next_append_does_not_rewrite(
        self, state_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("claude_code_hooks_daemon.core.usage_snapshot.MAX_HISTORY_LINES", 6)
        monkeypatch.setattr("claude_code_hooks_daemon.core.usage_snapshot.TRIMMED_HISTORY_LINES", 4)
        tracker = UsageTracker()
        for step in range(7):
            self._feed(tracker, state_file, step)
        history = state_file.parent / HISTORY_FILE_NAME
        assert len(self._lines(state_file)) == 4
        inode = history.stat().st_ino
        self._feed(tracker, state_file, 7)
        assert len(self._lines(state_file)) == 5
        assert history.stat().st_ino == inode

    def test_a_torn_last_line_does_not_swallow_the_next_record(self, state_file: Path) -> None:
        state_file.parent.mkdir(parents=True)
        history = state_file.parent / HISTORY_FILE_NAME
        history.write_text('{"observed_at": 1, "weekly_res', encoding="utf-8")
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        lines = history.read_text("utf-8").splitlines()
        assert lines[0] == '{"observed_at": 1, "weekly_res'
        assert json.loads(lines[1])["seven_day"]["used_percentage"] == 3.0

    def test_the_duplicate_check_reads_only_the_tail(self, state_file: Path) -> None:
        payload = load_status_payload("main_thread_integer.json")
        UsageTracker().update_from_status_event(payload, now=NOW, state_file=state_file)
        history = state_file.parent / HISTORY_FILE_NAME
        history.write_bytes(b"x" * 1_000_000 + b"\n" + history.read_bytes())
        UsageTracker().update_from_status_event(payload, now=NOW + 5, state_file=state_file)
        assert history.read_bytes().count(b"\n") == 2

    def test_the_bound_is_a_sane_default(self) -> None:
        assert MAX_HISTORY_LINES >= 1000
        assert 0 < TRIMMED_HISTORY_LINES < MAX_HISTORY_LINES

    def test_a_history_failure_does_not_lose_the_snapshot_file(self, state_file: Path) -> None:
        state_file.parent.mkdir(parents=True)
        (state_file.parent / HISTORY_FILE_NAME).mkdir()
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        assert json.loads(state_file.read_text("utf-8"))["seven_day"]["used_percentage"] == 3.0

    def test_the_file_carries_no_identity(self, state_file: Path) -> None:
        UsageTracker().update_from_status_event(
            load_status_payload("main_thread_integer.json"), now=NOW, state_file=state_file
        )
        keys = set(self._lines(state_file)[0])
        assert keys == {"observed_at", "weekly_resets_at", "five_hour", "seven_day"}


class TestReadRecentHistory:
    """Plan 00479 Task 9.6: the history's recent lines for one account, read from the tail."""

    @staticmethod
    def _line(observed_at: float, weekly: int | None, pct: float = 50.0) -> str:
        return json.dumps(
            {
                "observed_at": observed_at,
                "weekly_resets_at": weekly,
                "seven_day": {"used_percentage": pct, "resets_at": weekly},
            }
        )

    @pytest.fixture
    def history(self, tmp_path: Path) -> Path:
        return tmp_path / HISTORY_FILE_NAME

    def test_keeps_only_the_account_and_window_asked_for(self, history: Path) -> None:
        history.write_text(
            "\n".join(
                [
                    self._line(100.0, 7),
                    self._line(200.0, 8),
                    self._line(300.0, 7),
                    self._line(400.0, 7),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        records = read_recent_history(history, weekly_resets_at=7, since=150.0)
        assert [record["observed_at"] for record in records] == [300.0, 400.0]

    def test_a_missing_file_gives_nothing(self, tmp_path: Path) -> None:
        assert read_recent_history(tmp_path / "absent.jsonl", 7, 0.0) == []

    def test_an_unreadable_file_gives_nothing(self, tmp_path: Path) -> None:
        directory = tmp_path / HISTORY_FILE_NAME
        directory.mkdir()
        assert read_recent_history(directory, 7, 0.0) == []

    def test_torn_and_malformed_lines_are_skipped(self, history: Path) -> None:
        history.write_text(
            "\n".join(
                [
                    '{"observed_at": 1, "weekly_res',
                    "[1, 2]",
                    '{"observed_at": "late", "weekly_resets_at": 7}',
                    self._line(300.0, 7),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        records = read_recent_history(history, 7, 0.0)
        assert [record["observed_at"] for record in records] == [300.0]

    def test_only_the_tail_of_a_large_file_is_read(self, history: Path) -> None:
        history.write_text(
            self._line(1.0, 7) + "\n" + "x" * 1_000_000 + "\n" + self._line(900.0, 7) + "\n",
            encoding="utf-8",
        )
        records = read_recent_history(history, 7, 0.0)
        assert [record["observed_at"] for record in records] == [900.0]

    def test_a_line_cut_by_the_tail_boundary_is_dropped(self, history: Path) -> None:
        history.write_text(
            "".join(self._line(float(step), 7) + "\n" for step in range(5000)),
            encoding="utf-8",
        )
        records = read_recent_history(history, 7, 0.0)
        assert records
        assert records[-1]["observed_at"] == 4999.0
        assert records[0]["observed_at"] > 0.0
