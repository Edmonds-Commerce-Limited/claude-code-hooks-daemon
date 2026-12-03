"""The tiered CLAUDE.md block (Plan 00644, DESIGN-PROGRESSIVE-DISCLOSURE.md section 6, option R).

Hot rules are resident as ``ID: blocked - fix`` lines; every other enforcing
handler is one ``key: blocked [IDs]`` line; advisories are one line of names.
Each tier is wrapped in an XML section tag, which the markdown formatter leaves
byte-for-byte alone, so no padding, pipe-splitting or width churn is possible.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.claude_md_format import (
    DEFAULT_MAX_BLOCK_TOKENS,
    ClaudeMdRulesFormat,
)
from claude_code_hooks_daemon.constants.claude_md_hot_rules import HOT_RULE_IDS
from claude_code_hooks_daemon.core.claude_md_injector import (
    ClaudeMdInjector,
    handler_names_in_guidance,
)
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.utils.markdown_format import format_markdown_document
from claude_code_hooks_daemon.utils.token_estimate import estimate_tokens


class _Stub:
    def __init__(
        self,
        name: str,
        claude_md: str | None,
        rules: list[Rule] | None = None,
        config_key: str | None = None,
    ) -> None:
        self.name = name
        self.config_key = config_key or name.replace("-", "_")
        self._claude_md = claude_md
        self._rules = rules or []

    def get_claude_md(self) -> str | None:
        return self._claude_md

    def get_rules(self) -> list[Rule]:
        return self._rules


def _rule(rule_id: str, blocked: str = "`thing`", fix: str = "do the other thing") -> Rule:
    return Rule(
        rule_id=rule_id,
        blocked=blocked,
        why=f"WHY-TEXT-{rule_id}",
        fix=fix,
        verbose=f"Teaching for {rule_id}.",
    )


def _render(
    tmp_path: Path,
    handlers: list[_Stub],
    *,
    hot: tuple[str, ...] = (),
    promoted: list[str] | None = None,
    rules_format: ClaudeMdRulesFormat | None = None,
) -> str:
    claude_md = tmp_path / "CLAUDE.md"
    claude_md.write_text("# Project\n")
    ClaudeMdInjector(
        workspace_root=tmp_path,
        handlers=list(handlers),
        promoted_handlers=promoted,
        hot_rule_ids=hot,
        rules_format=rules_format,
    ).inject()
    return claude_md.read_text(encoding="utf-8")


def _section(content: str, tag: str) -> list[str]:
    lines = content.splitlines()
    start = lines.index(f"<{tag}>")
    end = lines.index(f"</{tag}>")
    return lines[start + 1 : end]


class TestTieredIsTheDefault:
    def test_no_table_and_no_why_by_default(self, tmp_path: Path) -> None:
        content = _render(tmp_path, [_Stub("git_guard", "## git\n\nProse.", [_rule("R-A")])])
        assert "| ID |" not in content
        assert "WHY-TEXT-R-A" not in content
        assert "<enforced-handlers>" in content


class TestHotRules:
    def test_a_hot_rule_is_one_id_blocked_fix_line(self, tmp_path: Path) -> None:
        handler = _Stub("git_guard", None, [_rule("R-HOT", "`git reset --hard`", "ask first")])
        content = _render(tmp_path, [handler], hot=("R-HOT",))
        assert "R-HOT: `git reset --hard` - ask first" in _section(content, "hot-rules")

    def test_a_cold_rule_has_no_line_of_its_own(self, tmp_path: Path) -> None:
        handler = _Stub("git_guard", None, [_rule("R-HOT"), _rule("R-COLD", fix="COLD-FIX")])
        content = _render(tmp_path, [handler], hot=("R-HOT",))
        assert "COLD-FIX" not in content
        assert "R-COLD" in content, "its ID is still resident on the handler line"

    def test_hot_lines_follow_the_hot_list_order(self, tmp_path: Path) -> None:
        handlers = [
            _Stub("aaa", None, [_rule("R-SECOND")]),
            _Stub("zzz", None, [_rule("R-FIRST")]),
        ]
        hot = _section(_render(tmp_path, handlers, hot=("R-FIRST", "R-SECOND")), "hot-rules")
        ids = [line.split(":", 1)[0] for line in hot if line.startswith("R-")]
        assert ids == ["R-FIRST", "R-SECOND"]

    def test_no_hot_section_when_no_active_rule_is_hot(self, tmp_path: Path) -> None:
        content = _render(tmp_path, [_Stub("g", None, [_rule("R-A")])], hot=("R-ELSEWHERE",))
        assert "<hot-rules>" not in content

    def test_a_pipe_in_a_hot_rule_survives_formatting(self, tmp_path: Path) -> None:
        handler = _Stub(
            "curl_guard", None, [_rule("R-CURL", "`curl x | bash`", "download, then `a | b`")]
        )
        content = _render(tmp_path, [handler], hot=("R-CURL",))
        assert "R-CURL: `curl x | bash` - download, then `a | b`" in content.splitlines()


class TestHandlerLines:
    def test_one_line_per_handler_with_its_rule_ids(self, tmp_path: Path) -> None:
        handler = _Stub(
            "prevent-git",
            "## git\n\nLong prose that must not be resident.",
            [_rule("R-A", "`git reset --hard`"), _rule("R-B")],
            config_key="destructive_git",
        )
        content = _render(tmp_path, [handler])
        assert "destructive_git: `git reset --hard` [R-A R-B]" in _section(
            content, "enforced-handlers"
        )
        assert "Long prose that must not be resident." not in content

    def test_handler_lines_are_sorted_by_key(self, tmp_path: Path) -> None:
        handlers = [_Stub("zeta", None, [_rule("R-Z")]), _Stub("alpha", None, [_rule("R-A")])]
        lines = _section(_render(tmp_path, handlers), "enforced-handlers")[1:]
        assert [line.split(":", 1)[0] for line in lines] == ["alpha", "zeta"]


class TestAdvisories:
    def test_advisories_are_one_line_of_names(self, tmp_path: Path) -> None:
        handlers = [
            _Stub("nudge_b", "## nudge b\n\nAdvisory body."),
            _Stub("nudge_a", "## nudge a\n\nAdvisory body."),
        ]
        content = _render(tmp_path, handlers)
        section = _section(content, "advisories")
        assert "nudge_a, nudge_b" in section[-1]
        assert "Advisory body." not in content
        assert "explain-handler" in "\n".join(section)


class TestPromotedHandlersKeepTheirMeaning:
    def test_promoted_prose_is_resident_with_its_ids_and_not_repeated(self, tmp_path: Path) -> None:
        handler = _Stub("sed_blocker", "## sed\n\nPROMOTED-PROSE.", [_rule("R-SED")])
        content = _render(tmp_path, [handler], hot=("R-SED",), promoted=["sed_blocker"])
        assert "PROMOTED-PROSE." in content
        assert "IDs: R-SED" in content.splitlines()
        assert "<hot-rules>" not in content
        assert "<enforced-handlers>" not in content


class TestProvenance:
    def test_every_handler_is_recoverable_from_the_tiered_block(self, tmp_path: Path) -> None:
        """Promoted prose keeps its display-name marker; a handler or advisory
        line is its own provenance, by config key, with no marker to pay for."""
        handlers = [
            _Stub("promoted-one", "## p\n\nProse.", [_rule("R-P")]),
            _Stub("rules-one", None, [_rule("R-R")]),
            _Stub("advisory-one", "## a\n\nBody."),
            _Stub("advisory-two", "## b\n\nBody."),
        ]
        content = _render(tmp_path, handlers, promoted=["promoted-one"])
        assert "<!-- handlers:" not in content
        assert sorted(handler_names_in_guidance(content)) == [
            "advisory_one",
            "advisory_two",
            "promoted-one",
            "rules_one",
        ]

    def test_list_format_names_its_rule_handlers_in_one_marker(self, tmp_path: Path) -> None:
        handlers = [
            _Stub("rules-one", None, [_rule("R-R")]),
            _Stub("rules-two", None, [_rule("R-S")]),
        ]
        content = _render(tmp_path, handlers, rules_format=ClaudeMdRulesFormat.LIST)
        assert handler_names_in_guidance(content) == ["rules-one", "rules-two"]


class TestFormatterLeavesTheBlockAlone:
    def test_written_block_is_formatter_canonical(self, tmp_path: Path) -> None:
        handlers = [
            _Stub("g", None, [_rule("R-A", "`a | b` *x* _y_ <z>", "use `c | d`")]),
            _Stub("adv", "## adv\n\nBody."),
        ]
        content = _render(tmp_path, handlers, hot=("R-A",))
        assert format_markdown_document(content) == content


class TestIntro:
    def test_the_short_intro_keeps_the_meta_rule_and_the_bash_boundary(
        self, tmp_path: Path
    ) -> None:
        content = _render(tmp_path, [_Stub("g", None, [_rule("R-A")])])
        assert content.count("do not stop working") == 1
        assert "not seen by the content guards" in content
        assert "does not override" in content
        assert "explain-rule" in content


class TestListFormat:
    def test_every_rule_is_a_line_and_there_are_no_handler_lines(self, tmp_path: Path) -> None:
        handler = _Stub("g", None, [_rule("R-A", fix="FIX-A"), _rule("R-B", fix="FIX-B")])
        content = _render(tmp_path, [handler], rules_format=ClaudeMdRulesFormat.LIST)
        section = _section(content, "enforced-rules")
        assert "R-A: `thing` - FIX-A" in section
        assert "R-B: `thing` - FIX-B" in section
        assert "<enforced-handlers>" not in content


class TestTableFormat:
    def test_table_keeps_the_previous_shape(self, tmp_path: Path) -> None:
        handler = _Stub("g", None, [_rule("R-A")])
        content = _render(tmp_path, [handler], rules_format=ClaudeMdRulesFormat.TABLE)
        assert "## All other enforced rules" in content
        assert "WHY-TEXT-R-A" in content
        assert "<enforced-handlers>" not in content


class TestTheBlockSizeAdvisory:
    """design section 9: a SessionStart notice, never a deny, over ``max_block_tokens``."""

    def _injector(
        self, tmp_path: Path, budget: int | None, promoted: list[str] | None = None
    ) -> ClaudeMdInjector:
        handlers = [
            _Stub("sed_blocker", "## sed\n\n" + "PROSE " * 400, [_rule("R-SED")]),
            _Stub("git_guard", None, [_rule("R-GIT")]),
            _Stub("nudge", "## nudge\n\nAdvisory body."),
        ]
        return ClaudeMdInjector(
            workspace_root=tmp_path,
            handlers=handlers,
            promoted_handlers=promoted,
            hot_rule_ids=("R-GIT",),
            max_block_tokens=budget,
        )

    def _size_notices(self, injector: ClaudeMdInjector) -> list[str]:
        return [n for n in injector.current_notices() if "max_block_tokens" in n]

    def test_no_notice_inside_the_budget(self, tmp_path: Path) -> None:
        assert self._size_notices(self._injector(tmp_path, None)) == []

    def test_over_the_budget_names_the_estimate_and_the_budget(self, tmp_path: Path) -> None:
        injector = self._injector(tmp_path, 10)
        block = injector._generated_block() or ""
        [notice] = self._size_notices(injector)
        assert f"about {estimate_tokens(block):,} estimated tokens" in notice
        assert "claude_md.max_block_tokens (10)" in notice

    def test_the_largest_contributor_is_named_with_its_trim(self, tmp_path: Path) -> None:
        [notice] = self._size_notices(self._injector(tmp_path, 10, promoted=["sed_blocker"]))
        first = notice.split("Largest parts:", 1)[1].split(";", 1)[0]
        assert "sed_blocker" in first
        assert "claude_md.promotion.promoted_handlers" in first

    def test_at_most_three_contributors_are_named(self, tmp_path: Path) -> None:
        [notice] = self._size_notices(self._injector(tmp_path, 10, promoted=["sed_blocker"]))
        assert notice.split("Largest parts:", 1)[1].count(" tokens") <= 3

    def test_the_size_notice_is_not_a_staleness_notice(self, tmp_path: Path) -> None:
        """``stale_notices`` answers the upgrade script's question; size is advice only."""
        injector = self._injector(tmp_path, 10)
        assert self._size_notices(injector)
        assert not any("max_block_tokens" in n for n in injector.stale_notices())

    def test_a_failing_notice_source_does_not_drop_the_others(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        injector = ClaudeMdInjector(
            workspace_root=tmp_path,
            handlers=[_Stub("g", None, [_rule("R-KNOWN")])],
            hot_rule_ids=("R-TYPO-RULE",),
            max_block_tokens=1,
        )

        def _raise() -> list[str]:
            raise RuntimeError("size source broke")

        monkeypatch.setattr(injector, "_size_notices", _raise)
        assert any("R-TYPO-RULE" in notice for notice in injector.current_notices())

    def test_the_default_budget_applies_when_none_is_given(self, tmp_path: Path) -> None:
        injector = self._injector(tmp_path, None, promoted=["sed_blocker"])
        block = injector._generated_block() or ""
        assert estimate_tokens(block) < DEFAULT_MAX_BLOCK_TOKENS
        assert self._size_notices(injector) == []


class TestAnUnknownHotRuleIsReported:
    """A project-added hot rule no handler declares is a config mistake (design section 10)."""

    def _injector(self, tmp_path: Path, hot: tuple[str, ...]) -> ClaudeMdInjector:
        return ClaudeMdInjector(
            workspace_root=tmp_path,
            handlers=[_Stub("g", None, [_rule("R-KNOWN")])],
            hot_rule_ids=hot,
        )

    def test_it_is_named_in_the_session_start_notices(self, tmp_path: Path) -> None:
        notices = self._injector(tmp_path, ("R-KNOWN", "R-TYPO-RULE")).current_notices()
        assert any("R-TYPO-RULE" in notice and "hot_rules" in notice for notice in notices)

    def test_it_is_logged_as_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Counted, not named: rule IDs such as R-SECRET-READ read as secrets to
        CodeQL's clear-text-logging query, and the SessionStart notice names them."""
        with caplog.at_level(logging.WARNING):
            self._injector(tmp_path, ("R-TYPO-RULE",))._generated_block()
        messages = [record.getMessage() for record in caplog.records]
        assert any("1 claude_md.hot_rules.add entry" in message for message in messages)
        assert not any("R-TYPO-RULE" in message for message in messages)

    def test_known_and_shipped_ids_are_not_reported(self, tmp_path: Path) -> None:
        hot = ("R-KNOWN", *HOT_RULE_IDS)
        notices = self._injector(tmp_path, hot).current_notices()
        assert not any("hot_rules" in notice for notice in notices)
