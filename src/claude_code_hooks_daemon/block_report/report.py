"""Block-frequency report + hot-rule recommendation (Plan 00116 Task 2b.1, Plan 00644).

Combines a :class:`~claude_code_hooks_daemon.block_report.analyser.BlockSummary`
with the project's effective hot-rule list to produce a per-rule table and a
RECOMMENDED ``claude_md.hot_rules.add`` snippet, plus a frequency-only
per-handler table. The unit of spread is the AGENT (one transcript file), not
the session: sub-agents run under their parent's session, so every handler
shows one distinct session. This report never enforces anything.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from claude_code_hooks_daemon.block_report.analyser import BlockSummary


@dataclass(frozen=True)
class BlockReportRow:
    """One handler's frequency line in the report."""

    handler: str
    total_blocks: int
    distinct_sessions: int
    last_seen: str | None
    currently_promoted: bool


@dataclass(frozen=True)
class RuleReportRow:
    """One rule's line in the report."""

    rule_id: str
    handler: str | None
    denies: int
    distinct_agents: int
    distinct_sessions: int
    last_seen: str | None
    currently_hot: bool
    recommended_hot: bool


@dataclass(frozen=True)
class BlockReport:
    """The full report: ranked rows plus scan provenance.

    ``min_blocks``/``min_agents`` are REQUIRED, not defaulted here:
    :class:`~claude_code_hooks_daemon.config.models.PromotionConfig` owns the
    real defaults, and a second default on this dataclass could drift from it.
    """

    min_blocks: int
    min_agents: int
    rows: list[BlockReportRow] = field(default_factory=list)
    rules: list[RuleReportRow] = field(default_factory=list)
    hot_without_denies: list[str] = field(default_factory=list)
    transcripts_scanned: int = 0
    sessions_scanned: int = 0
    malformed_lines: int = 0
    unattributed_denies: int = 0


def build_report(
    summary: BlockSummary,
    promoted_handlers: list[str],
    hot_rule_ids: Collection[str],
    min_blocks: int,
    min_agents: int,
) -> BlockReport:
    """Combine observed deny counts and the hot-rule list into a report.

    Args:
        summary: The transcript scan result.
        promoted_handlers: The committed ``claude_md.promotion.promoted_handlers``.
        hot_rule_ids: The effective hot rule IDs (shipped list adjusted by
            ``claude_md.hot_rules``).
        min_blocks: Deny-count threshold for recommending a rule as hot.
        min_agents: Distinct-agent threshold for recommending a rule as hot.

    Returns:
        A :class:`BlockReport`; handler rows ranked by blocks descending then
        name, rule rows by denies descending then rule ID.
    """
    hot = {rule_id.upper() for rule_id in hot_rule_ids}

    handler_names = set(summary.blocks) | set(promoted_handlers)
    rows: list[BlockReportRow] = []
    for handler in handler_names:
        usage = summary.blocks.get(handler)
        rows.append(
            BlockReportRow(
                handler=handler,
                total_blocks=usage.total if usage else 0,
                distinct_sessions=len(usage.sessions) if usage else 0,
                last_seen=usage.last_seen if usage else None,
                currently_promoted=handler in promoted_handlers,
            )
        )
    rows.sort(key=lambda row: (-row.total_blocks, row.handler))

    rule_rows = [
        RuleReportRow(
            rule_id=usage.rule_id,
            handler=usage.handler,
            denies=usage.total,
            distinct_agents=len(usage.agents),
            distinct_sessions=len(usage.sessions),
            last_seen=usage.last_seen,
            currently_hot=usage.rule_id.upper() in hot,
            recommended_hot=usage.total >= min_blocks and len(usage.agents) >= min_agents,
        )
        for usage in summary.rules.values()
    ]
    rule_rows.sort(key=lambda row: (-row.denies, row.rule_id))

    denied = {usage.rule_id.upper() for usage in summary.rules.values()}
    return BlockReport(
        rows=rows,
        rules=rule_rows,
        hot_without_denies=sorted(hot - denied),
        transcripts_scanned=summary.transcripts_scanned,
        sessions_scanned=summary.sessions_scanned,
        malformed_lines=summary.malformed_lines,
        unattributed_denies=summary.unattributed_denies,
        min_blocks=min_blocks,
        min_agents=min_agents,
    )


def render_markdown(report: BlockReport) -> str:
    """Render the human-readable report."""
    lines = [
        "# Rule and handler block-frequency report",
        "",
        f"Scanned {report.transcripts_scanned} transcript file(s) across "
        f"{report.sessions_scanned} session(s); {report.malformed_lines} malformed "
        f"line(s) and {report.unattributed_denies} unattributed deny(s) skipped. "
        "Counts are rule and handler NAMES only: command text and file contents "
        "are never copied into this report.",
        "",
        f"Hot-rule recommendation threshold: >= {report.min_blocks} deny(s) "
        f"AND >= {report.min_agents} distinct agent(s). An agent is one transcript "
        "file (the main session or one sub-agent); sessions are shown for "
        "reference only because sub-agents run under their parent's session.",
        "",
        "## Rules",
        "",
        "| Rule | Handler | Denies | Agents | Sessions | Last seen | Hot | Recommend hot |",
        "| ---- | ------- | ------ | ------ | -------- | --------- | --- | ------------- |",
    ]
    for rule in report.rules:
        lines.append(
            f"| {rule.rule_id} | {rule.handler or '-'} | {rule.denies} | "
            f"{rule.distinct_agents} | {rule.distinct_sessions} | {rule.last_seen or '-'} | "
            f"{'yes' if rule.currently_hot else 'no'} | "
            f"{'ADD' if rule.recommended_hot and not rule.currently_hot else '-'} |"
        )
    lines.append("")

    to_add = [
        rule.rule_id for rule in report.rules if rule.recommended_hot and not rule.currently_hot
    ]
    if to_add:
        lines.extend(["## Recommended hot rules", "", "```yaml", "claude_md:", "  hot_rules:"])
        lines.append("    add:")
        lines.extend(f"      - {rule_id}" for rule_id in sorted(to_add))
        lines.extend(["```", ""])
    else:
        lines.extend(["No rule outside the hot list meets the hot-rule threshold.", ""])

    if report.hot_without_denies:
        lines.extend(
            [
                "## Hot rules with no deny in this window",
                "",
                "Informational only. A short window is not evidence to remove a shipped "
                "hot rule: a rule that rarely fires may be hot because one deny is costly.",
                "",
            ]
        )
        lines.extend(f"- {rule_id}" for rule_id in report.hot_without_denies)
        lines.append("")

    lines.extend(
        [
            "## Handlers (frequency only)",
            "",
            "| Handler | Blocks | Sessions | Last seen | Promoted |",
            "| ------- | ------ | -------- | --------- | -------- |",
        ]
    )
    for row in report.rows:
        lines.append(
            f"| {row.handler} | {row.total_blocks} | {row.distinct_sessions} | "
            f"{row.last_seen or '-'} | {'yes' if row.currently_promoted else 'no'} |"
        )
    lines.extend(
        [
            "",
            "Prose promotion (`claude_md.promotion.promoted_handlers`) is the project's "
            "choice. It is worth considering only when a rule that is already hot keeps "
            "being denied by many agents.",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def report_to_json(report: BlockReport) -> dict[str, Any]:
    """Render the machine-readable report."""
    return {
        "transcripts_scanned": report.transcripts_scanned,
        "sessions_scanned": report.sessions_scanned,
        "malformed_lines": report.malformed_lines,
        "unattributed_denies": report.unattributed_denies,
        "min_blocks": report.min_blocks,
        "min_agents": report.min_agents,
        "rules": [
            {
                "rule_id": rule.rule_id,
                "handler": rule.handler,
                "denies": rule.denies,
                "distinct_agents": rule.distinct_agents,
                "distinct_sessions": rule.distinct_sessions,
                "last_seen": rule.last_seen,
                "currently_hot": rule.currently_hot,
                "recommended_hot": rule.recommended_hot,
            }
            for rule in report.rules
        ],
        "hot_without_denies": report.hot_without_denies,
        "rows": [
            {
                "handler": row.handler,
                "total_blocks": row.total_blocks,
                "distinct_sessions": row.distinct_sessions,
                "last_seen": row.last_seen,
                "currently_promoted": row.currently_promoted,
            }
            for row in report.rows
        ],
    }


def build_export(summary: BlockSummary, daemon_version: str) -> dict[str, Any]:
    """Build the shareable export: per-rule counts and nothing else.

    Rule IDs come from the analyser's attribution, which resolves only against
    the LIBRARY rule index (project handlers are never discovered there), so a
    project handler's rule ID cannot reach the export. ``agents`` is a COUNT:
    no paths, session ids, agent ids or text leave the scan.
    """
    return {
        "daemon_version": daemon_version,
        "rules": {
            usage.rule_id: {
                "denies": usage.total,
                "agents": len(usage.agents),
                "first_seen": usage.first_seen,
                "last_seen": usage.last_seen,
            }
            for usage in sorted(summary.rules.values(), key=lambda item: item.rule_id)
        },
    }
