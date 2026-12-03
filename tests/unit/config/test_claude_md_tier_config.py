"""``claude_md.rules_format`` and ``claude_md.hot_rules`` (Plan 00644)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import ClaudeMdConfig, Config, HotRulesConfig
from claude_code_hooks_daemon.constants.claude_md_format import (
    DEFAULT_MAX_BLOCK_TOKENS,
    ClaudeMdRulesFormat,
)
from claude_code_hooks_daemon.constants.claude_md_hot_rules import HOT_RULE_IDS
from claude_code_hooks_daemon.constants.rule_ids import RuleID


class TestRulesFormat:
    def test_defaults_to_tiered(self) -> None:
        assert Config().claude_md.rules_format == ClaudeMdRulesFormat.TIERED

    @pytest.mark.parametrize("value", ["tiered", "list", "table"])
    def test_accepts_each_format(self, value: str) -> None:
        assert ClaudeMdConfig.model_validate({"rules_format": value}).rules_format == value

    def test_rejects_an_unknown_format(self) -> None:
        with pytest.raises(ValidationError):
            ClaudeMdConfig.model_validate({"rules_format": "prose"})


class TestMaxBlockTokens:
    def test_defaults_to_the_shipped_budget(self) -> None:
        assert Config().claude_md.max_block_tokens == DEFAULT_MAX_BLOCK_TOKENS == 5000

    def test_accepts_a_project_budget(self) -> None:
        config = ClaudeMdConfig.model_validate({"max_block_tokens": 12000})
        assert config.max_block_tokens == 12000

    @pytest.mark.parametrize("value", [0, -1])
    def test_rejects_a_budget_below_one(self, value: int) -> None:
        with pytest.raises(ValidationError):
            ClaudeMdConfig.model_validate({"max_block_tokens": value})


class TestHotRules:
    def test_default_is_the_shipped_list(self) -> None:
        assert Config().claude_md.hot_rules.effective_ids() == HOT_RULE_IDS

    def test_add_appends_and_remove_drops(self) -> None:
        hot = HotRulesConfig.model_validate(
            {"add": [RuleID.GIT_RESET_HARD], "remove": [HOT_RULE_IDS[0]]}
        )
        ids = hot.effective_ids()
        assert ids[-1] == RuleID.GIT_RESET_HARD
        assert HOT_RULE_IDS[0] not in ids
        assert ids[:-1] == HOT_RULE_IDS[1:]

    def test_adding_an_already_hot_rule_does_not_duplicate_it(self) -> None:
        hot = HotRulesConfig.model_validate({"add": [HOT_RULE_IDS[0]]})
        assert hot.effective_ids() == HOT_RULE_IDS

    def test_a_malformed_id_is_a_config_error(self) -> None:
        with pytest.raises(ValidationError):
            HotRulesConfig.model_validate({"add": ["git-reset-hard"]})

    def test_an_id_in_both_add_and_remove_is_a_config_error(self) -> None:
        with pytest.raises(ValidationError):
            HotRulesConfig.model_validate(
                {"add": [RuleID.GIT_RESET_HARD], "remove": [RuleID.GIT_RESET_HARD]}
            )

    def test_unknown_keys_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            HotRulesConfig.model_validate({"promote": []})
