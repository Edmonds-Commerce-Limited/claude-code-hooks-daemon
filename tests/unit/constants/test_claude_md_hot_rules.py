"""The shipped hot-rule list names real, distinct rule IDs (Plan 00644)."""

from __future__ import annotations

from claude_code_hooks_daemon.constants.claude_md_hot_rules import HOT_RULE_IDS
from claude_code_hooks_daemon.constants.rule_ids import RuleID


def test_every_shipped_id_is_a_declared_rule_id() -> None:
    declared = {
        value for key, value in vars(RuleID).items() if key.isupper() and isinstance(value, str)
    }
    assert HOT_RULE_IDS
    assert set(HOT_RULE_IDS) <= declared


def test_the_shipped_list_has_no_duplicates() -> None:
    assert len(set(HOT_RULE_IDS)) == len(HOT_RULE_IDS)
