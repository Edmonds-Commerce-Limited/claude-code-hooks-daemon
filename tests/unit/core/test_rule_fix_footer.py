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

from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.skill_commands import CliCommand
from claude_code_hooks_daemon.core.chain import (
    COLLECT_ALL_DENY_EXCERPT_CHARS,
    COLLECT_ALL_MAX_EXTRA_DENIES,
    HandlerChain,
    merge_violations,
)
from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.router import inject_config_key_footer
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
    def test_verbose_is_the_body_without_a_pointer_to_itself(self) -> None:
        """explain-rule prints verbose(); the chain adds the footer to denials."""
        message = RuleFormatter().verbose(_RULE)
        assert _RULE.verbose in message
        assert _pointer("R-FOOTER-TEST") not in message

    def test_split_returns_body_and_footer(self) -> None:
        formatter = RuleFormatter()
        whole = formatter.with_fix_footer("Body text.", _RULE)
        body, footer = formatter.split_fix_footer(whole)
        assert body == "Body text."
        assert footer.startswith("\n\nFix: Do the safe thing instead")
        assert footer.endswith(_pointer("R-FOOTER-TEST"))

    def test_split_of_a_reason_without_a_footer_has_an_empty_footer(self) -> None:
        reason = "Body.\n\nFix: words a handler wrote itself, not the footer."
        assert RuleFormatter().split_fix_footer(reason) == (reason, "")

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
        super().__init__(HandlerID.SED_BLOCKER, priority=Priority.DEFAULT, terminal=True)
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

    def test_a_first_fire_message_gets_the_footer_once(self) -> None:
        reason = _reason(HookResult.deny(reason=RuleFormatter().verbose(_RULE)), [_RULE])
        assert reason.count(_pointer("R-FOOTER-TEST")) == 1

    def test_the_footer_ends_a_message_the_handler_extended(self) -> None:
        """absolute_path / daemon_location_guard add text after verbose()."""
        extended = RuleFormatter().verbose(_RULE) + "\n\nCOMMAND: cd somewhere"
        reason = _reason(HookResult.deny(reason=extended), [_RULE])
        assert reason.rstrip().endswith(_pointer("R-FOOTER-TEST"))
        assert reason.index("COMMAND: cd somewhere") < reason.index("Fix: ")

    def test_a_multi_rule_deny_is_resolved_by_its_headline(self) -> None:
        """No rule= but a BLOCKED [ID] headline the handler declares: footer of that rule."""
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="OTHER-FIX", verbose="v")
        headline = RuleFormatter().headline(other) + "\n\nWhy it was blocked."
        reason = _reason(HookResult.deny(reason=headline), [_RULE, other])
        assert reason.rstrip().endswith(_pointer("R-OTHER"))
        assert "Fix: OTHER-FIX" in reason

    def test_a_headline_quoted_later_in_the_message_is_not_the_rule(self) -> None:
        """Only the reason's FIRST line is a headline; quoted command text is not."""
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="OTHER-FIX", verbose="v")
        reason = "Custom words.\n\nCOMMAND: echo 'BLOCKED [R-OTHER]: b'"
        result = _reason(HookResult.deny(reason=reason), [_RULE, other])
        assert "explain-rule" not in result

    def test_a_headline_naming_an_undeclared_rule_resolves_nothing(self) -> None:
        stranger = Rule(rule_id="R-STRANGER", blocked="b", why="w", fix="f", verbose="v")
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="f", verbose="v")
        reason = _reason(HookResult.deny(reason=RuleFormatter().headline(stranger)), [_RULE, other])
        assert "explain-rule" not in reason

    def test_a_deny_with_no_resolvable_rule_is_unchanged(self) -> None:
        other = Rule(rule_id="R-OTHER", blocked="b", why="w", fix="f", verbose="v")
        reason = _reason(HookResult.deny(reason="Plain."), [_RULE, other])
        assert "explain-rule" not in reason

    def test_an_allow_is_never_given_a_footer(self) -> None:
        result = HookResult(decision=Decision.ALLOW, reason="fine", context=["note"])
        reason = _reason(result, [_RULE])
        assert "explain-rule" not in reason


class TestCollectAllKeepsEachFooter:
    """merge_violations cuts a secondary deny at COLLECT_ALL_DENY_EXCERPT_CHARS."""

    def test_a_cut_secondary_deny_keeps_its_footer(self) -> None:
        long_reason = RuleFormatter().with_fix_footer(
            "x" * (COLLECT_ALL_DENY_EXCERPT_CHARS * 2), _RULE
        )
        lead = HookResult.deny(reason="Lead.")
        second = HookResult(decision=Decision.DENY, reason=long_reason, rule=_RULE.rule_id)
        merged = merge_violations("Lead.", [("lead", lead), ("second", second)], [])
        assert "truncated" in merged
        assert merged.rstrip().endswith(_pointer("R-FOOTER-TEST"))
        assert "Fix: Do the safe thing instead" in merged

    def test_a_deny_past_the_shown_limit_is_named_with_its_rule(self) -> None:
        lead = HookResult.deny(reason="Lead.")
        extra = [
            (f"h{index}", HookResult(decision=Decision.DENY, reason="r", rule=f"R-EXTRA-{index}"))
            for index in range(COLLECT_ALL_MAX_EXTRA_DENIES + 1)
        ]
        merged = merge_violations("Lead.", [("lead", lead), *extra], [])
        overflow = f"R-EXTRA-{COLLECT_ALL_MAX_EXTRA_DENIES}"
        assert f"h{COLLECT_ALL_MAX_EXTRA_DENIES} [{overflow}]" in merged


class TestTheDisableLineFollowsTheFooter:
    """The router's `To disable:` line is the only text after the Fix footer."""

    def test_footer_then_disable_line(self) -> None:
        handler = _Handler(HookResult.deny(reason="Custom words."), [_RULE])
        chain = HandlerChain()
        chain.add(handler)
        result = chain.execute({"tool_name": "Bash"}).result
        inject_config_key_footer(result, "pre_tool_use", handler)
        reason = result.reason or ""
        body, disable = reason.rsplit("\n\nTo disable:", 1)
        assert body.endswith(_pointer("R-FOOTER-TEST"))
        assert "\n" not in disable.strip()
