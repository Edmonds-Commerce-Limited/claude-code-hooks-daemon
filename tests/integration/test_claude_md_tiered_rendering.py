"""The tiered block over the REAL rule set (Plan 00644).

Builds the block from every discovered library handler with nothing promoted,
the upper bound for a client, and checks the three promises the tiered design
makes: every rule ID stays resident, the block stays inside its token budget,
and every rule's Fix is reachable from its first-fire block message.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.claude_md_format import DEFAULT_MAX_BLOCK_TOKENS
from claude_code_hooks_daemon.constants.claude_md_hot_rules import HOT_RULE_IDS
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.skill_commands import CliCommand
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.claude_md_injector import ClaudeMdInjector
from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.core.hook_result import HookResult
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.rule_explain.lookup import discover_handler_rules
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.token_estimate import estimate_tokens


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _project_context() -> None:
    """Handlers that read ProjectContext in ``__init__`` must be constructed, not skipped."""
    if not ProjectContext.is_initialized():
        ProjectContext.initialize(_project_root() / ".claude" / "hooks-daemon.yaml")


class _RealGuidance:
    """One discovered handler's guidance and rules, as the injector reads them."""

    def __init__(self, key: str, claude_md: str | None, rules: tuple[Rule, ...]) -> None:
        self.name = key
        self.config_key = key
        self._claude_md = claude_md
        self._rules = list(rules)

    def get_claude_md(self) -> str | None:
        return self._claude_md

    def get_acceptance_tests(self) -> list[Any]:
        return []

    def get_rules(self) -> list[Rule]:
        return self._rules


def _all_rules() -> list[Rule]:
    return [rule for handler in discover_handler_rules() for rule in handler.rules]


@pytest.fixture(scope="module")
def tiered_block(tmp_path_factory: pytest.TempPathFactory) -> str:
    if not ProjectContext.is_initialized():
        ProjectContext.initialize(_project_root() / ".claude" / "hooks-daemon.yaml")
    discovered = discover_handler_rules()
    assert len(discovered) > 50, "discovery found too few handlers to be the real set"
    handlers = [_RealGuidance(h.config_key, h.claude_md, h.rules) for h in discovered]
    root = tmp_path_factory.mktemp("tiered")
    (root / "CLAUDE.md").write_text("# Project\n")
    ClaudeMdInjector(workspace_root=root, handlers=handlers).inject()
    text = (root / "CLAUDE.md").read_text(encoding="utf-8")
    return text[text.index("<hooksdaemon>") :]


def test_every_rule_id_is_resident(tiered_block: str) -> None:
    missing = sorted(rule.rule_id for rule in _all_rules() if rule.rule_id not in tiered_block)
    assert missing == []


def test_every_shipped_hot_rule_has_its_fix_resident(tiered_block: str) -> None:
    by_id = {rule.rule_id: rule for rule in _all_rules()}
    for rule_id in HOT_RULE_IDS:
        rule = by_id[rule_id]
        assert f"{rule.rule_id}: {rule.blocked} - {rule.fix}" in tiered_block.splitlines()


def test_the_default_render_is_inside_its_token_budget(tiered_block: str) -> None:
    """The shipped ``claude_md.max_block_tokens`` default is what a client with every
    handler enabled and nothing promoted renders inside (design section 9)."""
    estimate = estimate_tokens(tiered_block)
    assert estimate <= DEFAULT_MAX_BLOCK_TOKENS, (
        f"the full-library tiered block is about {estimate} tokens "
        f"({len(tiered_block)} characters), over the {DEFAULT_MAX_BLOCK_TOKENS} budget"
    )


class _Denier(Handler):
    """Denies with ``reason``; declares ``rules``, as a real multi-rule handler would."""

    def __init__(self, reason: str, rules: list[Rule]) -> None:
        super().__init__(HandlerID.SED_BLOCKER, priority=Priority.DEFAULT, terminal=True)
        self._reason = reason
        self._rules = rules

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return True

    def handle(self, hook_input: dict[str, Any]) -> HookResult:
        return HookResult.deny(reason=self._reason)

    def get_rules(self) -> list[Rule]:
        return self._rules

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[Any]:
        return []


def test_every_rules_first_fire_deny_ends_with_its_fix_and_pointer() -> None:
    """Each real rule's first-fire message, denied through the chain by a handler
    declaring ALL of its handler's rules and naming none (resolved by headline)."""
    formatter = RuleFormatter()
    wrapper = daemon_cli_command_for_docs(CliCommand.EXPLAIN_RULE)
    offenders = []
    for handler in discover_handler_rules():
        for rule in handler.rules:
            chain = HandlerChain()
            chain.add(_Denier(formatter.verbose(rule), list(handler.rules)))
            reason = chain.execute({"tool_name": "Bash"}).result.reason or ""
            if not reason.rstrip().endswith(f"{wrapper} {rule.rule_id}") or (
                f"Fix: {rule.fix}" not in reason
            ):
                offenders.append(rule.rule_id)
    assert offenders == []
