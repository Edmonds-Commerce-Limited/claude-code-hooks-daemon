"""Code Mode transcripts: virtual inner-call entries are not the model's turns.

Plan 00650 Task 2.5(d). In Code Mode each call a `REPL` script makes appears in
the transcript as an assistant entry (`isVirtual: true`, `madeBy: "other"`)
holding a `tool_use` whose id is `repl_<uuid>`, a user entry (`isVirtual:
true`, `turnCompanion: true`) holding its `tool_result`, and
`data-flow-records` lines. None of those is something the model said or a
user typed: counting a turn, picking "the last assistant message", or the
latest tool result from them misreads the turn.
"""

import json
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.utils.stop_hook_helpers import (
    recent_stop_hook_block_texts_this_chain,
)
from claude_code_hooks_daemon.utils.transcript_tail import read_tail

REPL_ID = "toolu_repl_outer"
INNER_ID = "repl_0b8f6f0e-1c2d-4e3f-9a4b-5c6d7e8f9a0b"


def _assistant(
    text: str | None = None,
    *,
    tool: tuple[str, str, dict[str, Any]] | None = None,
    virtual: bool = False,
    usage: int | None = 100,
    stop_reason: str | None = None,
) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if text is not None:
        content.append({"type": "text", "text": text})
    if tool is not None:
        tool_id, name, tool_input = tool
        content.append({"type": "tool_use", "id": tool_id, "name": name, "input": tool_input})
    message: dict[str, Any] = {
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
    }
    if usage is not None:
        message["usage"] = {"input_tokens": usage, "output_tokens": 1}
    entry: dict[str, Any] = {"type": "assistant", "uuid": f"a-{text or tool}", "message": message}
    if virtual:
        entry.update({"isVirtual": True, "madeBy": "other"})
    return entry


def _result(
    tool_id: str, text: str, *, virtual: bool = False, error: bool = False
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type": "user",
        "uuid": f"u-{tool_id}",
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": error}
            ],
        },
    }
    if virtual:
        entry.update({"isVirtual": True, "turnCompanion": True})
    return entry


def _transcript(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    return path


def _load(path: Path) -> TranscriptReader:
    reader = TranscriptReader()
    reader.load(str(path))
    return reader


def _code_mode_turn(
    *, inner_text: str = "inner ok", inner_error: bool = False
) -> list[dict[str, Any]]:
    """One model turn that runs a REPL script making one inner Bash call."""
    return [
        _assistant(tool=(REPL_ID, "REPL", {"code": "await $`./qa.sh`"})),
        _assistant(tool=(INNER_ID, "Bash", {"command": "./qa.sh"}), virtual=True, usage=None),
        {"type": "data-flow-records", "records": [{"from": INNER_ID}]},
        _result(INNER_ID, inner_text, virtual=True, error=inner_error),
        _result(REPL_ID, "script returned"),
    ]


class TestVirtualEntriesAreNotTheModelsTurns:
    def test_messages_skip_virtual_entries(self, tmp_path: Path) -> None:
        reader = _load(_transcript(tmp_path, _code_mode_turn()))
        assert [m.role for m in reader.get_messages()] == ["assistant", "user"]

    def test_last_assistant_message_is_not_a_virtual_one(self, tmp_path: Path) -> None:
        entries = [_assistant("final words", stop_reason="end_turn"), *_code_mode_turn()[1:2]]
        reader = _load(_transcript(tmp_path, entries))
        message = reader.get_last_assistant_message()
        assert message is not None
        assert message.content == "final words"

    def test_last_message_count_ignores_virtual_entries(self, tmp_path: Path) -> None:
        reader = _load(_transcript(tmp_path, _code_mode_turn()))
        assert len(reader.get_last_n_messages(5)) == 2

    def test_last_tool_result_error_flag_ignores_a_virtual_inner_error(
        self, tmp_path: Path
    ) -> None:
        reader = _load(_transcript(tmp_path, _code_mode_turn(inner_error=True)))
        assert reader.last_tool_result_was_error() is False

    def test_last_tool_result_text_is_the_real_one(self, tmp_path: Path) -> None:
        entries = [*_code_mode_turn()[:4]]
        entries.insert(0, _result("toolu_prev", "real earlier result"))
        reader = _load(_transcript(tmp_path, entries))
        assert reader.get_last_tool_result_text() == "real earlier result"

    def test_inner_bash_call_pairs_with_its_own_virtual_result(self, tmp_path: Path) -> None:
        reader = _load(_transcript(tmp_path, _code_mode_turn(inner_text="3 failed")))
        bash = reader.get_last_bash_tool_use()
        assert bash is not None
        assert bash.raw["id"] == INNER_ID
        assert reader.get_tool_result_text_by_id(INNER_ID) == "3 failed"

    def test_the_repl_call_pairs_with_the_real_result_not_the_inner_one(
        self, tmp_path: Path
    ) -> None:
        reader = _load(_transcript(tmp_path, _code_mode_turn()))
        assert reader.get_tool_result_text_by_id(REPL_ID) == "script returned"

    def test_a_data_flow_records_line_is_not_a_message_or_tool_use(self, tmp_path: Path) -> None:
        reader = _load(_transcript(tmp_path, [{"type": "data-flow-records", "records": []}]))
        assert reader.get_messages() == []
        assert reader.get_tool_uses() == []

    def test_load_tail_skips_virtual_entries_too(self, tmp_path: Path) -> None:
        reader = TranscriptReader()
        reader.load_tail(str(_transcript(tmp_path, _code_mode_turn())))
        assert [m.role for m in reader.get_messages()] == ["assistant", "user"]

    def test_incremental_read_skips_virtual_entries(self, tmp_path: Path) -> None:
        path = _transcript(tmp_path, _code_mode_turn())
        messages, offset = TranscriptReader().read_incremental(str(path), 0)
        assert [m.role for m in messages] == ["assistant", "user"]
        assert offset == path.stat().st_size

    def test_a_virtual_user_entry_is_not_a_real_prompt_for_the_stop_chain(
        self, tmp_path: Path
    ) -> None:
        block = {
            "type": "user",
            "message": {"role": "user", "content": "Stop hook feedback: [R-X] blocked"},
        }
        virtual_text = {
            "type": "user",
            "isVirtual": True,
            "turnCompanion": True,
            "message": {"role": "user", "content": [{"type": "text", "text": "script output"}]},
        }
        path = _transcript(tmp_path, [block, virtual_text])
        texts = recent_stop_hook_block_texts_this_chain(str(path), lookback=20)
        assert texts == ("Stop hook feedback: [R-X] blocked",)


class TestTailReadingIgnoresVirtualEntries:
    def test_a_virtual_assistant_entry_is_not_the_agents_last_request(self, tmp_path: Path) -> None:
        entries = [
            _assistant("done", usage=1234, stop_reason="end_turn"),
            _assistant(tool=(INNER_ID, "Bash", {"command": "x"}), virtual=True, usage=999_999),
        ]
        reading = read_tail(_transcript(tmp_path, entries))
        assert reading is not None
        assert reading.context_tokens == 1234

    def test_a_trailing_virtual_entry_does_not_hide_that_the_agent_stopped(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _assistant("done", usage=1234, stop_reason="end_turn"),
            _result(INNER_ID, "late", virtual=True),
        ]
        reading = read_tail(_transcript(tmp_path, entries))
        assert reading is not None
        assert reading.stopped is True
