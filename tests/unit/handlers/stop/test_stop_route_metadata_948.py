"""GitHub #948: stop-events.jsonl says which route judged a stop, and why.

A stop whose text began with the prefix was denied as R-STOP-NO-REASON, and the log
could not say whether the payload's ``last_assistant_message`` was missing, was
present but untrusted (so the transcript route judged, and its bounded poll gave
up on a very large transcript), or was trusted and lacked the prefix in the shape
the check reads. Each line now carries that as metadata, never the message text:

- ``payload_present``: the payload carried a non-empty message;
- ``client_version``: the version stamp read from the transcript tail (omitted
  when none was found);
- ``route``: ``payload`` when the payload was trusted, else ``transcript``;
- ``payload_prefix_line``: some line of the payload starts with the prefix, which
  is what the check accepts;
- ``payload_prefix_anywhere``: the prefix appears anywhere in it, which tells a
  formatting mismatch (bold, a quote marker) apart from a missing prefix.

The two ``payload_prefix_*`` keys are omitted when there is no payload message.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import AutoContinueStopHandler

_PREFIX = "STOPPING BECAUSE:"


def _transcript(tmp_path: Path, version: str | None) -> str:
    path = tmp_path / "transcript.jsonl"
    entry: dict[str, Any] = {"type": "assistant", "message": {"content": []}}
    if version is not None:
        entry["version"] = version
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return str(path)


def _record(tmp_path: Path, hook_input: dict[str, Any]) -> dict[str, Any]:
    handler = AutoContinueStopHandler()
    with patch(
        "claude_code_hooks_daemon.handlers.stop.auto_continue_stop."
        "ProjectContext.daemon_untracked_dir",
        return_value=tmp_path,
    ):
        handler._log_stop_event(hook_input, Decision.DENY, "reason")
    [line] = (tmp_path / "stop-events.jsonl").read_text(encoding="utf-8").splitlines()
    record: dict[str, Any] = json.loads(line)
    return record


class TestTheRoute:
    def test_a_trusted_payload_is_the_payload_route(self, tmp_path: Path) -> None:
        record = _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, "2.1.353"),
                "last_assistant_message": f"{_PREFIX} done.",
            },
        )
        assert record["payload_present"] is True
        assert record["client_version"] == "2.1.353"
        assert record["route"] == "payload"
        assert record["payload_prefix_line"] is True
        assert record["payload_prefix_anywhere"] is True

    def test_a_payload_from_an_old_client_is_the_transcript_route(self, tmp_path: Path) -> None:
        record = _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, "2.1.300"),
                "last_assistant_message": f"{_PREFIX} done.",
            },
        )
        assert record["payload_present"] is True
        assert record["route"] == "transcript"

    def test_no_version_stamp_is_the_transcript_route_and_omits_the_version(
        self, tmp_path: Path
    ) -> None:
        record = _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, None),
                "last_assistant_message": f"{_PREFIX} done.",
            },
        )
        assert record["route"] == "transcript"
        assert "client_version" not in record

    def test_the_route_is_the_judges_own_decision(self, tmp_path: Path) -> None:
        # One source of truth: the log must name the route _payload_message chose,
        # never a re-derivation that could drift from it.
        hook_input = {
            "transcript_path": _transcript(tmp_path, "2.1.353"),
            "last_assistant_message": f"{_PREFIX} done.",
        }
        target = "claude_code_hooks_daemon.handlers.stop.auto_continue_stop._payload_message"
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        with patch(target, return_value=None):
            assert _record(tmp_path / "a", hook_input)["route"] == "transcript"
        old = {**hook_input, "transcript_path": _transcript(tmp_path, "2.1.300")}
        with patch(target, return_value=f"{_PREFIX} done."):
            assert _record(tmp_path / "b", old)["route"] == "payload"

    def test_no_payload_message(self, tmp_path: Path) -> None:
        record = _record(tmp_path, {"transcript_path": _transcript(tmp_path, "2.1.353")})
        assert record["payload_present"] is False
        assert record["route"] == "transcript"
        assert "payload_prefix_line" not in record
        assert "payload_prefix_anywhere" not in record


class TestThePrefixShape:
    def test_a_bold_prefix_is_anywhere_but_not_on_a_line_start(self, tmp_path: Path) -> None:
        record = _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, "2.1.353"),
                "last_assistant_message": f"**{_PREFIX}** done.",
            },
        )
        assert record["payload_prefix_line"] is False
        assert record["payload_prefix_anywhere"] is True

    def test_no_prefix_at_all(self, tmp_path: Path) -> None:
        record = _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, "2.1.353"),
                "last_assistant_message": "All done.",
            },
        )
        assert record["payload_prefix_line"] is False
        assert record["payload_prefix_anywhere"] is False


class TestNoMessageContentIsLogged:
    def test_the_message_text_never_reaches_the_log(self, tmp_path: Path) -> None:
        secretish = "a distinctive phrase that must not be logged"
        _record(
            tmp_path,
            {
                "transcript_path": _transcript(tmp_path, "2.1.353"),
                "last_assistant_message": f"{_PREFIX} {secretish}",
            },
        )
        assert secretish not in (tmp_path / "stop-events.jsonl").read_text(encoding="utf-8")
