"""The permanent-deletion event log: one synced JSON line per event (Plan 00665)."""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.core.disposal_events import EVENTS_FILE_NAME, append_event


def test_the_events_file_name_is_stable() -> None:
    assert EVENTS_FILE_NAME == "scratch-disposal-events.jsonl"


def test_an_event_is_appended_as_one_sorted_json_line(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    append_event(path, {"b": 2, "a": 1})
    assert path.read_text(encoding="utf-8") == '{"a": 1, "b": 2}\n'


def test_later_events_are_appended_after_earlier_ones(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    append_event(path, {"n": 1})
    append_event(path, {"n": 2})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["n"] for line in lines] == [1, 2]


def test_the_directory_is_made_when_missing(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "er" / "events.jsonl"
    append_event(path, {"n": 1})
    assert path.is_file()
