"""Idle eviction of transcript_spend entries (Plan 00648 Task 2.2a).

An agent that never reaches SubagentStop would keep its request-id set for the
daemon's life; an entry untouched for ``IDLE_EVICTION_SECONDS`` is dropped and
its sidecar (or a rescan) restores it if the agent speaks again.
"""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.utils.transcript_spend import (
    IDLE_EVICTION_SECONDS,
    TranscriptSpendCache,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _line(request_id: str) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "requestId": request_id,
            "message": {
                "model": "claude-opus-5-5",
                "id": f"msg_{request_id}",
                "usage": {"input_tokens": 0, "cache_read_input_tokens": 50, "output_tokens": 5},
            },
        }
    )


def _transcript(directory: Path, name: str, ids: list[str]) -> Path:
    path = directory / name
    path.write_text("".join(_line(i) + "\n" for i in ids), encoding="utf-8")
    return path


def test_idle_entry_is_evicted_and_active_one_kept(tmp_path: Path) -> None:
    clock = Clock()
    cache = TranscriptSpendCache(tmp_path / "store", clock=clock)
    idle = _transcript(tmp_path, "idle.jsonl", ["r1"])
    active = _transcript(tmp_path, "active.jsonl", ["r1"])
    cache.totals(idle)
    cache.totals(active)
    assert cache.resident() == 2

    clock.now += IDLE_EVICTION_SECONDS - 1
    cache.totals(active)
    assert cache.resident() == 2

    clock.now += 2
    cache.totals(active)
    assert cache.resident() == 1


def test_evicted_entry_is_restored_with_correct_totals(tmp_path: Path) -> None:
    clock = Clock()
    cache = TranscriptSpendCache(tmp_path / "store", clock=clock)
    idle = _transcript(tmp_path, "idle.jsonl", ["r1", "r2"])
    other = _transcript(tmp_path, "other.jsonl", ["r1"])
    assert cache.totals(idle).requests == 2

    clock.now += IDLE_EVICTION_SECONDS + 1
    cache.totals(other)
    assert cache.resident() == 1

    with idle.open("a", encoding="utf-8") as handle:
        handle.write(_line("r2") + "\n" + _line("r3") + "\n")
    assert cache.totals(idle).requests == 3


def test_memory_only_cache_rescans_after_idle_eviction(tmp_path: Path) -> None:
    clock = Clock()
    cache = TranscriptSpendCache(None, clock=clock)
    idle = _transcript(tmp_path, "idle.jsonl", ["r1", "r2"])
    other = _transcript(tmp_path, "other.jsonl", ["r1"])
    cache.totals(idle)
    clock.now += IDLE_EVICTION_SECONDS + 1
    cache.totals(other)
    assert cache.resident() == 1
    assert cache.totals(idle).requests == 2
