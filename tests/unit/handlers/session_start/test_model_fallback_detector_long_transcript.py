"""What the model-fallback detector takes apart of a long transcript, and that its answers stay."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.session_start.model_fallback_detector import (
    ModelFallbackDetectorHandler,
)
from claude_code_hooks_daemon.utils.model_fallback_records import UNKNOWN_MODEL

_FIRST = "model-one"
_SECOND = "model-two"
_THIRD = "model-three"
_LINES = 1000


def _record(original: str = _FIRST, fallback: str = _SECOND, second: int = 0) -> dict[str, Any]:
    return {
        "type": "system",
        "subtype": "model_refusal_fallback",
        "scope": "session",
        "timestamp": f"2026-08-27T06:51:{second:02d}Z",
        "originalModel": original,
        "fallbackModel": fallback,
        "apiRefusalCategory": "cyber",
    }


def _said(model: str, text: str = "hello") -> dict[str, Any]:
    content = [{"type": "text", "text": text}]
    message = {"role": "assistant", "model": model, "content": content}
    return {"type": "assistant", "message": message}


@pytest.fixture
def handler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModelFallbackDetectorHandler:
    monkeypatch.chdir(tmp_path)
    instance = ModelFallbackDetectorHandler()
    instance._snapshot_dir = "reports"
    monkeypatch.setattr(instance, "_resolve_state_file", lambda: tmp_path / "state.json")
    return instance


def _answer(handler: ModelFallbackDetectorHandler, path: Path, entries: list[Any]) -> str:
    lines = [entry if isinstance(entry, bytes) else json.dumps(entry).encode() for entry in entries]
    path.write_bytes(b"\n".join(lines) + b"\n")
    hook_input = {
        "hook_event_name": "SessionStart",
        "session_id": "session-1",
        "transcript_path": str(path),
    }
    return "\n".join(handler.handle(hook_input).context)


@pytest.mark.parametrize(
    ("before", "after", "taken_apart"),
    [
        ([], [], 0),
        ([_record()], [], 0),
        ([_record(), _said(_FIRST)], [], 1),
        ([], [_record()], 0),
    ],
    ids=["no-record", "still-on-the-other-model", "back-again", "a-record-at-the-end"],
)
def test_only_an_answer_that_can_matter_is_taken_apart(
    handler: ModelFallbackDetectorHandler,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    before: list[Any],
    after: list[Any],
    taken_apart: int,
) -> None:
    parsed: list[str] = []
    inner = json.loads

    def loads(text: str, *args: Any, **kwargs: Any) -> Any:
        if '"assistant"' in text:
            parsed.append(text)
        return inner(text, *args, **kwargs)

    monkeypatch.setattr(json, "loads", loads)
    model = _FIRST if any(entry == _said(_FIRST) for entry in before) else _SECOND

    _answer(handler, tmp_path / "t.jsonl", [*before, *[_said(model)] * _LINES, *after])

    assert len(parsed) == taken_apart


def test_the_original_model_only_before_the_record_is_no_recovery(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    text = _answer(handler, tmp_path / "t.jsonl", [_said(_FIRST), _record(), _said(_SECOND)])
    assert "MODEL FALLBACK DETECTED" in text


def test_the_original_model_only_in_the_text_of_an_answer_is_no_recovery(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(), _said(_SECOND, f"the model was {_FIRST}")]
    assert "MODEL FALLBACK DETECTED" in _answer(handler, tmp_path / "t.jsonl", entries)


def test_an_answer_that_quotes_a_record_is_no_recovery(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(), _said(_FIRST, "model_refusal_fallback")]
    assert "MODEL FALLBACK DETECTED" in _answer(handler, tmp_path / "t.jsonl", entries)


def test_one_answer_settles_every_earlier_record_of_its_model(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(), _record(second=1), _said(_SECOND), _said(_FIRST)]
    text = _answer(handler, tmp_path / "t.jsonl", entries)
    assert "MODEL FALLBACK DETECTED" not in text
    assert "recovered" in text.lower()


def test_a_second_record_of_a_settled_model_is_open_again(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(), _said(_FIRST), _record(second=1)]
    still_off = _answer(handler, tmp_path / "t.jsonl", entries)
    assert "MODEL FALLBACK DETECTED" in still_off


def test_and_it_is_settled_once_the_model_answers_again(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(), _said(_FIRST), _record(second=1), _said(_FIRST)]
    assert "MODEL FALLBACK DETECTED" not in _answer(handler, tmp_path / "t.jsonl", entries)


@pytest.mark.parametrize("back_on", [_FIRST, _SECOND])
def test_two_records_of_different_models_are_settled_each_by_its_own(
    handler: ModelFallbackDetectorHandler, tmp_path: Path, back_on: str
) -> None:
    entries = [_record(), _record(_SECOND, _THIRD, 1), _said(_THIRD), _said(back_on)]
    text = _answer(handler, tmp_path / "t.jsonl", entries)
    loud, _, soft = text.partition("recovered")
    still_off = {_FIRST: _THIRD, _SECOND: _FIRST}[back_on]
    assert "MODEL FALLBACK DETECTED" in loud
    assert still_off in loud
    assert back_on in soft


def test_an_unknown_original_model_is_never_settled(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    entries = [_record(UNKNOWN_MODEL), _said(UNKNOWN_MODEL)]
    assert "MODEL FALLBACK DETECTED" in _answer(handler, tmp_path / "t.jsonl", entries)


def test_the_lines_before_a_record_are_kept_as_they_were_read(
    handler: ModelFallbackDetectorHandler, tmp_path: Path
) -> None:
    accented = '{"type": "user", "text": "Grüße ✓"}'
    entries = [accented.encode(), b"", b'  {"type": "user", "text": "x\xffy"}  \r', _record()]

    _answer(handler, tmp_path / "t.jsonl", entries)

    body = next((tmp_path / "reports").glob("*.md")).read_text(encoding="utf-8")
    assert f'{accented}\n{{"type": "user", "text": "x\ufffdy"}}\n' in body
