"""A reviewer's verdict is recorded, or the reason it was not is named (GitHub #903).

Claude Code writes one assistant message as one transcript record for each of its content
blocks, all with the same message id. The recorder compares the whole message with the reply.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    STOP_IGNORED,
    STOP_RECORDED,
    FailureRecord,
    RejectRefusedError,
    RejectRequest,
    RejectStore,
    read_review_transcript,
    record_review_stop,
)
from tests.unit.core.test_branch_reject import NOW, _issue, config, repo
from tests.unit.core.test_branch_reject_decider import _approve, _route
from tests.unit.core.test_branch_reject_recorder import (
    NO_LOOKUPS,
    OPUS,
    _admit,
    _record,
    _reply,
    _request,
    _stop,
    _transcript_records,
    _verdict_files,
    _write_transcript,
    store,
)

__all__ = ["config", "repo", "store"]


def _part(message_id: str, block: dict[str, Any]) -> dict[str, Any]:
    """One content block of an assistant message, as its own record."""
    return _record(
        "assistant",
        message={"id": message_id, "role": "assistant", "model": OPUS, "content": [block]},
    )


def _text(message_id: str, text: str) -> dict[str, Any]:
    return _part(message_id, {"type": "text", "text": text})


def _call(message_id: str, name: str) -> dict[str, Any]:
    return _part(message_id, {"type": "tool_use", "id": "t9", "name": name, "input": {}})


def _result() -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": "t9", "content": "ok"}
    return _record("user", message={"role": "user", "content": [block]})


def _judge(
    tmp_path: Path, store: RejectStore, prompt: str, ending: list[dict[str, Any]], reply: str
) -> str:
    """The outcome of a stop with ``reply`` whose transcript ends in ``ending``."""
    records = [*_transcript_records(prompt, "")[:-1], *ending]
    facts = read_review_transcript(_write_transcript(tmp_path / "t.jsonl", records))
    return record_review_stop(store, _stop(reply), facts, now=NOW, lookups=NO_LOOKUPS)


@pytest.fixture
def review(store: RejectStore) -> tuple[RejectRequest, str]:
    request, prompt = _request(store)
    _admit(store, prompt)
    return request, prompt


Review = tuple[RejectRequest, str]


class TestAMessageInSeveralRecords:
    @pytest.mark.parametrize("joint", ["\n", "\n\n"])
    def test_its_text_blocks_are_one_reply(
        self, tmp_path: Path, store: RejectStore, review: Review, joint: str
    ) -> None:
        request, prompt = review
        block = _reply(request)
        ending = [
            _part("m9", {"type": "thinking", "thinking": "..."}),
            _text("m9", "I read it all."),
            _text("m9", block),
        ]
        outcome = _judge(tmp_path, store, prompt, ending, f"I read it all.{joint}{block}")
        assert outcome == STOP_RECORDED
        assert len(_verdict_files(store)) == 1

    def test_whitespace_at_the_end_is_no_difference(
        self, tmp_path: Path, store: RejectStore, review: Review
    ) -> None:
        request, prompt = review
        reply = _reply(request)
        outcome = _judge(tmp_path, store, prompt, [_text("m9", reply)], f"{reply}\n")
        assert outcome == STOP_RECORDED

    def test_text_of_an_earlier_message_is_not_part_of_it(
        self, tmp_path: Path, store: RejectStore, review: Review
    ) -> None:
        request, prompt = review
        reply = _reply(request)
        ending = [_text("m8", reply), _text("m9", "Done.")]
        assert _judge(tmp_path, store, prompt, ending, reply) == STOP_IGNORED
        assert _verdict_files(store) == []

    def test_a_reply_that_differs_is_not_recorded(
        self, tmp_path: Path, store: RejectStore, review: Review
    ) -> None:
        request, prompt = review
        ending = [_text("m9", _reply(request))]
        other = _reply(request).replace("scratch work", "other work")
        assert _judge(tmp_path, store, prompt, ending, other) == STOP_IGNORED
        assert _verdict_files(store) == []


class TestTheCauseIsNamed:
    def _said(
        self,
        tmp_path: Path,
        store: RejectStore,
        caplog: pytest.LogCaptureFixture,
        prompt: str,
        ending: list[dict[str, Any]],
        reply: str,
    ) -> str:
        caplog.set_level(logging.WARNING)
        assert _judge(tmp_path, store, prompt, ending, reply) == STOP_IGNORED
        return caplog.text

    def test_a_mismatch_gives_lengths_and_position_never_the_text(
        self,
        tmp_path: Path,
        store: RejectStore,
        review: Review,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _, prompt = review
        said = self._said(tmp_path, store, caplog, prompt, [_text("m9", "alpha beta")], "alpha bXY")
        assert "reply-mismatch" in said
        assert "9 characters" in said
        assert "10 characters" in said
        assert "from character 8" in said
        assert "alpha" not in said

    def test_a_hand_back_call_is_named_by_its_tool(
        self,
        tmp_path: Path,
        store: RejectStore,
        review: Review,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _, prompt = review
        ending = [_text("m9", "Handing back."), _call("m9", "HandBack")]
        said = self._said(tmp_path, store, caplog, prompt, ending, "")
        assert "reply-mismatch" in said
        assert "HandBack" in said

    def test_a_transcript_not_yet_written_to_the_end_is_its_own_cause(
        self,
        tmp_path: Path,
        store: RejectStore,
        review: Review,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        request, prompt = review
        ending = [_text("m8", "Reading."), _call("m8", "Bash"), _result()]
        said = self._said(tmp_path, store, caplog, prompt, ending, _reply(request))
        assert "unfinished-transcript" in said
        assert [failure.reason for failure in store.failures()] == ["unfinished-transcript"]

    def test_an_unparseable_reply(
        self,
        tmp_path: Path,
        store: RejectStore,
        review: Review,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _, prompt = review
        said = self._said(tmp_path, store, caplog, prompt, [_text("m9", "no block")], "no block")
        assert "unparseable-reply" in said

    @pytest.mark.parametrize(
        "old, new",
        [("commit ", "commit private-words "), ("overall ", "overall private-words ")],
        ids=["item", "overall"],
    )
    def test_a_bad_line_of_the_block_is_not_quoted(
        self,
        tmp_path: Path,
        store: RejectStore,
        review: Review,
        caplog: pytest.LogCaptureFixture,
        old: str,
        new: str,
    ) -> None:
        request, prompt = review
        reply = _reply(request).replace(f"\n{old}", f"\n{new}", 1)
        assert "private-words" in reply
        said = self._said(tmp_path, store, caplog, prompt, [_text("m9", reply)], reply)
        assert "unparseable-reply" in said
        assert "private-words" not in said

    def test_a_stop_no_request_identifies_names_the_store(
        self, tmp_path: Path, store: RejectStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        said = self._said(tmp_path, store, caplog, "no prompt of ours", [_text("m9", "x")], "x")
        assert "no request" in said
        assert str(store.root) in said


class TestTheDeleteNamesTheFailure:
    def _failure(self, request: RejectRequest, reason: str) -> FailureRecord:
        return FailureRecord(request.nonce, reason, request.branch, request.tip, NOW)

    def test_the_last_failure_on_the_tip_is_named(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        verdict = _issue(repo, store)
        request = store.read_request(verdict.nonce)
        assert request is not None
        store.withdraw_verdict(verdict.verdict_id)
        store.write_failure(self._failure(request, "reply-mismatch"))
        with pytest.raises(RejectRefusedError, match="no reviewer verdict is on file") as refused:
            _approve(repo, _route(repo, store, config))
        assert "reply-mismatch" in str(refused.value)

    def test_no_failure_no_words(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        with pytest.raises(RejectRefusedError) as refused:
            _approve(repo, _route(repo, store, config))
        assert str(refused.value) == "no reviewer verdict is on file for this tip"
