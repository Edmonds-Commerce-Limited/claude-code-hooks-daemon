"""Tests for PlanTimeEstimatesHandler.

Comprehensive test coverage for blocking time estimates in plans.
"""

import time
from typing import Any

import pytest
from tests.load_scaling import scaled_seconds

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_time_estimates import (
    PlanTimeEstimatesHandler,
)


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    """Reset the shared DaemonDataLayer singleton around every test in this module.

    get_data_layer() is a process-wide singleton (Plan 00116, Decision G).
    Without this, one test's ``mark_disclosed`` leaks into a later test that
    reuses the same (transcript_path, rule_id) pair.
    """
    reset_data_layer()
    yield
    reset_data_layer()


class TestPlanTimeEstimatesHandler:
    """Test suite for PlanTimeEstimatesHandler."""

    @pytest.fixture
    def handler(self) -> PlanTimeEstimatesHandler:
        """Create handler instance."""
        return PlanTimeEstimatesHandler()

    # Tests for matches() method - Write operations

    def test_matches_write_with_estimated_effort_bold(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler matches write with bold estimated effort."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "**Estimated Effort**: 2 hours",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_estimated_effort_plain(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler matches write with plain estimated effort."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Estimated Effort: 3 days",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_estimated_time(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches write with estimated time."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Estimated time: 30 minutes",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_total_estimated_time(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler matches write with total estimated time."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "**Total Estimated Time**: 1 week",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_target_completion_date(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler matches write with target completion date."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "**Target Completion**: 2026-02-15",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_completion_date_plain(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler matches write with plain completion date."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Completion: 2026-03-01",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_numeric_duration(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches write with numeric duration (hours/days/etc)."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "This task should take 4 hours to complete.",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_eta(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches write with ETA."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "ETA: 2 weeks",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_write_with_deadline(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches write with deadline."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "deadline: 30 days",
            },
        }
        assert handler.matches(hook_input) is True

    def test_does_not_match_write_without_estimates(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Handler does not match write without time estimates."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "This is a plan without time estimates.",
            },
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_write_non_plan_file(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match write to non-plan files."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/src/main.py",
                "content": "Estimated time: 2 hours",
            },
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_write_non_md_file(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match write to non-markdown files."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/config.json",
                "content": "Estimated time: 2 hours",
            },
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_write_empty_content(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match write with empty content."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "",
            },
        }
        assert handler.matches(hook_input) is False

    # Tests for matches() method - Edit operations

    def test_matches_edit_with_time_estimate(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches edit with time estimate in new_string."""
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "old_string": "Original text",
                "new_string": "**Estimated Effort**: 5 hours",
            },
        }
        assert handler.matches(hook_input) is True

    def test_matches_edit_case_insensitive(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler matches edit with case-insensitive patterns."""
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "old_string": "text",
                "new_string": "ESTIMATED TIME: 10 HOURS",
            },
        }
        assert handler.matches(hook_input) is True

    def test_does_not_match_edit_without_estimates(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match edit without time estimates."""
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "old_string": "old text",
                "new_string": "new text without estimates",
            },
        }
        assert handler.matches(hook_input) is False

    # Tests for matches() method - edge cases

    def test_does_not_match_read_tool(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match Read tool."""
        hook_input: dict[str, Any] = {
            "tool_name": "Read",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
            },
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_bash_tool(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match Bash tool."""
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo 'Estimated time: 2 hours'"},
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_missing_file_path(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler does not match when file_path is missing."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"content": "Estimated time: 2 hours"},
        }
        assert handler.matches(hook_input) is False

    # Tests for handle() method

    def test_handle_denies_time_estimates(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler denies time estimates with appropriate message, leading with the rule ID."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "**Estimated Effort**: 2 hours",
            },
            "transcript_path": "/tmp/agent-1/transcript.jsonl",
        }
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.PLAN_TIME_ESTIMATE}]")
        assert "Time estimates not allowed" in result.reason
        assert "/workspace/CLAUDE/Plan/001-test/PLAN.md" in result.reason

    def test_handle_explains_why_blocked(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler explanation includes reasoning on first fire (verbose)."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/002-test/PLAN.md",
                "content": "Target Completion: 2026-02-01",
            },
            "transcript_path": "/tmp/agent-2/transcript.jsonl",
        }
        result = handler.handle(hook_input)
        assert result.reason is not None
        assert "WHY:" in result.reason
        assert "false expectations" in result.reason
        assert "CORRECT APPROACH:" in result.reason

    def test_handle_provides_alternatives(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler provides alternative approach guidance on first fire (verbose)."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/003-test/PLAN.md",
                "content": "ETA: 3 weeks",
            },
            "transcript_path": "/tmp/agent-3/transcript.jsonl",
        }
        result = handler.handle(hook_input)
        assert result.reason is not None
        assert "Break work into concrete tasks" in result.reason
        assert "Let user decide scheduling" in result.reason
        assert "Focus on actionable work" in result.reason

    # Tests for handler metadata

    def test_handler_has_correct_name(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler has correct name."""
        assert handler.name == "block-plan-time-estimates"

    def test_handler_has_correct_priority(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler has correct priority."""
        assert handler.priority == 40

    def test_handler_has_correct_tags(self, handler: PlanTimeEstimatesHandler) -> None:
        """Handler has correct tags."""
        assert "workflow" in handler.tags
        assert "planning" in handler.tags
        # "blocking", not "advisory": handle() denies unconditionally. This
        # assertion previously pinned the advisory tag, so it agreed with the
        # stale metadata rather than with the code -- and the generated handler
        # table, which renders whatever is tagged here, advertised a blocker as
        # a warning. See tests/integration/test_declared_behaviour_matches_source.py.
        assert "blocking" in handler.tags
        assert "advisory" not in handler.tags
        assert "non-terminal" in handler.tags

    # Tests for ESTIMATE_PATTERNS constant

    def test_estimate_patterns_constant_exists(self, handler: PlanTimeEstimatesHandler) -> None:
        """ESTIMATE_PATTERNS constant exists and is populated."""
        assert hasattr(handler, "ESTIMATE_PATTERNS")
        assert len(handler.ESTIMATE_PATTERNS) > 0

    def test_estimate_patterns_includes_common_patterns(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """ESTIMATE_PATTERNS includes common time estimate patterns."""
        patterns_str = " ".join(handler.ESTIMATE_PATTERNS)
        assert "Estimated" in patterns_str
        assert "hours?" in patterns_str
        assert "minutes?" in patterns_str
        assert "days?" in patterns_str
        assert "weeks?" in patterns_str

    # Regression tests for bug: False positives on technical terms

    def test_bug_does_not_match_technical_cache_ttl(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Regression test: Should NOT match technical cache TTL terms.

        Bug: Handler blocks legitimate technical terms like "30 day TTL cache".
        This is NOT a work estimate, it's a technical configuration detail.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Implement 30 day TTL cache for API responses",
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_does_not_match_api_usage_window(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should NOT match API feature names.

        Bug: Handler blocks "5 hour usage window" which is an API feature name.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Add support for 5 hour API usage window tracking",
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_does_not_match_retention_policy(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should NOT match data retention policies.

        Bug: Handler blocks "30 day retention policy" technical term.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Configure 30 day retention policy for user data",
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_does_not_match_rolling_window(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should NOT match technical rolling window terms.

        Bug: Handler blocks "24 hour rolling window" feature description.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Support 24 hour rolling window for rate limiting",
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_does_not_match_day_tracking_feature(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Regression test: Should NOT match feature names with time units.

        Bug: Handler blocks "7 day usage tracking" feature name.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Implement 7 day usage tracking dashboard",
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_does_not_match_trial_period(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should NOT match trial period feature.

        Bug: Handler blocks "2 week trial period" feature description.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Enable 2 week trial period for new users",
            },
        }
        assert handler.matches(hook_input) is False

    # Still SHOULD match work estimates

    def test_bug_still_matches_phase_time_estimate(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should STILL match work estimates in phases.

        Should block: "Phase 1: 2-3 hours" (work estimate).
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Phase 1: Implementation (2-3 hours)",
            },
        }
        assert handler.matches(hook_input) is True

    def test_bug_still_matches_total_effort(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should STILL match total effort estimates.

        Should block: "Total: 10-15 hours" (work estimate).
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "Total: 10-15 hours of implementation work",
            },
        }
        assert handler.matches(hook_input) is True

    def test_bug_still_matches_implementation_time(self, handler: PlanTimeEstimatesHandler) -> None:
        """Regression test: Should STILL match implementation time estimates.

        Should block: "8-12 hours" as standalone work estimate.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "This implementation will take 8-12 hours to complete",
            },
        }
        assert handler.matches(hook_input) is True

    # Regression tests for whole-document exemption bypass

    def test_bug_technical_term_does_not_whitelist_estimate_on_another_line(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Regression: a technical term elsewhere must NOT exempt a work estimate.

        Bug: the technical-term exemption scanned the ENTIRE document, so any
        technical keyword anywhere whitelisted EVERY estimate — a trivial
        bypass (drop the word "cache" once and all effort estimates pass).
        The exemption is now scoped to the matched estimate's own line.
        """
        content = (
            "# Plan 001\n\n"
            "This feature uses a TTL cache for API responses.\n\n"
            "**Estimated Effort**: 4 hours\n"
        )
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": content,
            },
        }
        assert handler.matches(hook_input) is True

    def test_bug_per_line_exemption_still_allows_same_line_technical_term(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """A genuine technical line is still exempt even alongside work lines.

        The work-estimate line is absent here; only the technical line carries
        a time unit, and its co-located technical term exempts it.
        """
        content = (
            "# Plan 001\n\n"
            "Implement a 30 day TTL cache for API responses.\n\n"
            "Break the work into concrete tasks.\n"
        )
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": content,
            },
        }
        assert handler.matches(hook_input) is False

    def test_bug_mixed_document_blocks_when_one_estimate_unexempted(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """A doc mixing an exempt technical line and a bare work estimate blocks."""
        content = (
            "# Plan 001\n\n"
            "Configure a 30 day retention policy for user data.\n\n"
            "Phase 1: Implementation (2-3 hours)\n"
        )
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": content,
            },
        }
        assert handler.matches(hook_input) is True

    def test_get_claude_md_warns_about_time_estimates(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """get_claude_md() must give always-on guidance, not None.

        This is a blocking handler (handle() returns DENY), so without
        always-on guidance an agent authoring a plan with an effort/timeline
        line is hard-blocked with no forewarning.
        """
        guidance = handler.get_claude_md()

        assert guidance is not None, "blocking handler must not return None"
        assert guidance.lstrip().startswith("#")
        # Names the rule: plans describe WHAT, not WHEN
        lowered = guidance.lower()
        assert "what" in lowered and "when" in lowered
        # References the plan-file scope so the agent recognises the topic
        assert "Plan/" in guidance or "plan document" in lowered
        # Mentions the forbidden estimate kinds
        assert "hour" in lowered or "estimate" in lowered


class TestPlanTimeEstimatesGetRules:
    """get_rules() declares the single Rule backing this handler (Plan 00116)."""

    @pytest.fixture
    def handler(self) -> PlanTimeEstimatesHandler:
        """Create handler instance."""
        return PlanTimeEstimatesHandler()

    def test_returns_one_rule(self, handler: PlanTimeEstimatesHandler) -> None:
        """get_rules() returns exactly one Rule object."""
        rules = handler.get_rules()
        assert len(rules) == 1
        assert isinstance(rules[0], Rule)

    def test_rule_id_matches_constant(self, handler: PlanTimeEstimatesHandler) -> None:
        """The declared rule_id is the PLAN_TIME_ESTIMATE constant."""
        assert handler.get_rules()[0].rule_id == RuleID.PLAN_TIME_ESTIMATE

    def test_rule_has_non_empty_verbose(self, handler: PlanTimeEstimatesHandler) -> None:
        """The rule's verbose teaching content is non-empty."""
        assert handler.get_rules()[0].verbose


class TestPlanTimeEstimatesDisclosureLadder:
    """Verbose-first / terse-after per-agent disclosure ladder (Plan 00116, Decision G)."""

    @pytest.fixture
    def handler(self) -> PlanTimeEstimatesHandler:
        """Create handler instance."""
        return PlanTimeEstimatesHandler()

    def _hook_input(self, content: str, transcript_path: str) -> dict[str, Any]:
        return {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": content,
            },
            "transcript_path": transcript_path,
        }

    def test_first_fire_for_agent_is_verbose(self, handler: PlanTimeEstimatesHandler) -> None:
        """The first time the rule fires for a given agent, the block is verbose."""
        result = handler.handle(
            self._hook_input("**Estimated Effort**: 2 hours", "/tmp/agent-a/transcript.jsonl")
        )
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "CORRECT APPROACH:" in result.reason

    def test_second_fire_for_same_agent_is_terse(self, handler: PlanTimeEstimatesHandler) -> None:
        """A repeat fire of the same rule for the same agent is terse."""
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("**Estimated Effort**: 2 hours", transcript_path))
        result = handler.handle(self._hook_input("ETA: 3 weeks", transcript_path))

        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "CORRECT APPROACH:" not in result.reason
        assert result.reason.startswith(f"BLOCKED [{RuleID.PLAN_TIME_ESTIMATE}]")
        assert "Fix:" in result.reason
        # File path still appears on every fire, terse or verbose.
        assert "PLAN.md" in result.reason

    def test_different_agent_is_independently_verbose(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """A sub-agent (different transcript_path) never inherits another agent's disclosure."""
        handler.handle(
            self._hook_input("**Estimated Effort**: 2 hours", "/tmp/agent-a/transcript.jsonl")
        )
        result = handler.handle(
            self._hook_input("**Estimated Effort**: 2 hours", "/tmp/agent-b/transcript.jsonl")
        )
        assert result.reason is not None
        assert "CORRECT APPROACH:" in result.reason

    def test_missing_transcript_path_fails_toward_verbose_every_time(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """No transcript_path in the payload -> always verbose."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/001-test/PLAN.md",
                "content": "**Estimated Effort**: 2 hours",
            },
        }
        first = handler.handle(hook_input)
        second = handler.handle(hook_input)
        assert first.reason is not None
        assert second.reason is not None
        assert "CORRECT APPROACH:" in first.reason
        assert "CORRECT APPROACH:" in second.reason


class TestJournalDayFilesAreExempt:
    """Journal day-files are NOT plan documents (Plan 00190).

    Regression tests for the rule-bleed bug: ``matches()`` gated only on
    ``"/Plan/" in file_path`` and an ``.md`` suffix, so it fired on every
    markdown file under the plan directory -- including ``JOURNAL/`` day-files.

    A journal is an append-only record of what actually happened. "this took
    two hours" in a journal is a HISTORICAL FACT, not a forward estimate, so
    the plan-document rule must never reach it. Blocking it also blocked the
    hand-off entries the journal exists to carry.
    """

    @pytest.fixture
    def handler(self) -> PlanTimeEstimatesHandler:
        """Create handler instance."""
        return PlanTimeEstimatesHandler()

    def test_does_not_match_journal_day_file_write(self, handler: PlanTimeEstimatesHandler) -> None:
        """A journal day-file recording elapsed effort is not a plan document."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": ("/workspace/CLAUDE/Plan/00190-x/JOURNAL/00190-Journal-26-07-31.md"),
                "content": "## 09:00 · handoff · — \n\nEstimated Effort: 2 hours remaining.",
            },
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_journal_day_file_edit(self, handler: PlanTimeEstimatesHandler) -> None:
        """The exemption applies to Edit as well as Write."""
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": ("/workspace/CLAUDE/Plan/00190-x/JOURNAL/00190-Journal-26-07-31.md"),
                "old_string": "prior entry",
                "new_string": "prior entry\n\nThe migration took 4 hours of work.",
            },
        }
        assert handler.matches(hook_input) is False

    def test_exemption_is_config_independent(self, handler: PlanTimeEstimatesHandler) -> None:
        """Exemption keys on the day-file GRAMMAR, never on journal config.

        Mirrors ``markdown_table_formatter``: a journal must stay exempt even
        when journal config is disabled or misconfigured, otherwise an
        unrelated knob silently re-enables plan rules on journal files. This
        handler is constructed bare -- no policy is injected -- so passing
        proves the exemption consults nothing but the filename.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": ("/workspace/CLAUDE/Plan/00190-x/JOURNAL/00190-Journal-26-07-31.md"),
                "content": "Estimated Effort: 3 days",
            },
        }
        assert handler.matches(hook_input) is False

    @pytest.mark.parametrize(
        "file_path",
        [
            # Non-conforming name, but unambiguously inside JOURNAL/.
            "/workspace/CLAUDE/Plan/00190-x/JOURNAL/notes.md",
            "/workspace/CLAUDE/Plan/00190-x/JOURNAL/00190-Journal-BADDATE.md",
            "/workspace/CLAUDE/Plan/00190-x/JOURNAL/sub/deep.md",
            "/workspace/CLAUDE/Plan/Completed/00042-y/JOURNAL/notes.md",
        ],
    )
    def test_exempt_by_location_not_only_by_name(
        self, handler: PlanTimeEstimatesHandler, file_path: str
    ) -> None:
        """Plan 00190 Task 2.3: journal territory is decided by LOCATION too.

        Keying the exemption on the day-file grammar alone let a plan rule
        reach any file inside ``JOURNAL/`` whose name did not parse — a typo'd
        date was enough to re-enable plan rules on journal content.
        """
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": file_path,
                "content": "That migration took 4 hours of work.",
            },
        }
        assert handler.matches(hook_input) is False

    def test_still_matches_plan_document_in_same_folder(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Control: the plan document beside the journal is still enforced."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/00190-x/PLAN.md",
                "content": "**Estimated Effort**: 2 hours",
            },
        }
        assert handler.matches(hook_input) is True

    def test_still_matches_non_dayfile_markdown_in_plan_folder(
        self, handler: PlanTimeEstimatesHandler
    ) -> None:
        """Control: supporting docs remain in scope — only day-files are exempt."""
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "/workspace/CLAUDE/Plan/00190-x/BRAINSTORM.md",
                "content": "**Estimated Effort**: 2 hours",
            },
        }
        assert handler.matches(hook_input) is True


_PLAN_PATH = "/workspace/CLAUDE/Plan/00146-x/PLAN.md"


def _write(content: str) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": _PLAN_PATH, "content": content}}


class TestBehaviourParameterDurations:
    """N755: a short-unit duration stating a parameter is not a schedule estimate."""

    @pytest.fixture
    def handler(self) -> PlanTimeEstimatesHandler:
        """Create handler instance."""
        return PlanTimeEstimatesHandler()

    @pytest.mark.parametrize(
        "sentence",
        [
            "Task 2.4: switch sign-in after a fuzzy cooldown of about 8 minutes plus jitter",
            "a usage-limited session switches sign-in after a fuzzy cooldown of 8 minutes plus jitter",
            "the cache TTL is 30 minutes",
            "TTL 24 hours",
            "cache expires after 1 hour",
            "retry every 30 seconds",
            "retry with a 5 second backoff",
            "a 5 minute timeout",
            "the window is 2 hours",
            "poll every 10 minutes",
            "Use `max_age_days: 30` for the cleanup",
            "Set `timeout: 30 seconds` in the config",
            "Add `poll_interval=5 minutes` to the settings",
            "Implement 30 day TTL cache for API responses",
            "Configure 30 day retention policy for user data",
        ],
    )
    def test_behaviour_parameter_passes(
        self, handler: PlanTimeEstimatesHandler, sentence: str
    ) -> None:
        """A minute/second/hour figure governed by a parameter word is not an estimate."""
        assert handler.matches(_write(sentence)) is False

    @pytest.mark.parametrize(
        "sentence",
        [
            "this will take 3 days",
            "estimated effort: 2 weeks",
            "ETA: 5 days",
            "ETA 2 weeks",
            "Duration: 1 day",
            "Phase 2 takes 3 hours",
            "Phase 2 takes about 4 hours",
            "should take about 2 days",
            "~4h of work",
            "~4h",
            "allow 30 minutes for review",
            "timeout for this task: 2 days",
            "the timeout for this task is about 3 hours",
            "cache work: allow 2 hours for the TTL change",
            "the cache refactor takes about 3 hours",
            "the session timeout work needs about 2 hours",
            "TTL work: 2 days",
            "the retry handling needs about 3 days",
            "the sign-in switch needs about 8 minutes of cooldown",
            "Phase 2: retry handling (3 days)",
            "Total: 3 days (retry, backoff)",
            "| Backoff tuning | about 2 days |",
            "## Backoff tuning needs about 2 hours",
            "the poll refactor requires 2 weeks",
            "the retry logic and the tests need about 3 days",
            "the cooldown needs about 3 days",
            "the cooldown work takes about 4 hours",
            "cooldown of 8 minutes, and the rest needs about 3 days",
            "the retry handling needs about 3 hours",
            "ready in about 3 days (cache TTL)",
            "2 person-days for the cache window",
            "`timeout: 30 seconds` takes 3 days",
            "`estimate: 3 days`",
            "`max_age_days: 30` and it takes about 2 days",
            "Reserve 2 hours for the cooldown change",
            "TTL change done in 3 days",
            "retry every 30 seconds, about 2 days of effort",
            # Review of PR 534: a backticked estimate key is not a config parameter.
            "`Total: 3 days`",
            "`timeline: 2 weeks`",
            "`Overall: 2 weeks`",
            "`time: 3 days`",
            "`cost: 4 hours`",
            "`phase: 3 days`",
            "`step_1: ~4h`",
            # Review of PR 534: budget verbs are effort words wherever they appear.
            "set aside a 2 hour timeout for the migration",
            "Reserve a 4 hour window to write the docs",
            "Expect a 3 hour delay before we finish coding",
            "Plan for a 2 hour cooldown while we port it",
            "Give it a 3 hour window",
            # Review of PR 534: an approximate figure is never a parameter.
            "Port the API client: ~4 hours delay",
            "Code review: ~2 hour window",
            "Code review: about 2 hour window",
            # A parameter key does not excuse a tilde or day-scale value.
            "`cutover_window: ~4h`",
            "`migration_window: 3 days`",
            # Known-denied parameters (fail closed): a budget verb or task phrase is an
            # effort word, so these stay blocked until a follow-up separates them.
            "Allow a 5 minute timeout on the request",
            "Reserve a 5 minute lease on the lock",
            "Backoff for the job: 5 minutes",
        ],
    )
    def test_effort_estimate_still_flags(
        self, handler: PlanTimeEstimatesHandler, sentence: str
    ) -> None:
        """Days or longer, effort words, tables, headings and generic words still block."""
        assert handler.matches(_write(sentence)) is True

    def test_target_completion_date_still_flags(self, handler: PlanTimeEstimatesHandler) -> None:
        """A bare date carries no duration and is never a parameter."""
        assert handler.matches(_write("Target Completion: 2026-06-30 (cooldown)")) is True

    def test_long_line_is_scanned_in_linear_time(self, handler: PlanTimeEstimatesHandler) -> None:
        """A 200 KB line finishes well under a second (no per-duration rescans)."""
        line = "a cooldown needs about 3 minutes, " + "cooldown 5 minutes, " * 10000
        start = time.perf_counter()
        handler.matches(_write(line))
        assert time.perf_counter() - start < scaled_seconds(1.0)
