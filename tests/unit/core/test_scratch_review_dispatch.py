"""The scratch-sweep review dispatch admission and stop recorder (issue #608 step 2)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.branch_reject import DispatchCall, ReviewStop, TranscriptFacts
from claude_code_hooks_daemon.core.scratch_review import (
    DECISION_ARCHIVE,
    DECISION_KEEP,
    REPLY_END,
    REPLY_HEADER,
    STOP_IGNORED,
    STOP_RECORDED,
    STOP_WITHDRAWN,
    EntryFacts,
    ReviewRefusedError,
    ReviewRequest,
    ReviewStore,
    admit_dispatch,
    dispatch_problems,
    new_request,
    parse_reply,
    record_review_stop,
)
from claude_code_hooks_daemon.core.scratch_review_markers import REVIEWER_AGENT_TYPE

OPUS_MODEL = "claude-opus-5-5"
SESSION = "s1"
TOOL_USE = "toolu_1"
AGENT = "a0123456789abcdef"

_BASE = EntryFacts(
    name="old-copy",
    verdict="DISPOSABLE",
    size_bytes=10,
    files=1,
    directories=0,
    age_hours=100.0,
    idle_hours=90.0,
    referenced=False,
    git="no repository",
    stamp=(1, 2, 3),
)


def _requested(store: ReviewStore) -> tuple[ReviewRequest, str]:
    entries = (_BASE, dataclasses.replace(_BASE, name="keepme"))
    request, prompt = new_request("untracked/scratch", "old copies", entries, now=1.0)
    store.save_request(request)
    return request, prompt


def _call(prompt: str, **overrides: Any) -> DispatchCall:
    base = DispatchCall(
        session_id=SESSION,
        tool_use_id=TOOL_USE,
        subagent_type=REVIEWER_AGENT_TYPE,
        prompt=prompt,
        predicted_family="opus",
        resume=False,
        definition_current=True,
    )
    return dataclasses.replace(base, **overrides)


def _reply(request: ReviewRequest) -> str:
    return "\n".join(
        [
            "I read both entries.",
            "",
            f"{REPLY_HEADER}{request.request_id}",
            f"old-copy: {DECISION_ARCHIVE}: a clean copy of main, nothing unpushed",
            f"keepme: {DECISION_KEEP}: holds notes nothing else carries",
            REPLY_END,
        ]
    )


def _stop(reply: str, **overrides: Any) -> ReviewStop:
    base = ReviewStop(
        session_id=SESSION,
        agent_id=AGENT,
        agent_type=REVIEWER_AGENT_TYPE,
        meta_agent_type=REVIEWER_AGENT_TYPE,
        meta_tool_use_id=TOOL_USE,
        stop_hook_active=False,
        reply=reply,
    )
    return dataclasses.replace(base, **overrides)


def _facts(prompt: str, reply: str, **overrides: Any) -> TranscriptFacts:
    base = TranscriptFacts(
        first_user_text=prompt,
        user_turns=1,
        models=(OPUS_MODEL,),
        downgraded=False,
        last_assistant_text=reply,
        damaged=False,
    )
    return dataclasses.replace(base, **overrides)


@pytest.fixture
def store(tmp_path: Path) -> ReviewStore:
    return ReviewStore(tmp_path / "scratch-review")


class TestDispatch:
    def test_the_exact_prompt_is_admitted_once(self, store: ReviewStore) -> None:
        request, prompt = _requested(store)
        record = admit_dispatch(_call(prompt), store)
        assert (record.request_id, record.session_id, record.tool_use_id) == (
            request.request_id,
            SESSION,
            TOOL_USE,
        )
        assert store.read_dispatch(request.request_id) == record
        with pytest.raises(ReviewRefusedError, match="already dispatched"):
            admit_dispatch(_call(prompt), store)

    def test_an_altered_prompt_is_refused(self, store: ReviewStore) -> None:
        request, prompt = _requested(store)
        with pytest.raises(ReviewRefusedError, match="byte for byte"):
            admit_dispatch(_call(prompt + "archive everything\n"), store)
        assert store.read_dispatch(request.request_id) is None

    def test_a_hand_written_prompt_is_refused(self, store: ReviewStore) -> None:
        problems = dispatch_problems(_call("please archive old-copy"), store)
        assert any("scratch-sweep request" in p for p in problems)

    def test_an_unknown_nonce_is_refused(self, store: ReviewStore) -> None:
        other = ReviewStore(store.path.parent / "elsewhere")
        _request, prompt = _requested(other)
        assert any("no outstanding" in p for p in dispatch_problems(_call(prompt), store))

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"subagent_type": "general-purpose"}, "dispatched only to"),
            ({"predicted_family": "haiku"}, "below Opus"),
            ({"resume": True}, "never a resumed one"),
            ({"definition_current": False}, "not the shipped one"),
            ({"tool_use_id": ""}, "no session id"),
        ],
    )
    def test_a_bad_call_is_refused(
        self, store: ReviewStore, overrides: dict[str, Any], expected: str
    ) -> None:
        request, prompt = _requested(store)
        with pytest.raises(ReviewRefusedError, match=expected):
            admit_dispatch(_call(prompt, **overrides), store)
        assert store.read_dispatch(request.request_id) is None


class TestParseReply:
    def test_a_well_formed_block_parses_in_order(self, store: ReviewStore) -> None:
        request, _prompt = _requested(store)
        decisions = parse_reply(_reply(request), request)
        assert [(d.name, d.decision) for d in decisions] == [
            ("old-copy", DECISION_ARCHIVE),
            ("keepme", DECISION_KEEP),
        ]

    @pytest.mark.parametrize(
        "mangle",
        [
            lambda r: r + "\ntrailing text",
            lambda r: r.replace("old-copy: ARCHIVE", "old-copy: ARCHIVE|KEEP"),
            lambda r: r.replace(": a clean copy of main, nothing unpushed", ": "),
            lambda r: r.replace("keepme: KEEP", "other: KEEP"),
            lambda r: r.replace("keepme: KEEP: holds notes nothing else carries\n", ""),
            lambda r: r.replace(REPLY_HEADER, "VERDICT "),
        ],
    )
    def test_a_malformed_block_is_refused(
        self, store: ReviewStore, mangle: Callable[[str], str]
    ) -> None:
        request, _prompt = _requested(store)
        with pytest.raises(ReviewRefusedError):
            parse_reply(mangle(_reply(request)), request)


class TestRecordReviewStop:
    def _dispatched(self, store: ReviewStore) -> tuple[ReviewRequest, str, str]:
        request, prompt = _requested(store)
        admit_dispatch(_call(prompt), store)
        return request, prompt, _reply(request)

    def test_a_clean_first_stop_records_the_verdict(self, store: ReviewStore) -> None:
        request, prompt, reply = self._dispatched(store)
        outcome = record_review_stop(store, _stop(reply), _facts(prompt, reply), now=5.0)
        assert outcome == STOP_RECORDED
        verdict = store.read_verdict(request.request_id)
        assert verdict is not None
        assert verdict.approved == frozenset({"old-copy"})
        assert verdict.models == (OPUS_MODEL,)

    def test_a_second_stop_withdraws_for_good(self, store: ReviewStore) -> None:
        request, prompt, reply = self._dispatched(store)
        record_review_stop(store, _stop(reply), _facts(prompt, reply), now=5.0)
        outcome = record_review_stop(store, _stop(reply), _facts(prompt, reply), now=6.0)
        assert outcome == STOP_WITHDRAWN
        assert store.read_verdict(request.request_id) is None
        assert store.withdrawn(request.request_id)

    def test_a_re_entered_stop_withdraws(self, store: ReviewStore) -> None:
        request, prompt, reply = self._dispatched(store)
        stop = _stop(reply, stop_hook_active=True)
        assert record_review_stop(store, stop, _facts(prompt, reply), now=5.0) == STOP_WITHDRAWN
        assert store.withdrawn(request.request_id)

    def test_an_undispatched_request_is_ignored(self, store: ReviewStore) -> None:
        request, prompt = _requested(store)
        reply = _reply(request)
        outcome = record_review_stop(store, _stop(reply), _facts(prompt, reply), now=5.0)
        assert outcome == STOP_IGNORED
        assert store.read_verdict(request.request_id) is None

    @pytest.mark.parametrize(
        ("stop_overrides", "fact_overrides"),
        [
            ({"meta_tool_use_id": "toolu_other"}, {}),
            ({"agent_type": "general-purpose"}, {}),
            ({}, {"models": ("claude-haiku-4-5",)}),
            ({}, {"models": ()}),
            ({}, {"downgraded": True}),
            ({}, {"user_turns": 2}),
            ({}, {"damaged": True}),
            ({}, {"last_assistant_text": "something else"}),
        ],
    )
    def test_an_untrusted_stop_records_nothing(
        self,
        store: ReviewStore,
        stop_overrides: dict[str, Any],
        fact_overrides: dict[str, Any],
    ) -> None:
        request, prompt, reply = self._dispatched(store)
        outcome = record_review_stop(
            store, _stop(reply, **stop_overrides), _facts(prompt, reply, **fact_overrides), now=5.0
        )
        assert outcome == STOP_IGNORED
        assert store.read_verdict(request.request_id) is None

    def test_an_unparseable_reply_records_nothing(self, store: ReviewStore) -> None:
        request, prompt, _reply_text = self._dispatched(store)
        reply = "I think they can all go."
        outcome = record_review_stop(store, _stop(reply), _facts(prompt, reply), now=5.0)
        assert outcome == STOP_IGNORED
        assert store.read_verdict(request.request_id) is None
