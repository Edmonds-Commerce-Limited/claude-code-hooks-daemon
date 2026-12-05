"""The Stop freshness poll re-parses the transcript only when the file changed.

Plan 00648 Task 2.2 (unit b): an unflushed turn makes the Stop handler poll up
to 30 times. Each poll used to re-parse the whole bounded tail (up to 1 MiB), so
a Stop's cost grew with the transcript for the whole three-second budget. A
poll that finds the file unchanged since the previous poll cannot see anything
new, so it skips the parse.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import transcript_reader as transcript_reader_module
from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.handlers.stop import auto_continue_stop
from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import AutoContinueStopHandler

_ATTEMPTS = 5


def _text_less_line(index: int) -> str:
    message = {"id": f"m{index}", "role": "assistant", "usage": {"output_tokens": 1}}
    return json.dumps({"type": "assistant", "requestId": f"r{index}", "message": message})


def _text_line(text: str) -> str:
    message = {"id": "final", "role": "assistant", "content": [{"type": "text", "text": text}]}
    return json.dumps(
        {"type": "assistant", "requestId": "rfinal", "uuid": "u-final", "message": message}
    )


@pytest.fixture
def transcript(tmp_path: Path) -> Path:
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(_text_less_line(i) for i in range(20)) + "\n")
    return path


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every tail parse the poll performs, and skip the sleeping."""
    calls: list[str] = []
    original = TranscriptReader.load_tail

    def counting(self: TranscriptReader, transcript_path: str, *args: Any, **kwargs: Any) -> None:
        calls.append(transcript_path)
        original(self, transcript_path, *args, **kwargs)

    monkeypatch.setattr(TranscriptReader, "load_tail", counting)
    monkeypatch.setattr(auto_continue_stop, "_HAS_EXPLANATION_RETRY_ATTEMPTS", _ATTEMPTS)
    monkeypatch.setattr(auto_continue_stop.time, "sleep", lambda _seconds: None)
    return calls


def _reader_for(path: Path) -> TranscriptReader:
    reader = TranscriptReader()
    reader.load_tail(str(path))
    return reader


class TestPollSkipsUnchangedTranscript:
    def test_an_unchanged_file_is_parsed_once_across_all_attempts(
        self, transcript: Path, parses: list[str]
    ) -> None:
        reader = _reader_for(transcript)
        parses.clear()

        result = AutoContinueStopHandler()._await_fresh_assistant_message(reader, None)

        assert result is None
        assert len(parses) == 1

    def test_a_file_that_grows_is_parsed_again(
        self, transcript: Path, parses: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reader = _reader_for(transcript)
        parses.clear()
        sleeps = {"count": 0}

        def grow_on_second_sleep(_seconds: float) -> None:
            sleeps["count"] += 1
            if sleeps["count"] == 3:
                with transcript.open("a") as handle:
                    handle.write(_text_line("STOPPING BECAUSE: done") + "\n")

        monkeypatch.setattr(auto_continue_stop.time, "sleep", grow_on_second_sleep)

        result = AutoContinueStopHandler()._await_fresh_assistant_message(reader, None)

        assert result is not None
        assert result.uuid == "u-final"
        assert len(parses) == 2

    def test_a_transcript_that_appears_mid_poll_is_parsed(
        self, tmp_path: Path, parses: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        late = tmp_path / "late.jsonl"
        reader = _reader_for(late)
        parses.clear()
        sleeps = {"count": 0}

        def create_on_third_sleep(_seconds: float) -> None:
            sleeps["count"] += 1
            if sleeps["count"] == 3:
                late.write_text(_text_line("STOPPING BECAUSE: done") + "\n")

        monkeypatch.setattr(auto_continue_stop.time, "sleep", create_on_third_sleep)

        result = AutoContinueStopHandler()._await_fresh_assistant_message(reader, None)

        assert result is not None
        assert len(parses) == 2


class TestTranscriptSignature:
    def test_signature_changes_when_the_file_grows(self, transcript: Path) -> None:
        before = auto_continue_stop._transcript_signature(str(transcript))
        with transcript.open("a") as handle:
            handle.write(_text_less_line(99) + "\n")
        assert auto_continue_stop._transcript_signature(str(transcript)) != before

    def test_a_missing_file_has_the_unstatable_signature(self, tmp_path: Path) -> None:
        signature = auto_continue_stop._transcript_signature(str(tmp_path / "absent.jsonl"))
        assert signature == auto_continue_stop._UNSTATABLE_SIGNATURE


def test_module_reader_reference_is_the_class_under_test() -> None:
    """Guard: the handler builds readers from the class this file patches."""
    assert auto_continue_stop.TranscriptReader is transcript_reader_module.TranscriptReader
