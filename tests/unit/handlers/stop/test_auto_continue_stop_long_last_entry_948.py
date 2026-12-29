"""GitHub #948: a long entry at the transcript's end does not hide the client's version.

The payload's message is judged when the session's client is known to hand only this turn's reply.
Its version stands in the transcript's entries, not in every one, and the last entries can be long.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.stop import auto_continue_stop as module
from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import AutoContinueStopHandler

_CURRENT = "2.1.353"
#: Before 2.1.339 a Stop payload could carry an earlier turn's reply.
_OLDER = "2.1.338"
#: The transcript is searched from its end in blocks of this size.
_BLOCK = 65_536
#: Further from the end than this no stamp is looked for.
_LIMIT = 4 * 1024 * 1024
_EXPLAINED = "STOPPING BECAUSE: all done."


def _entry(version: str) -> str:
    message = {"role": "user", "content": "go"}
    return json.dumps({"type": "user", "version": version, "message": message})


def _long_entry(size: int, text: str = "") -> str:
    """An entry without a stamp, ``size`` bytes long or a little longer."""
    return json.dumps({"type": "attachment", "attachment": {"content": text + "x" * size}})


def _transcript(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "transcript.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _decision(transcript: Path, message: str) -> Decision:
    hook_input: dict[str, Any] = {
        "hook_event_name": "Stop",
        "stop_hook_active": False,
        "transcript_path": str(transcript),
        "last_assistant_message": message,
    }
    return AutoContinueStopHandler().handle(hook_input).decision


@pytest.fixture(autouse=True)
def _instant_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)


@pytest.mark.parametrize("size", [70_000, 450_000, 3_000_000])
class TestAStampBeforeALongEntry:
    def test_an_explained_stop_is_allowed(self, tmp_path: Path, size: int) -> None:
        transcript = _transcript(tmp_path, _entry(_CURRENT), _long_entry(size))
        assert _decision(transcript, _EXPLAINED) == Decision.ALLOW

    def test_an_unexplained_stop_is_refused(self, tmp_path: Path, size: int) -> None:
        transcript = _transcript(tmp_path, _entry(_CURRENT), _long_entry(size))
        assert _decision(transcript, "I made the change.") == Decision.DENY

    def test_the_payload_of_an_older_client_is_not_trusted(self, tmp_path: Path, size: int) -> None:
        transcript = _transcript(tmp_path, _entry(_OLDER), _long_entry(size))
        assert _decision(transcript, _EXPLAINED) == Decision.DENY


def test_short_entries_without_a_stamp_may_stand_behind_the_long_one(tmp_path: Path) -> None:
    kinds = ("permission-mode", "pr-link", "api-request-route") * 3
    short = [
        json.dumps({"type": kind, "value": "x" * (50 + 20 * at)}) for at, kind in enumerate(kinds)
    ]
    transcript = _transcript(tmp_path, _entry(_CURRENT), _long_entry(108_000), *short)
    assert _decision(transcript, _EXPLAINED) == Decision.ALLOW
    assert _decision(transcript, "I made the change.") == Decision.DENY


def test_the_last_stamp_counts(tmp_path: Path) -> None:
    long = _long_entry(_BLOCK)
    newer_last = _transcript(tmp_path, _entry(_OLDER), long, _entry(_CURRENT), long)
    assert _decision(newer_last, _EXPLAINED) == Decision.ALLOW
    older_last = _transcript(tmp_path, _entry(_CURRENT), long, _entry(_OLDER), long)
    assert _decision(older_last, _EXPLAINED) == Decision.DENY


def test_the_last_of_two_stamps_side_by_side_counts(tmp_path: Path) -> None:
    newer_last = _transcript(tmp_path, _entry(_OLDER), _entry(_CURRENT))
    assert _decision(newer_last, _EXPLAINED) == Decision.ALLOW
    older_last = _transcript(tmp_path, _entry(_CURRENT), _entry(_OLDER))
    assert _decision(older_last, _EXPLAINED) == Decision.DENY


def test_the_search_ends_at_its_limit(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path, _entry(_CURRENT), _long_entry(_LIMIT))
    assert _decision(transcript, _EXPLAINED) == Decision.DENY


def test_a_stamp_in_the_text_of_an_entry_does_not_count(tmp_path: Path) -> None:
    text = json.dumps({"version": _CURRENT})
    for lines in (
        [_long_entry(_BLOCK, text)],
        [_entry(_OLDER), _long_entry(_BLOCK, text)],
        [_long_entry(10, text), _long_entry(_BLOCK)],
    ):
        assert _decision(_transcript(tmp_path, *lines), _EXPLAINED) == Decision.DENY


@pytest.mark.parametrize("blocks", [1, 2])
@pytest.mark.parametrize("cut", [1, 10, 19])
def test_a_stamp_on_the_edge_of_a_block_is_found(tmp_path: Path, blocks: int, cut: int) -> None:
    """The edge lies ``cut`` bytes into the stamp."""
    stamp = f'"version": "{_CURRENT}"'
    behind = stamp[cut:] + "}\n"
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        '{"type": "user", ' + stamp + "}\n" + "x" * (blocks * _BLOCK - len(behind)),
        encoding="utf-8",
    )
    assert module._session_claude_code_version(str(transcript)) == _CURRENT


def test_a_transcript_that_is_empty_or_missing_names_no_version(tmp_path: Path) -> None:
    assert module._session_claude_code_version(str(_transcript(tmp_path))) is None
    assert module._session_claude_code_version(str(tmp_path / "missing.jsonl")) is None
