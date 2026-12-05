"""Tests for the transcript tail reader and agent-transcript resolver (Plan 00471 Task 2.0)."""

from __future__ import annotations

import io
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, BinaryIO, cast

import pytest

from claude_code_hooks_daemon.utils.transcript_tail import (
    INITIAL_WINDOW_BYTES,
    MAX_WINDOW_BYTES,
    NoUsageInTail,
    TailReading,
    context_of,
    find_agent_transcript,
    input_token_equivalents,
    read_tail,
    resolve_agent_transcript,
    subagents_dir,
)


def assistant(
    ctx_read: int,
    *,
    request_id: str = "req_1",
    model: str = "claude-opus-5-5",
    stop_reason: str | None = "tool_use",
    output: int = 10,
    pad: int = 0,
) -> str:
    """One assistant record line whose context is ``ctx_read + 10`` tokens."""
    record: dict[str, Any] = {
        "type": "assistant",
        "requestId": request_id,
        "message": {
            "model": model,
            "id": f"msg_{request_id}",
            "stop_reason": stop_reason,
            "usage": {
                "input_tokens": 4,
                "cache_creation_input_tokens": 6,
                "cache_read_input_tokens": ctx_read,
                "output_tokens": output,
            },
            "content": [{"type": "text", "text": "x" * pad}],
        },
    }
    return json.dumps(record)


def user(text: str = "go") -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}})


def synthetic() -> str:
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "model": "<synthetic>",
                "stop_reason": "stop_sequence",
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        }
    )


def first_call_prefix() -> list[str]:
    """The records a subagent transcript holds when its FIRST tool call's hook fires (N517).

    Shape measured on real sub-agent transcripts: the prompt, attachments (one
    of about 220 KB), then ``api-request-shape``/``api-request-blob``/
    ``api-request`` records of about 150 KB. The first assistant record (the
    only carrier of ``usage``) is not yet flushed when the hook runs, so the
    file is over 256 KiB with no assistant record at all.
    """
    return [
        user("brief"),
        json.dumps({"type": "attachment", "attachment": {"content": "c" * 223_000}}),
        json.dumps({"type": "attachment", "attachment": {"content": "c" * 18_000}}),
        json.dumps({"type": "api-request-shape", "shape": "s" * 31_000, "shapeHash": "h"}),
        json.dumps({"type": "api-request-blob", "hash": "h1", "message": "m" * 117_000}),
        json.dumps({"type": "api-request", "id": "r1", "shapeHash": "h", "params": {}}),
    ]


def assistant_without_usage(pad: int = 1000) -> str:
    """An assistant record whose usage field is gone: the shape of a transcript format change."""
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": "x" * pad}],
            },
        }
    )


def write_lines(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class CountingFile(io.RawIOBase):
    """A binary file wrapper counting read calls."""

    def __init__(self, inner: BinaryIO, counter: list[int]) -> None:
        self._inner = inner
        self._counter = counter

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._inner.seek(offset, whence)

    def read(self, size: int = -1) -> bytes:
        self._counter.append(size)
        return self._inner.read(size)

    def close(self) -> None:
        self._inner.close()
        super().close()


def counting_opener(reads: list[int]) -> Callable[[Path], IO[bytes]]:
    """An opener for :func:`read_tail` that records every read call in ``reads``."""

    def opener(path: Path) -> IO[bytes]:
        return cast("IO[bytes]", CountingFile(path.open("rb"), reads))

    return opener


class TestReadTail:
    def test_context_is_input_plus_cache_of_last_real_request(self, tmp_path: Path) -> None:
        path = write_lines(tmp_path / "t.jsonl", [assistant(100), assistant(500, request_id="r2")])
        reading = read_tail(path)
        assert reading == TailReading(context_tokens=510, model="claude-opus-5-5", stopped=False)

    def test_synthetic_tail_is_skipped(self, tmp_path: Path) -> None:
        path = write_lines(tmp_path / "t.jsonl", [assistant(300), synthetic(), synthetic()])
        reading = read_tail(path)
        assert reading is not None
        assert reading.context_tokens == 310

    def test_end_turn_as_last_conversational_record_is_stopped(self, tmp_path: Path) -> None:
        lines = [assistant(300, stop_reason="end_turn"), json.dumps({"type": "system"})]
        reading = read_tail(write_lines(tmp_path / "t.jsonl", lines))
        assert reading is not None and reading.stopped is True

    def test_user_record_after_end_turn_means_running(self, tmp_path: Path) -> None:
        lines = [assistant(300, stop_reason="end_turn"), user("NEW TASK")]
        reading = read_tail(write_lines(tmp_path / "t.jsonl", lines))
        assert reading is not None and reading.stopped is False

    def test_no_usage_anywhere_is_none(self, tmp_path: Path) -> None:
        assert read_tail(write_lines(tmp_path / "t.jsonl", [user(), synthetic()])) is None

    def test_empty_file_is_none(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"")
        assert read_tail(path) is None

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(OSError):
            read_tail(tmp_path / "absent.jsonl")

    def test_garbage_lines_are_ignored(self, tmp_path: Path) -> None:
        path = write_lines(tmp_path / "t.jsonl", [assistant(50), "not json", "[1, 2]"])
        reading = read_tail(path)
        assert reading is not None and reading.context_tokens == 60

    def test_a_non_json_line_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = write_lines(tmp_path / "t.jsonl", [assistant(50), "not json"])
        with caplog.at_level(logging.DEBUG):
            read_tail(path)
        assert "not a transcript record" in caplog.text

    def test_trailing_line_larger_than_a_chunk_is_read_in_bounded_chunks(
        self, tmp_path: Path
    ) -> None:
        """A 300 KB trailing record is found in several reads, none above the 64 KiB chunk."""
        lines = [user()] * 3 + [assistant(777, pad=300_000)]
        path = write_lines(tmp_path / "t.jsonl", lines)
        reads: list[int] = []
        reading = read_tail(path, opener=counting_opener(reads))
        assert reading is not None and reading.context_tokens == 787
        assert 1 < len(reads) <= 6
        assert max(reads) <= INITIAL_WINDOW_BYTES

    def test_read_count_does_not_scale_with_file_size(self, tmp_path: Path) -> None:
        """The same number of reads for a 1 MB and an 8 MB transcript."""
        counts = []
        for megabytes in (1, 8):
            filler = [assistant(i, request_id=f"r{i}", pad=1000) for i in range(megabytes * 1000)]
            path = write_lines(
                tmp_path / f"t{megabytes}.jsonl", [*filler, assistant(9, request_id="z")]
            )
            assert path.stat().st_size >= megabytes * 1_000_000
            reads: list[int] = []
            reading = read_tail(path, opener=counting_opener(reads))
            assert reading is not None and reading.context_tokens == 19
            counts.append(len(reads))
        assert counts[0] == counts[1] == 1


class TestMissPathIsBounded:
    """No recognisable usage must not make a gate read the whole transcript (review B2)."""

    @staticmethod
    def usage_free(path: Path, megabytes: int) -> Path:
        filler = [assistant_without_usage() for _ in range(megabytes * 1000)]
        write_lines(path, filler)
        assert path.stat().st_size >= megabytes * 1_000_000
        return path

    @pytest.mark.parametrize("megabytes", [1, 8])
    def test_a_large_usage_free_transcript_is_unmeasured_within_the_cap(
        self, tmp_path: Path, megabytes: int
    ) -> None:
        path = self.usage_free(tmp_path / f"t{megabytes}.jsonl", megabytes)
        reads: list[int] = []
        with pytest.raises(NoUsageInTail):
            read_tail(path, opener=counting_opener(reads))
        assert sum(reads) <= min(path.stat().st_size, MAX_WINDOW_BYTES)

    def test_a_small_fresh_transcript_is_none(self, tmp_path: Path) -> None:
        path = write_lines(tmp_path / "t.jsonl", [user()] * 10)
        assert read_tail(path) is None

    def test_a_first_call_transcript_over_256_kib_is_a_fresh_agent(self, tmp_path: Path) -> None:
        """N517: no assistant record yet means no request measured yet, whatever the size."""
        path = write_lines(tmp_path / "t.jsonl", first_call_prefix())
        assert path.stat().st_size > 256 * 1024
        assert read_tail(path) is None

    def test_a_usage_free_assistant_record_is_unmeasured_even_when_small(
        self, tmp_path: Path
    ) -> None:
        """An assistant record with no usage is a format change, not a fresh agent."""
        path = write_lines(tmp_path / "t.jsonl", [user(), assistant_without_usage()])
        with pytest.raises(NoUsageInTail):
            read_tail(path)

    def test_a_fresh_prefix_beyond_the_cap_is_unmeasured(self, tmp_path: Path) -> None:
        """Past the cap the start of the file is unread, so freshness cannot be shown."""
        path = write_lines(tmp_path / "t.jsonl", first_call_prefix())
        with pytest.raises(NoUsageInTail):
            read_tail(path, initial_window=64 * 1024, max_window=128 * 1024)

    def test_usage_found_after_growing_reads_each_byte_once(self, tmp_path: Path) -> None:
        lines = [assistant(5), *[user("x" * 1000) for _ in range(600)]]
        path = write_lines(tmp_path / "t.jsonl", lines)
        reads: list[int] = []
        reading = read_tail(path, opener=counting_opener(reads))
        assert reading is not None and reading.context_tokens == 15
        assert sum(reads) <= path.stat().st_size


class TestInputTokenEquivalents:
    def test_weights(self) -> None:
        usage = {
            "input_tokens": 100,
            "cache_creation_input_tokens": 300,
            "cache_read_input_tokens": 1000,
            "output_tokens": 10,
            "cache_creation": {"ephemeral_1h_input_tokens": 100},
        }
        # 100 + 200*1.25 + 100*2 + 1000*0.1 + 10*5
        assert input_token_equivalents(usage) == pytest.approx(700.0)

    def test_junk_counts_as_zero(self) -> None:
        assert input_token_equivalents({"input_tokens": "x", "output_tokens": True}) == 0.0


def _server_tool_usage(iterations: list[dict[str, Any]]) -> dict[str, Any]:
    """The issue's record: top-level fields are the SUM of the ``message`` iterations."""
    return {
        "input_tokens": 4,
        "cache_read_input_tokens": 452_581,
        "cache_creation_input_tokens": 3_903,
        "output_tokens": 660,
        "iterations": iterations,
    }


ISSUE_ITERATIONS: list[dict[str, Any]] = [
    {
        "type": "message",
        "input_tokens": 2,
        "cache_read_input_tokens": 225_311,
        "cache_creation_input_tokens": 1_959,
    },
    {
        "type": "advisor_message",
        "input_tokens": 219_456,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    },
    {
        "type": "message",
        "input_tokens": 2,
        "cache_read_input_tokens": 227_270,
        "cache_creation_input_tokens": 1_944,
    },
]


class TestServerToolTurn:
    """Issue 150: a server-tool turn's top-level usage sums its executor requests."""

    def test_context_is_the_last_message_iteration(self) -> None:
        assert context_of(_server_tool_usage(ISSUE_ITERATIONS)) == 229_216

    def test_advisor_message_is_never_counted(self) -> None:
        iterations = [
            ISSUE_ITERATIONS[0],
            {"type": "advisor_message", "input_tokens": 900_000},
        ]
        assert context_of(_server_tool_usage(iterations)) == 2 + 225_311 + 1_959

    def test_read_tail_reports_the_corrected_context(self, tmp_path: Path) -> None:
        record = {
            "type": "assistant",
            "message": {
                "model": "claude-opus-5-5",
                "usage": _server_tool_usage(ISSUE_ITERATIONS),
            },
        }
        reading = read_tail(write_lines(tmp_path / "t.jsonl", [user(), json.dumps(record)]))
        assert reading is not None and reading.context_tokens == 229_216

    def test_turn_without_iterations_is_unchanged(self) -> None:
        usage = {
            "input_tokens": 4,
            "cache_read_input_tokens": 100,
            "cache_creation_input_tokens": 6,
        }
        assert context_of(usage) == 110

    def test_empty_iterations_list_is_unchanged(self) -> None:
        usage = {"input_tokens": 4, "cache_read_input_tokens": 100, "iterations": []}
        assert context_of(usage) == 104

    def test_no_message_iteration_falls_back_to_top_level_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        usage = _server_tool_usage([ISSUE_ITERATIONS[1]])
        with caplog.at_level(logging.DEBUG):
            assert context_of(usage) == 4 + 452_581 + 3_903
        assert "no message iteration" in caplog.text


class TestResolver:
    def test_agent_own_transcript_is_used_directly(self, tmp_path: Path) -> None:
        own = tmp_path / "s1" / "subagents" / "agent-abc.jsonl"
        own.parent.mkdir(parents=True)
        own.write_text("")
        assert resolve_agent_transcript(str(own), "s1", "abc") == own

    def test_main_transcript_derives_agent_path(self, tmp_path: Path) -> None:
        main = tmp_path / "s1.jsonl"
        main.write_text("")
        agent = tmp_path / "s1" / "subagents" / "agent-abc.jsonl"
        agent.parent.mkdir(parents=True)
        agent.write_text("")
        assert resolve_agent_transcript(str(main), "s1", "abc") == agent

    def test_neither_exists_is_none(self, tmp_path: Path) -> None:
        assert resolve_agent_transcript(str(tmp_path / "s1.jsonl"), "s1", "abc") is None

    def test_missing_inputs_are_none(self) -> None:
        assert resolve_agent_transcript("", "s1", "abc") is None
        assert resolve_agent_transcript("/x/s1.jsonl", "s1", "") is None

    def test_agent_id_cannot_escape_the_directory(self, tmp_path: Path) -> None:
        assert resolve_agent_transcript(str(tmp_path / "s1.jsonl"), "s1", "../../etc") is None

    def test_find_agent_transcript_picks_the_newest_confirmed_generation(
        self, tmp_path: Path
    ) -> None:
        old = tmp_path / "agent-aw-1111.jsonl"
        new = tmp_path / "agent-aw-2222.jsonl"
        other = tmp_path / "agent-aw-3333.jsonl"
        for index, path in enumerate((old, new, other)):
            path.write_text("", encoding="utf-8")
            meta = path.with_name(path.name.removesuffix(".jsonl") + ".meta.json")
            meta.write_text(json.dumps({"name": "w" if path != other else "x"}))
            os.utime(path, (1000 + index, 1000 + index))
        assert find_agent_transcript(tmp_path, "w") == new
        assert find_agent_transcript(tmp_path, "nobody") is None

    def test_find_agent_transcript_raises_when_the_directory_cannot_be_listed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(path: Path) -> Any:
            raise PermissionError(13, "Permission denied", str(path))

        monkeypatch.setattr("os.scandir", refuse)
        with pytest.raises(PermissionError):
            find_agent_transcript(tmp_path, "plan464-impl")

    def test_subagents_dir_for_both_shapes(self, tmp_path: Path) -> None:
        own = tmp_path / "s1" / "subagents" / "agent-abc.jsonl"
        assert subagents_dir(str(own), "s1") == own.parent
        assert subagents_dir(str(tmp_path / "s1.jsonl"), "s1") == tmp_path / "s1" / "subagents"
        assert subagents_dir("", "s1") is None
