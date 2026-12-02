"""The rule formats ``claude_md.rules_format`` accepts (Plan 00644)."""

from __future__ import annotations

from claude_code_hooks_daemon.constants.claude_md_format import ClaudeMdRulesFormat


def test_the_three_formats_and_their_config_spelling() -> None:
    assert [member.value for member in ClaudeMdRulesFormat] == ["tiered", "list", "table"]
