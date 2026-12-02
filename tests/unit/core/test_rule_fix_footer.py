"""Every block message carries its rule's Fix and the explain-rule pointer (Plan 00644).

The tiered CLAUDE.md block keeps a cold rule's Fix out of the always-loaded
context, so the deny itself must deliver it: the first-fire message, a
hand-written reason filed under a rule, and a reason a single-rule handler
returns are all given ``Fix: <fix> Full detail: <wrapper> explain-rule <ID>``,
once, by the chain. A reason that already names the pointer (the repeat-fire
terse form) is left as it is.
"""

from __future__ import annotations

from typing import Any

from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.skill_commands import CliCommand
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs

_RULE = Rule(
    rule_id="R-FOOTER-TEST",
    blocked="`thing`",
    why="it breaks",
    fix="Do the safe thing instead",
    verbose="Teaching text that does not repeat the remedy.",
)


def _pointer(rule_id: str) -> str:
    return f"{daemon_cli_command_for_docs(CliCommand.EXPLAIN_RULE)} {rule_id}"


class TestFormatter:
    def test_verbose_carries_fix_and_pointer(self) -> None:
        message = RuleFormatter().verbose(_RULE)
        assert "Fix: Do the safe thing instead" in message
        assert _pointer("R-FOOTER-TEST") in message
        assert message.index(_RULE.verbose) < message.index("Fix: ")

    def test_footer_is_appended_once(self) -> None:
        formatter = RuleFormatter()
        once = formatter.with_fix_footer("Hand-written reason.", _RULE)
        assert once.startswith("Hand-written reason.")
        assert once.count(_pointer("R-FOOTER-TEST")) == 1
        assert formatter.with_fix_footer(once, _RULE) == once

    def test_terse_is_left_alone(self) -> None:
        formatter = RuleFormatter()
        terse = formatter.terse(_RULE)
        assert formatter.with_fix_footer(terse, _RULE) == terse


class _Handler(Handler):
    def __init__(self, result: HookResult, rules: list[Rule]) -> None:
        super().__init__(name="footer-test", priority=Priority.DEFAULT, terminal=True)
        self._result = result
        self._rules = rules

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return True

    def handle(self, hook_input: dict[str, Any]) -> HookResult:
        return self._result

    def get_rules(self) -> list[Rule]:
        return self._rules

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[Any]:
        return []


def _reason(result: HookResult, rules: list[Rule]) -> str:
    chain = HandlerChain()
    chain.add(_Handler(result, rules))
    return chain.execute({"tool_name": "Bash"}).result.reason or ""


class TestChainAddsTheFooter:
    def test_a_hand_written_deny_of_a_single_rule_handler_gets_the_footer(self) -> None:
        reason = _reason(HookResult.deny(reason="Custom words."), [_RULE])
        assert "Fix: Do the safe thing instead" in reason
        assert reason.count(_pointer("R-FOOTER-TEST")) == 1

    def test_a_deny_naming_its_rule_gets_that_rules_footer(self) -> None:
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="OTHER-FIX", verbose="v")
        result = HookResult(decision=Decision.DENY, reason="Custom.", rule="R-OTHER")
        reason = _reason(result, [_RULE, other])
        assert "Fix: OTHER-FIX" in reason
        assert "Do the safe thing instead" not in reason

    def test_a_first_fire_message_is_not_given_a_second_footer(self) -> None:
        reason = _reason(HookResult.deny(reason=RuleFormatter().verbose(_RULE)), [_RULE])
        assert reason.count(_pointer("R-FOOTER-TEST")) == 1

    def test_a_deny_with_no_resolvable_rule_is_unchanged(self) -> None:
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="f", verbose="v")
        reason = _reason(HookResult.deny(reason="Plain."), [_RULE, other])
        assert "explain-rule" not in reason

    def test_an_allow_is_never_given_a_footer(self) -> None:
        result = HookResult(decision=Decision.ALLOW, reason="fine", context=["note"])
        reason = _reason(result, [_RULE])
        assert "explain-rule" not in reason
