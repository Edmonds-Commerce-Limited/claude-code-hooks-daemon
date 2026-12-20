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
from typing import Any

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.constants.tags import HandlerTag
from claude_code_hooks_daemon.core.chain import HandlerChain, HandlerVerdict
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
