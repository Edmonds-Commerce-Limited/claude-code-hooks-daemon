"""A deny's cause reaches verdicts.jsonl as a declared label and a class name only (#999).

A guard that denies on a fail-closed route (it raised, ran out of time, was handed
too much, or could not place a command's words) left no durable cause: logs live
in memory and the only reader is a CLI the same guard can refuse. Each such verdict
now carries ``cause`` (a ``DenyCause`` label, never free text) and ``exc`` (an
exception class name, never its message), so a refused seat can read the reason
with a plain file read while the log stays metadata only.
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

import pytest
from pydantic import ValidationError

import claude_code_hooks_daemon.core.chain as chain_module
from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.constants.tags import HandlerTag
from claude_code_hooks_daemon.core.bounded_dispatch import (
    BoundedDispatcher,
    DispatchSaturated,
    DispatchTimeout,
)
from claude_code_hooks_daemon.core.chain import CHAIN_VERDICT_HANDLER, HandlerChain, HandlerVerdict
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.daemon.verdict_log import build_verdict_lines
from tests.unit.core.test_chain import MockHandler

_PRIVATE_TEXT = "a message naming /some/private/path"
_SAFETY = [HandlerTag.SAFETY, HandlerTag.BLOCKING]
#: Typed ``Any`` so the free-text cases reach the runtime checks they exercise.
_FREE_TEXT: Any = "free text"


def _lines(verdicts: list[HandlerVerdict]) -> list[dict[str, Any]]:
    return build_verdict_lines(
        decisions=verdicts,
        hook_input={"tool_name": "Bash"},
        event="PreToolUse",
        tool_name="Bash",
        session_id="s1",
    )


class TestTheCauseIsADeclaredLabel:
    def test_every_label_is_kebab_case(self) -> None:
        assert all(re.fullmatch(r"[a-z]+(?:-[a-z]+)*", cause.value) for cause in DenyCause)

    def test_a_verdict_refuses_free_text_as_its_cause(self) -> None:
        with pytest.raises(TypeError, match="DenyCause"):
            HandlerVerdict(handler="h", decision=Decision.DENY, terminal=True, cause=_FREE_TEXT)

    @pytest.mark.parametrize("exc", ["ValueError: /x", "a b", "", "1Error", "x" * 200])
    def test_a_verdict_refuses_anything_but_a_class_name_as_exc(self, exc: str) -> None:
        with pytest.raises(ValueError, match="class name"):
            HandlerVerdict(handler="h", decision=Decision.DENY, terminal=True, exc=exc)

    def test_a_result_refuses_free_text_as_its_cause(self) -> None:
        with pytest.raises(ValidationError):
            HookResult.model_validate({"decision": "deny", "reason": "r", "cause": _FREE_TEXT})

    def test_the_cause_never_reaches_the_hook_response(self) -> None:
        result = HookResult(decision=Decision.DENY, reason="r", cause=DenyCause.HANDLER_EXCEPTION)
        assert "handler-exception" not in json.dumps(result.to_json("PreToolUse"))


class TestACrashedGuardRecordsItsCause:
    @pytest.mark.parametrize("strict", [False, True])
    def test_the_verdict_names_the_cause_and_the_class_only(self, strict: bool) -> None:
        chain = HandlerChain()
        chain.add(
            MockHandler(
                "guard",
                priority=10,
                terminal=True,
                raise_exception=ValueError(_PRIVATE_TEXT),
                tags=_SAFETY,
            )
        )
        outcome = chain.execute({"tool_name": "Bash"}, strict_mode=strict)
        assert outcome.result.decision == Decision.DENY
        [verdict] = outcome.decisions
        assert verdict.decision == Decision.DENY
        assert verdict.cause is DenyCause.HANDLER_EXCEPTION
        assert verdict.exc == "ValueError"
        [line] = _lines(outcome.decisions)
        assert line["cause"] == "handler-exception"
        assert line["exc"] == "ValueError"
        assert _PRIVATE_TEXT not in json.dumps(line)

    def test_a_fail_open_crash_still_records_no_verdict(self) -> None:
        chain = HandlerChain()
        chain.add(MockHandler("advisor", priority=10, raise_exception=ValueError("x")))
        assert chain.execute({"tool_name": "Bash"}, strict_mode=False).decisions == []


class _GivesUp:
    """A dispatcher that returns ``outcome`` without running the chain at all."""

    def __init__(self, outcome: object) -> None:
        self.outcome = outcome

    def run(self, fn: Any, *, timeout: float, label: str, capacity_exempt: bool = False) -> Any:
        return self.outcome


def _guarded_chain() -> HandlerChain:
    chain = HandlerChain()
    chain.add(MockHandler("guard", priority=10, terminal=True, tags=_SAFETY))
    return chain


class TestAChainLevelDenyRecordsItsCause:
    """The chain denies with no handler judging: one verdict under the chain's name."""

    @pytest.mark.parametrize("outcome", [DispatchTimeout(waited=0.0), DispatchSaturated()])
    def test_a_dispatch_that_never_returned(self, outcome: object) -> None:
        executed = _guarded_chain().execute(
            {"tool_name": "Bash"},
            deadline_seconds=5.0,
            dispatcher=cast("BoundedDispatcher[object]", _GivesUp(outcome)),
        )
        assert executed.result.decision == Decision.DENY
        [verdict] = executed.decisions
        assert (verdict.handler, verdict.decision) == (CHAIN_VERDICT_HANDLER, Decision.DENY)
        assert verdict.cause is DenyCause.NOT_JUDGED_IN_TIME
        assert verdict.exc is None

    def test_an_input_size_that_could_not_be_measured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(hook_input: dict[str, Any]) -> int:
            raise RuntimeError(_PRIVATE_TEXT)

        monkeypatch.setattr(chain_module, "_safety_payload_size", _boom)
        executed = _guarded_chain().execute({"tool_name": "Bash"}, max_safety_input_bytes=50)
        assert executed.result.decision == Decision.DENY
        [verdict] = executed.decisions
        assert verdict.handler == CHAIN_VERDICT_HANDLER
        assert verdict.cause is DenyCause.INPUT_SIZE_UNMEASURED
        assert verdict.exc == "RuntimeError"
        assert _PRIVATE_TEXT not in json.dumps(_lines(executed.decisions))


class TestAHandlerDeclaresItsOwnCause:
    def test_the_declared_cause_reaches_the_verdict_line(self) -> None:
        declared = HookResult(
            decision=Decision.DENY, reason="r", cause=DenyCause.WORD_PLACEMENT_UNRESOLVED
        )
        chain = HandlerChain()
        chain.add(MockHandler("guard", priority=10, terminal=True, result=declared))
        [line] = _lines(chain.execute({"tool_name": "Bash"}).decisions)
        assert line["cause"] == "word-placement-unresolved"
        assert line["exc"] is None

    def test_an_ordinary_deny_has_null_cause_and_exc(self) -> None:
        chain = HandlerChain()
        chain.add(MockHandler("guard", priority=10, terminal=True, result=HookResult.deny("r")))
        [line] = _lines(chain.execute({"tool_name": "Bash"}).decisions)
        assert line["cause"] is None
        assert line["exc"] is None
