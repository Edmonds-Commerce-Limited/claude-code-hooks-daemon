"""A tool result is current only within the present turn.

Review of PR #549: once `type: "user"` entries were ingested, an old failed tool
call (a grep that exited 1, a hook denial) counted as the latest result for the
rest of the session, so `release_blocker` and the stop handler's recovery and
QA-failure branches acted on a result several turns old.
"""

import json
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import AutoContinueStopHandler


def _prompt(text: str, uuid: str) -> dict[str, Any]:
    return {"type": "user", "uuid": uuid, "message": {"role": "user", "content": text}}


def _tool_use(tool_id: str, command: str, uuid: str) -> dict[str, Any]:
    return {
        "type": "assistant",
        "uuid": uuid,
        "message": {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command}}
            ],
        },
    }


def _result(tool_id: str, text: str, uuid: str, *, error: bool = False) -> dict[str, Any]:
    return {
        "type": "user",
        "uuid": uuid,
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": error}
            ],
        },
    }


def _text(text: str, uuid: str) -> dict[str, Any]:
    return {
        "type": "assistant",
        "uuid": uuid,
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def _load(tmp_path: Path, entries: list[dict[str, Any]]) -> TranscriptReader:
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    reader = TranscriptReader()
    reader.load(str(path))
    return reader


OLD_ERROR_THEN_NEW_PROMPT = [
    _prompt("do the release", "u1"),
    _tool_use("t1", "grep -q x f", "a1"),
    _result("t1", "Exit code 1", "u2", error=True),
    _text("fine, no match.", "a2"),
    _prompt("next question", "u3"),
    _text("STOPPING BECAUSE: answered.", "a3"),
]


class TestLastToolResultWasErrorIsCurrentTurnOnly:
    def test_an_error_from_an_earlier_turn_is_not_current(self, tmp_path: Path) -> None:
        reader = _load(tmp_path, OLD_ERROR_THEN_NEW_PROMPT)
        assert reader.last_tool_result_was_error() is False

    def test_an_error_followed_by_an_assistant_reply_is_not_a_silent_stop(
        self, tmp_path: Path
    ) -> None:
        entries = [*OLD_ERROR_THEN_NEW_PROMPT[:4]]
        assert _load(tmp_path, entries).last_tool_result_was_error() is False

    def test_an_error_with_nothing_after_it_is_current(self, tmp_path: Path) -> None:
        entries = [*OLD_ERROR_THEN_NEW_PROMPT[:3]]
        assert _load(tmp_path, entries).last_tool_result_was_error() is True

    def test_an_error_result_sharing_an_entry_with_text_is_current(self, tmp_path: Path) -> None:
        mixed = _result("t1", "Exit code 1", "u2", error=True)
        mixed["message"]["content"].append({"type": "text", "text": "hook context"})
        entries = [_prompt("go", "u1"), _tool_use("t1", "false", "a1"), mixed]
        assert _load(tmp_path, entries).last_tool_result_was_error() is True

    def test_an_error_in_this_turn_before_a_later_ok_result_is_not_current(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _prompt("go", "u1"),
            _tool_use("t1", "false", "a1"),
            _result("t1", "Exit code 1", "u2", error=True),
            _tool_use("t2", "true", "a2"),
            _result("t2", "ok", "u3"),
        ]
        assert _load(tmp_path, entries).last_tool_result_was_error() is False


class TestQaFailureIsCurrentTurnOnly:
    FAILED = "FAILED tests/test_x.py::test_a - assert 1 == 2\n=== 1 failed, 2 passed in 0.1s ==="

    def test_a_qa_run_that_failed_in_this_turn_counts(self, tmp_path: Path) -> None:
        entries = [
            _prompt("run qa", "u1"),
            _tool_use("t1", "pytest tests/", "a1"),
            _result("t1", self.FAILED, "u2"),
        ]
        reader = _load(tmp_path, entries)
        assert AutoContinueStopHandler()._is_qa_failure(reader) is True

    def test_a_qa_run_that_failed_in_an_earlier_turn_does_not(self, tmp_path: Path) -> None:
        entries = [
            _prompt("run qa", "u1"),
            _tool_use("t1", "pytest tests/", "a1"),
            _result("t1", self.FAILED, "u2"),
            _text("it failed, will fix later", "a2"),
            _prompt("something unrelated", "u3"),
            _text("STOPPING BECAUSE: answered.", "a3"),
        ]
        reader = _load(tmp_path, entries)
        assert AutoContinueStopHandler()._is_qa_failure(reader) is False
