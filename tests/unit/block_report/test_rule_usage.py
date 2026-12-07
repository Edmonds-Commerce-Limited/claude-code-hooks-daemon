"""Tests for per-rule counting and agent attribution (Plan 00644).

An AGENT is one transcript file: the main ``<session>.jsonl`` and each
``<session>/subagents/*.jsonl`` are distinct, keyed by the path relative to
the transcripts root.
"""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.block_report.analyser import analyse_transcripts
from claude_code_hooks_daemon.block_report.fingerprints import attribute_rule

_SED = "BLOCKED [R-SED-FILE-MODIFICATION]: `sed` is blocked.\n\nBLOCKED command: echo hi"


def _line(reason: str, timestamp: str) -> str:
    return json.dumps(
        {
            "type": "user",
            "timestamp": timestamp,
            "toolDenialKind": "permission-rule",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "content": reason, "is_error": True}],
            },
        }
    )


class TestAttributeRule:
    def test_known_rule_id_is_returned(self) -> None:
        assert attribute_rule(_SED) == "R-SED-FILE-MODIFICATION"

    def test_lowercase_header_is_not_a_rule_header(self) -> None:
        assert attribute_rule("BLOCKED [R-sed-file-modification]: x") is None

    def test_unknown_rule_id_is_none(self) -> None:
        assert attribute_rule("BLOCKED [R-NOT-A-REAL-RULE-XYZ]: x") is None

    def test_no_header_is_none(self) -> None:
        assert attribute_rule("BLOCKED: sed is forbidden") is None
        assert attribute_rule("") is None


class TestRuleUsage:
    def test_main_and_subagent_transcripts_are_distinct_agents(self, tmp_path: Path) -> None:
        (tmp_path / "sess-1" / "subagents").mkdir(parents=True)
        (tmp_path / "sess-1.jsonl").write_text(_line(_SED, "2026-08-02T00:00:00Z") + "\n")
        (tmp_path / "sess-1" / "subagents" / "agent-a.jsonl").write_text(
            _line(_SED, "2026-08-01T00:00:00Z") + "\n" + _line(_SED, "2026-08-03T00:00:00Z") + "\n"
        )

        usage = analyse_transcripts(tmp_path).rules["R-SED-FILE-MODIFICATION"]

        assert usage.total == 3
        assert usage.agents == {"sess-1.jsonl", "sess-1/subagents/agent-a.jsonl"}
        assert usage.sessions == {"sess-1"}
        assert usage.handler == "sed_blocker"
        assert usage.first_seen == "2026-08-01T00:00:00Z"
        assert usage.last_seen == "2026-08-03T00:00:00Z"

    def test_handler_counts_are_unchanged(self, tmp_path: Path) -> None:
        (tmp_path / "s.jsonl").write_text(_line(_SED, "2026-08-02T00:00:00Z") + "\n")
        summary = analyse_transcripts(tmp_path)
        assert summary.blocks["sed_blocker"].total == 1

    def test_a_deny_with_no_known_rule_is_not_a_rule_row(self, tmp_path: Path) -> None:
        legacy = "BLOCKED: sed is forbidden. Use Edit tool."
        (tmp_path / "s.jsonl").write_text(_line(legacy, "2026-08-02T00:00:00Z") + "\n")
        summary = analyse_transcripts(tmp_path)
        assert summary.rules == {}
        assert summary.blocks["sed_blocker"].total == 1
