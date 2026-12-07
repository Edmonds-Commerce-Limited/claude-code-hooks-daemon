"""Tests for the block-report per-rule table, hot-rule recommendation and export
(Plan 00116 Task 2b.1, Plan 00644).

Spread is measured in AGENTS (transcript files), not sessions. The report
recommends ``claude_md.hot_rules.add`` entries and never emits a remove
snippet for a shipped hot rule. The export carries per-rule counts only.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.block_report.analyser import BlockSummary, BlockUsage, RuleUsage
from claude_code_hooks_daemon.block_report.report import (
    BlockReport,
    build_export,
    build_report,
    render_markdown,
    report_to_json,
)


def _rule(
    rule_id: str,
    total: int,
    agents: set[str],
    *,
    handler: str | None = "sed_blocker",
    sessions: set[str] | None = None,
    first_seen: str | None = "2026-08-01",
    last_seen: str | None = "2026-08-30",
) -> RuleUsage:
    return RuleUsage(
        rule_id=rule_id,
        handler=handler,
        total=total,
        agents=frozenset(agents),
        sessions=frozenset(sessions if sessions is not None else {"s1"}),
        first_seen=first_seen,
        last_seen=last_seen,
    )


def _summary(
    rules: list[RuleUsage] | None = None,
    blocks: dict[str, BlockUsage] | None = None,
    **overrides: int,
) -> BlockSummary:
    return BlockSummary(
        transcripts_scanned=overrides.get("transcripts_scanned", 3),
        sessions_scanned=overrides.get("sessions_scanned", 3),
        malformed_lines=overrides.get("malformed_lines", 0),
        unattributed_denies=overrides.get("unattributed_denies", 0),
        blocks=blocks or {},
        rules={usage.rule_id: usage for usage in rules or []},
    )


def _build(summary: BlockSummary, hot: list[str] | None = None) -> BlockReport:
    return build_report(
        summary,
        promoted_handlers=[],
        hot_rule_ids=hot or [],
        min_blocks=5,
        min_agents=2,
    )


class TestRuleRows:
    def test_ranks_by_denies_descending(self) -> None:
        report = _build(_summary([_rule("R-A", 3, {"a"}), _rule("R-B", 9, {"a", "b"})]))
        assert [row.rule_id for row in report.rules] == ["R-B", "R-A"]

    def test_recommends_at_both_thresholds(self) -> None:
        report = _build(_summary([_rule("R-A", 5, {"a", "b"})]))
        assert report.rules[0].recommended_hot is True

    def test_not_recommended_below_agent_threshold(self) -> None:
        report = _build(_summary([_rule("R-A", 50, {"a"}, sessions={"s1", "s2", "s3"})]))
        assert report.rules[0].recommended_hot is False

    def test_not_recommended_below_deny_threshold(self) -> None:
        report = _build(_summary([_rule("R-A", 4, {"a", "b", "c"})]))
        assert report.rules[0].recommended_hot is False

    def test_currently_hot_flag_follows_the_passed_list(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"})]), hot=["R-A"])
        assert report.rules[0].currently_hot is True

    def test_counts_carried_through(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"}, sessions={"s1"})]))
        row = report.rules[0]
        assert (row.denies, row.distinct_agents, row.distinct_sessions) == (9, 2, 1)
        assert row.handler == "sed_blocker"

    def test_hot_rules_without_denies_are_listed(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"})]), hot=["R-A", "R-QUIET"])
        assert report.hot_without_denies == ["R-QUIET"]


class TestHandlerRows:
    def test_handler_rows_are_frequency_only(self) -> None:
        blocks = {
            "sed_blocker": BlockUsage("sed_blocker", 10, frozenset({"s1"}), "2026-08-30"),
            "git_stash": BlockUsage("git_stash", 3, frozenset({"s1"}), None),
        }
        report = build_report(
            _summary(blocks=blocks),
            promoted_handlers=["sed_blocker", "never_fired"],
            hot_rule_ids=[],
            min_blocks=5,
            min_agents=2,
        )
        assert [row.handler for row in report.rows] == ["sed_blocker", "git_stash", "never_fired"]
        assert report.rows[0].currently_promoted is True
        assert report.rows[1].currently_promoted is False
        assert not hasattr(report.rows[0], "drift")
        assert not hasattr(report.rows[0], "recommended_promote")

    def test_provenance_fields_carried_through(self) -> None:
        summary = _summary(transcripts_scanned=7, sessions_scanned=4, unattributed_denies=2)
        report = _build(summary)
        assert report.transcripts_scanned == 7
        assert report.sessions_scanned == 4
        assert report.unattributed_denies == 2


class TestBlockReportRequiresThresholds:
    """The thresholds are owned by PromotionConfig; a second default here
    could drift from it, so both are required."""

    def test_min_blocks_is_required(self) -> None:
        kwargs: dict[str, Any] = {"min_agents": 2}
        with pytest.raises(TypeError):
            BlockReport(**kwargs)

    def test_min_agents_is_required(self) -> None:
        kwargs: dict[str, Any] = {"min_blocks": 5}
        with pytest.raises(TypeError):
            BlockReport(**kwargs)


class TestRenderMarkdown:
    def test_rule_table_and_counts(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"})]))
        markdown = render_markdown(report)
        assert "| R-A | sed_blocker | 9 | 2 |" in markdown
        assert "2026-08-30" in markdown

    def test_yaml_add_snippet_for_recommended_not_hot(self) -> None:
        report = _build(
            _summary([_rule("R-NEW", 9, {"a", "b"}), _rule("R-HOT", 9, {"a", "b"})]),
            hot=["R-HOT"],
        )
        markdown = render_markdown(report)
        assert "claude_md:\n  hot_rules:\n    add:\n      - R-NEW\n" in markdown
        assert "      - R-HOT" not in markdown

    def test_no_snippet_when_nothing_recommended(self) -> None:
        markdown = render_markdown(_build(_summary([_rule("R-A", 1, {"a"})])))
        assert "add:" not in markdown

    def test_never_emits_a_remove_snippet_and_explains_short_windows(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"})]), hot=["R-QUIET"])
        markdown = render_markdown(report)
        assert "remove:" not in markdown
        assert "- R-QUIET" in markdown
        assert "not evidence to remove" in markdown

    def test_handler_table_has_no_promote_or_drift_column(self) -> None:
        blocks = {"sed_blocker": BlockUsage("sed_blocker", 10, frozenset({"s1"}), None)}
        markdown = render_markdown(_build(_summary(blocks=blocks)))
        assert "| Handler | Blocks | Sessions | Last seen | Promoted |" in markdown
        assert "Drift" not in markdown
        assert "PROMOTE" not in markdown
        assert "project's choice" in markdown

    def test_never_leaks_command_text(self) -> None:
        markdown = render_markdown(_build(_summary([_rule("R-A", 1, {"a"})])))
        assert "rm -rf" not in markdown


class TestReportToJson:
    def test_carries_rules_and_min_agents(self) -> None:
        report = _build(_summary([_rule("R-A", 9, {"a", "b"})]), hot=["R-A"])
        payload = report_to_json(report)
        assert payload["min_agents"] == 2
        assert payload["rules"][0] == {
            "rule_id": "R-A",
            "handler": "sed_blocker",
            "denies": 9,
            "distinct_agents": 2,
            "distinct_sessions": 1,
            "last_seen": "2026-08-30",
            "currently_hot": True,
            "recommended_hot": True,
        }

    def test_handler_rows_keep_frequency_fields(self) -> None:
        blocks = {"sed_blocker": BlockUsage("sed_blocker", 10, frozenset({"s1"}), "2026-08-30")}
        payload = report_to_json(_build(_summary(blocks=blocks)))
        assert payload["rows"] == [
            {
                "handler": "sed_blocker",
                "total_blocks": 10,
                "distinct_sessions": 1,
                "last_seen": "2026-08-30",
                "currently_promoted": False,
            }
        ]


class TestBuildExport:
    def test_carries_only_version_and_per_rule_counts(self) -> None:
        summary = _summary(
            [_rule("R-A", 9, {"proj/subagents/secret-agent-1.jsonl", "b"}, sessions={"sess-xyz"})],
            blocks={"sed_blocker": BlockUsage("sed_blocker", 9, frozenset({"sess-xyz"}), None)},
        )
        export = build_export(summary, daemon_version="9.9.9")
        assert export == {
            "daemon_version": "9.9.9",
            "rules": {
                "R-A": {
                    "denies": 9,
                    "agents": 2,
                    "first_seen": "2026-08-01",
                    "last_seen": "2026-08-30",
                }
            },
        }
        serialised = str(export)
        assert "secret-agent" not in serialised
        assert "sess-xyz" not in serialised
        assert "sed_blocker" not in serialised
