"""GitHub #948: the Stop payload's ``last_assistant_message`` is read before the transcript.

Claude Code writes the final assistant line to the transcript seconds after the Stop
hook fires, later than the handler's bounded poll, so an explained stop was denied
with R-STOP-NO-REASON. The payload already carries that message, so it is the
authority for the current turn; the transcript is read only when the payload has no
such field (or an empty one).
"""

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.stop import auto_continue_stop as module
from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import AutoContinueStopHandler

#: Claude Code stamps each transcript entry with the version that wrote it.
_CURRENT = "2.1.353"
#: Before this, a Stop payload could carry an EARLIER turn's reply (Plan 00474 review).
_BEFORE_FIX = "2.1.338"


def _line(role: str, text: str, version: str = _CURRENT) -> str:
    return json.dumps(
        {
            "type": role,
            "version": version,
            "message": {"role": role, "content": [{"type": "text", "text": text}]},
        }
    )


def _transcript(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "transcript.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _stop(transcript: Path | None, message: str | None) -> dict[str, Any]:
    hook_input: dict[str, Any] = {"hook_event_name": "Stop", "stop_hook_active": False}
    if transcript is not None:
        hook_input["transcript_path"] = str(transcript)
    if message is not None:
        hook_input["last_assistant_message"] = message
    return hook_input


@pytest.fixture
def no_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    """The payload route never waits: a sleep means the transcript poll ran."""

    def refuse(_seconds: float) -> None:
        raise AssertionError("the transcript poll ran although the payload carried the message")

    monkeypatch.setattr(module.time, "sleep", refuse)


@pytest.fixture
def instant_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)


def test_a_late_transcript_line_still_sees_the_payload_explanation(
    tmp_path: Path, no_poll: None
) -> None:
    """The transcript ends at the user's prompt: the final line has not landed yet."""
    transcript = _transcript(tmp_path, _line("user", "[tick:job:issue-sdlc] run the loop"))
    result = AutoContinueStopHandler().handle(
        _stop(transcript, "STOPPING BECAUSE: work in flight, nothing to start.")
    )
    assert result.decision == Decision.ALLOW


def test_without_a_transcript_the_client_version_is_unknown_so_the_payload_is_not_trusted(
    instant_poll: None,
) -> None:
    result = AutoContinueStopHandler().handle(_stop(None, "STOPPING BECAUSE: all done."))
    assert result.decision == Decision.DENY


def test_before_the_fix_a_payload_explanation_is_not_trusted(
    tmp_path: Path, instant_poll: None
) -> None:
    """An older client may hand the previous turn's reply: the transcript decides."""
    transcript = _transcript(
        tmp_path,
        _line("user", "go", _BEFORE_FIX),
        _line("assistant", "Done.", _BEFORE_FIX),
    )
    result = AutoContinueStopHandler().handle(
        _stop(transcript, "STOPPING BECAUSE: an earlier turn's reason.")
    )
    assert result.decision == Decision.DENY


def test_before_the_fix_the_transcript_explanation_still_allows(
    tmp_path: Path, instant_poll: None
) -> None:
    transcript = _transcript(
        tmp_path,
        _line("user", "go", _BEFORE_FIX),
        _line("assistant", "STOPPING BECAUSE: done.", _BEFORE_FIX),
    )
    result = AutoContinueStopHandler().handle(_stop(transcript, "Something else entirely."))
    assert result.decision == Decision.ALLOW


def test_an_unstamped_transcript_counts_as_an_older_client(
    tmp_path: Path, instant_poll: None
) -> None:
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}) + "\n",
        encoding="utf-8",
    )
    result = AutoContinueStopHandler().handle(_stop(transcript, "STOPPING BECAUSE: done."))
    assert result.decision == Decision.DENY


def test_a_payload_without_a_reason_is_denied_even_over_a_stale_prefixed_tail(
    tmp_path: Path, no_poll: None
) -> None:
    """The payload is the current turn: an older explained line cannot excuse it."""
    transcript = _transcript(
        tmp_path,
        _line("user", "go"),
        _line("assistant", "STOPPING BECAUSE: an earlier turn's reason."),
    )
    result = AutoContinueStopHandler().handle(_stop(transcript, "I made the change."))
    assert result.decision == Decision.DENY
    assert result.rule == module.RuleID.STOP_NO_REASON


def test_no_reason_in_either_place_is_denied(tmp_path: Path, instant_poll: None) -> None:
    transcript = _transcript(tmp_path, _line("user", "go"), _line("assistant", "Done."))
    result = AutoContinueStopHandler().handle(_stop(transcript, None))
    assert result.decision == Decision.DENY
    assert result.rule == module.RuleID.STOP_NO_REASON


def test_the_transcript_tail_is_read_once_per_stop(
    tmp_path: Path, no_poll: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop that reaches the confirmation branch still reads the version tail once."""
    transcript = _transcript(tmp_path, _line("user", "go"))
    reads: list[object] = []
    real = module._session_claude_code_version

    def counting(path: object) -> str | None:
        reads.append(path)
        return real(path)

    monkeypatch.setattr(module, "_session_claude_code_version", counting)
    result = AutoContinueStopHandler().handle(_stop(transcript, "I made the change."))
    assert result.decision == Decision.DENY
    assert len(reads) == 1


@pytest.mark.parametrize("payload", [None, "", "   \n\t "])
def test_without_a_payload_message_the_transcript_is_read(
    tmp_path: Path, instant_poll: None, payload: str | None
) -> None:
    transcript = _transcript(
        tmp_path, _line("user", "go"), _line("assistant", "STOPPING BECAUSE: done.")
    )
    result = AutoContinueStopHandler().handle(_stop(transcript, payload))
    assert result.decision == Decision.ALLOW


def test_a_rhetorical_question_in_the_payload_is_still_hard_blocked(
    tmp_path: Path, no_poll: None
) -> None:
    transcript = _transcript(tmp_path, _line("user", "go"))
    result = AutoContinueStopHandler().handle(
        _stop(transcript, "STOPPING BECAUSE: slice 1 done. Would you like me to continue?")
    )
    assert result.decision == Decision.DENY
    assert result.rule == module.RuleID.STOP_TAUTOLOGICAL_QUESTION


def test_a_prefix_on_a_later_line_of_the_payload_counts(tmp_path: Path, no_poll: None) -> None:
    transcript = _transcript(tmp_path, _line("user", "go"))
    result = AutoContinueStopHandler().handle(
        _stop(transcript, "Checked CI.\n\nSTOPPING BECAUSE: waiting on CI.")
    )
    assert result.decision == Decision.ALLOW
