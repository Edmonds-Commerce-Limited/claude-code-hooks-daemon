"""Tests for the bash safe-mode forcer (Plan 00270).

The handler ships ``enabled: true``, ``mode: block`` and, by owner ruling A3
(Plan 00483), ``only_with_mutator: true``: only a chain containing a mutator
needs a prelude. Tests of the sequencing rules themselves use
``strict_handler`` (``only_with_mutator: false``) so non-mutator commands
exercise them.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.handlers.pre_tool_use.bash_safe_mode import BashSafeModeHandler


def _bash(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    """get_data_layer() is a process-wide singleton (Plan 00116, Decision G).

    Without this, one test's ``mark_disclosed`` for a rule_id + transcript_path
    leaks into a later test that reuses the same pair, turning a genuine
    "first fire" into a stale "already disclosed".
    """
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture
def handler() -> BashSafeModeHandler:
    return BashSafeModeHandler()


@pytest.fixture
def strict_handler() -> BashSafeModeHandler:
    """The handler with ``only_with_mutator: false``: every sequenced command is in scope."""
    strict = BashSafeModeHandler()
    strict._only_with_mutator = False
    return strict


class TestOnlyWithMutatorDefault:
    """Owner ruling A3: the handler speaks only where a mutator is in the command."""

    def test_ships_scoped_to_mutators(self, handler: BashSafeModeHandler) -> None:
        assert handler._only_with_mutator is True

    @pytest.mark.parametrize(
        "command",
        [
            "grep x a; grep y b",
            "cat f && ls",
            "cat f; ls",
            "grep -q pattern file.txt; echo done",
            "git status --short\ngit log --oneline",
        ],
    )
    def test_read_only_chain_is_allowed(self, handler: BashSafeModeHandler, command: str) -> None:
        assert handler.matches(_bash(command)) is False
        assert handler.handle(_bash(command)).decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "rm x; git commit -m x",
            "ls\ngit push origin main",
            "git add -A; git commit -m x",
        ],
    )
    def test_chain_with_a_mutator_still_needs_the_prelude(
        self, handler: BashSafeModeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True
        assert handler.handle(_bash(command)).decision == Decision.DENY

    def test_chain_with_a_mutator_and_a_prelude_is_allowed(
        self, handler: BashSafeModeHandler
    ) -> None:
        assert handler.matches(_bash("set -euo pipefail\nrm x\ngit commit -m x")) is False

    def test_opting_out_restores_the_strict_scope(
        self, strict_handler: BashSafeModeHandler
    ) -> None:
        assert strict_handler.matches(_bash("grep x a; grep y b")) is True


class TestInitialization:
    def test_identity(self, handler: BashSafeModeHandler) -> None:
        assert handler.handler_id == HandlerID.BASH_SAFE_MODE
        assert handler.priority == Priority.BASH_SAFE_MODE
        assert handler.terminal is False

    def test_ships_enabled_and_blocking(self, handler: BashSafeModeHandler) -> None:
        assert handler.get_default_enabled() is True
        assert handler._mode == "block"


class TestMatchesPositive:
    def test_multi_statement_without_prelude(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches(_bash("pytest tests/\ngit commit -m x")) is True

    def test_semicolon_separated(self, strict_handler: BashSafeModeHandler) -> None:
        assert strict_handler.matches(_bash("grep -q pattern file.txt; echo done")) is True

    def test_partial_prelude_still_matches(self, handler: BashSafeModeHandler) -> None:
        # errexit present, pipefail (also required by default) missing.
        assert handler.matches(_bash("set -e\npytest tests/\ngit commit -m x")) is True


class TestMatchesNegative:
    def test_non_bash_tool(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches({"tool_name": "Write", "tool_input": {}}) is False

    def test_empty_command(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches(_bash("")) is False

    def test_single_statement_never_flagged(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches(_bash("ls -la untracked/")) is False

    @pytest.mark.parametrize(
        "command",
        [
            "cat > notes.md <<'EOF'\nnever run x\nEOF",
            "cat > notes.md <<EOF\nnever run x\nEOF",
            "bash <<'EOF'\ncmd1\ncmd2\nEOF",
        ],
    )
    def test_single_heredoc_command_is_one_statement(
        self, handler: BashSafeModeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is False

    def test_heredoc_followed_by_command_is_two_statements(
        self, strict_handler: BashSafeModeHandler
    ) -> None:
        assert strict_handler.matches(_bash("cat > a <<'EOF'\nbody\nEOF\necho x")) is True

    def test_pure_and_chain_is_one_statement(self, handler: BashSafeModeHandler) -> None:
        # `&&`-only chaining IS consumption; split on (";", "\n") yields one
        # statement, below the threshold — BRAINSTORM §4's resolution.
        assert handler.matches(_bash("ruff check src/ && git commit -m x")) is False

    def test_full_prelude_stands_the_handler_down(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches(_bash("set -euo pipefail\npytest tests/\ngit commit -m x")) is False

    def test_prelude_split_across_statements(self, handler: BashSafeModeHandler) -> None:
        command = "set -e\nset -o pipefail\npytest tests/\ngit commit -m x"
        assert handler.matches(_bash(command)) is False

    def test_escape_hatch(self, handler: BashSafeModeHandler) -> None:
        command = 'MUST_SKIP_SAFE_MODE_BECAUSE="diagnostic sweep"; pytest tests/; git commit -m x'
        assert handler.matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "marker",
        [
            "MUST_SKIP_SAFE_MODE_BECAUSE",
            'MUST_SKIP_SAFE_MODE_BECAUSE=""',
            "MUST_SKIP_SAFE_MODE_BECAUSE=",
            'MUST_SKIP_SAFE_MODE_BECAUSE="because"',
            "MUST_SKIP_SAFE_MODE_BECAUSE='n/a'",
        ],
    )
    def test_hatch_without_a_specific_reason_is_not_honoured(
        self, handler: BashSafeModeHandler, marker: str
    ) -> None:
        command = f"{marker}; pytest tests/; git commit -m x"
        assert handler.matches(_bash(command)) is True


class TestConfigurableOptions:
    def test_require_errexit_only(self, handler: BashSafeModeHandler) -> None:
        handler._require = ["errexit"]
        assert handler.matches(_bash("set -e\npytest tests/\ngit commit -m x")) is False

    def test_require_including_nounset(self, strict_handler: BashSafeModeHandler) -> None:
        strict_handler._require = ["errexit", "pipefail", "nounset"]
        assert strict_handler.matches(_bash("set -eo pipefail\na\nb")) is True
        assert strict_handler.matches(_bash("set -euo pipefail\na\nb")) is False

    def test_min_statements_raised(self, strict_handler: BashSafeModeHandler) -> None:
        strict_handler._min_statements = 3
        assert strict_handler.matches(_bash("a\nb")) is False
        assert strict_handler.matches(_bash("a\nb\nc")) is True

    def test_only_with_mutator_spares_pure_diagnostics(self, handler: BashSafeModeHandler) -> None:
        handler._only_with_mutator = True
        assert handler.matches(_bash("grep -q pattern file.txt; echo done")) is False
        assert handler.matches(_bash("pytest tests/\ngit commit -m x")) is True

    def test_exempt_patterns(self, handler: BashSafeModeHandler) -> None:
        handler._exempt_patterns = [r"^make\s"]
        assert handler.matches(_bash("make lint\nmake test")) is False

    def test_malformed_options_fall_back_to_defaults(self, handler: BashSafeModeHandler) -> None:
        handler._require = "not-a-list"
        handler._min_statements = "soon"
        assert handler.matches(_bash("pytest tests/\ngit commit -m x")) is True

    def test_invalid_exempt_patterns_are_rejected_at_load(
        self, handler: BashSafeModeHandler
    ) -> None:
        with pytest.raises(ValueError, match="exempt_patterns"):
            handler._exempt_patterns = {"nope": 1}
        with pytest.raises(ValueError, match="valid regex"):
            handler._exempt_patterns = ["(unclosed"]
        with pytest.raises(ValueError, match="strings"):
            handler._exempt_patterns = [42]


class TestModeProperty:
    def test_inject_is_rejected_naming_the_missing_capability(
        self, handler: BashSafeModeHandler
    ) -> None:
        with pytest.raises(ValueError, match="updatedInput"):
            handler._mode = "inject"

    def test_unknown_mode_is_rejected(self, handler: BashSafeModeHandler) -> None:
        with pytest.raises(ValueError, match="mode"):
            handler._mode = "yolo"

    def test_warn_and_block_are_accepted(self, handler: BashSafeModeHandler) -> None:
        handler._mode = "block"
        assert handler._mode == "block"
        handler._mode = "warn"
        assert handler._mode == "warn"


class TestHandleWarnMode:
    @pytest.fixture
    def handler(self) -> BashSafeModeHandler:
        warn_handler = BashSafeModeHandler()
        warn_handler._mode = "warn"
        return warn_handler

    def test_warn_allows_with_guidance(self, handler: BashSafeModeHandler) -> None:
        result = handler.handle(_bash("pytest tests/\ngit commit -m x"))
        assert result.decision == Decision.ALLOW
        assert result.context
        assert result.guidance is not None
        assert "MUST_SKIP_SAFE_MODE_BECAUSE" in result.guidance

    def test_message_names_only_the_missing_flags(self, handler: BashSafeModeHandler) -> None:
        result = handler.handle(_bash("set -e\npytest tests/\ngit commit -m x"))
        assert result.guidance is not None
        assert "pipefail" in result.guidance
        assert "errexit" not in "".join(result.context or [])

    def test_guidance_teaches_the_blind_spots(self, handler: BashSafeModeHandler) -> None:
        result = handler.handle(_bash("pytest tests/\ngit commit -m x"))
        guidance = result.guidance or ""
        assert "if" in guidance
        assert "&&" in guidance
        assert "local x=$(fail)" in guidance
        assert "SIGPIPE" in guidance

    def test_clean_command_allows_silently(self, handler: BashSafeModeHandler) -> None:
        result = handler.handle(_bash("set -euo pipefail\npytest tests/\ngit commit -m x"))
        assert result.decision == Decision.ALLOW
        assert not result.context


class TestHandleBlockMode:
    def test_block_denies(self, handler: BashSafeModeHandler) -> None:
        handler._mode = "block"
        result = handler.handle(_bash("pytest tests/\ngit commit -m x"))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "pipefail" in result.reason

    def test_block_denies_leads_with_rule_id(self, handler: BashSafeModeHandler) -> None:
        handler._mode = "block"
        result = handler.handle(_bash("pytest tests/\ngit commit -m x"))
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.BASH_SAFE_MODE_PRELUDE_MISSING}]")


class TestBashSafeModeDisclosureLadder:
    """Verbose-first / terse-after per-agent disclosure ladder, block mode only."""

    @pytest.fixture
    def handler(self) -> BashSafeModeHandler:
        handler = BashSafeModeHandler()
        handler._mode = "block"
        return handler

    def _hook_input(self, command: str, transcript_path: str | None = None) -> dict[str, Any]:
        hook_input = _bash(command)
        if transcript_path is not None:
            hook_input["transcript_path"] = transcript_path
        return hook_input

    def test_first_fire_for_agent_is_verbose(self, handler: BashSafeModeHandler) -> None:
        result = handler.handle(
            self._hook_input("pytest tests/\ngit commit -m x", "/tmp/agent-a/transcript.jsonl")
        )
        assert result.reason is not None
        assert "blind spots" in result.reason.lower()

    def test_second_fire_for_same_agent_is_terse(self, handler: BashSafeModeHandler) -> None:
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("pytest tests/\ngit commit -m x", transcript_path))
        result = handler.handle(self._hook_input("ruff check .\ngit push", transcript_path))
        assert result.reason is not None
        assert "blind spots" not in result.reason.lower()
        assert result.reason.startswith(f"BLOCKED [{RuleID.BASH_SAFE_MODE_PRELUDE_MISSING}]")

    def test_missing_transcript_path_fails_toward_verbose_every_time(
        self, handler: BashSafeModeHandler
    ) -> None:
        hook_input = self._hook_input("pytest tests/\ngit commit -m x")
        first = handler.handle(hook_input)
        second = handler.handle(hook_input)
        assert first.reason is not None
        assert second.reason is not None
        assert "blind spots" in first.reason.lower()
        assert "blind spots" in second.reason.lower()


class TestBashSafeModeGetRules:
    """get_rules() declares the single block-mode Rule (Plan 00116)."""

    @pytest.fixture
    def handler(self) -> BashSafeModeHandler:
        return BashSafeModeHandler()

    def test_returns_one_rule(self, handler: BashSafeModeHandler) -> None:
        rules = handler.get_rules()
        assert len(rules) == 1
        assert all(isinstance(rule, Rule) for rule in rules)

    def test_rule_id_matches_constant(self, handler: BashSafeModeHandler) -> None:
        rules = handler.get_rules()
        assert rules[0].rule_id == RuleID.BASH_SAFE_MODE_PRELUDE_MISSING

    def test_rule_has_non_empty_verbose(self, handler: BashSafeModeHandler) -> None:
        rules = handler.get_rules()
        assert rules[0].verbose


class TestFalsePositiveShapesFrom00268:
    """Every §6 shape is an ALLOW decision under the shipped defaults."""

    @pytest.mark.parametrize(
        "command",
        [
            "grep -q pattern file.txt; echo done",
            'cmd > /tmp/out.txt 2>&1; echo "exit=$?"',
            "echo '== section 1 =='; probe-one; echo '== section 2 =='; probe-two",
        ],
    )
    def test_warn_mode_never_stops_the_shape(
        self, handler: BashSafeModeHandler, command: str
    ) -> None:
        handler._mode = "warn"
        result = handler.handle(_bash(command))
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "grep -q pattern file.txt; echo done",
            'cmd > /tmp/out.txt 2>&1; echo "exit=$?"',
            "echo '== section 1 =='; probe-one; echo '== section 2 =='; probe-two",
        ],
    )
    def test_only_with_mutator_never_flags_the_shape(
        self, handler: BashSafeModeHandler, command: str
    ) -> None:
        handler._only_with_mutator = True
        assert handler.matches(_bash(command)) is False


class TestErrexitUnderTheClaudeCodeHarness:
    """N328: the Bash tool runs a command inside an `&&` list, where bash
    ignores errexit, so a top-level `set -e` stops nothing. The guard keeps
    accepting the prelude (pipefail and -u still work) but must not present it
    as protection, and must accept the forms that DO stop on failure."""

    @pytest.mark.parametrize(
        "command",
        [
            "pytest tests/ && git commit -m x",
            "pytest tests/ && git add . && git commit -m x",
            "bash -c 'set -euo pipefail; pytest tests/; git commit -m x'",
            "bash -euo pipefail -c 'pytest tests/; git commit -m x'",
            "bash <<'EOF'\nset -euo pipefail\npytest tests/\ngit commit -m x\nEOF",
            "pytest tests/ || exit 1 && git commit -m x",
        ],
    )
    def test_forms_that_stop_on_failure_are_accepted(
        self, handler: BashSafeModeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is False

    def test_a_declared_prelude_is_still_accepted(self, handler: BashSafeModeHandler) -> None:
        assert handler.matches(_bash("set -euo pipefail\npytest tests/\ngit commit -m x")) is False

    def test_the_deny_message_leads_with_forms_that_stop_on_failure(
        self, handler: BashSafeModeHandler
    ) -> None:
        result = handler.handle(_bash("pytest tests/\ngit commit -m x"))
        assert result.decision == Decision.DENY
        reason = result.reason or ""
        assert reason.index("&&") < reason.index("set -euo pipefail")
        assert "|| exit 1" in reason
        assert "bash -c 'set -euo pipefail" in reason
        assert "does not stop the command" in reason
        assert "current Claude Code Bash tool" in reason

    def test_the_terse_deny_does_not_recommend_a_bare_set_e(
        self, handler: BashSafeModeHandler
    ) -> None:
        hook_input = _bash("pytest tests/\ngit commit -m x")
        hook_input["transcript_path"] = "/tmp/n328/transcript.jsonl"
        handler.handle(hook_input)
        reason = handler.handle(hook_input).reason or ""
        assert "Add: `set -e" not in reason
        assert "bash -c" in reason

    def test_the_rule_fix_leads_with_forms_that_stop_on_failure(
        self, handler: BashSafeModeHandler
    ) -> None:
        fix = handler.get_rules()[0].fix
        assert fix.index("&&") < fix.index("set -euo pipefail")
        assert "bash -c" in fix

    def test_the_blind_spots_state_the_harness_behaviour(
        self, handler: BashSafeModeHandler
    ) -> None:
        rule = handler.get_rules()[0]
        assert "current Claude Code Bash tool" in (rule.verbose or "")
        warn = BashSafeModeHandler()
        warn._mode = "warn"
        guidance = warn.handle(_bash("pytest tests/\ngit commit -m x")).guidance or ""
        assert "current Claude Code Bash tool" in guidance
        assert "already stands down when a prelude is present" not in guidance

    def test_resident_guidance_does_not_sell_the_prelude_as_protection(
        self, handler: BashSafeModeHandler
    ) -> None:
        guidance = handler.get_claude_md() or ""
        assert "current Claude Code Bash tool" in guidance
        assert "**Fix when blocked**: put `set -euo pipefail`" not in guidance
        assert "bash -c 'set -euo pipefail" in guidance


class TestResidentGuidance:
    def test_get_claude_md_is_present_and_teaches(self, handler: BashSafeModeHandler) -> None:
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "opt out" in guidance
        assert "set -euo pipefail" in guidance
        assert "errexit" in guidance
        assert "local x=$(fail)" in guidance

    def test_acceptance_tests_exist(self, handler: BashSafeModeHandler) -> None:
        assert handler.get_acceptance_tests()


class TestAcceptanceTestFixturesMatchThisProjectsRealConfig:
    """Plan 00295 Task 3.9: this project's own hooks-daemon.yaml configures
    ``only_with_mutator: true`` -- an acceptance-test fixture with no
    mutator statement never reaches the advisory branch under that config,
    so its declared ``expected_message_patterns`` cannot match what a real
    acceptance run against this repo actually produces.
    """

    def test_the_advisory_fixture_still_fires_under_only_with_mutator(
        self, handler: BashSafeModeHandler
    ) -> None:
        handler._mode = "warn"
        handler._only_with_mutator = True
        tests = handler.get_acceptance_tests()
        fixture = next(t for t in tests if "without a prelude" in t.title)

        result = handler.handle(_bash(fixture.command))

        context_text = "\n".join(result.context or [])
        for pattern in fixture.expected_message_patterns:
            assert pattern in context_text, (
                f"pattern {pattern!r} does not match the reason this project's "
                f"real only_with_mutator=True config actually produces: "
                f"{context_text!r}"
            )


class TestModeAwareAcceptanceTests:
    """The acceptance fixtures follow the configured mode (block vs warn)."""

    @staticmethod
    def _block_handler() -> BashSafeModeHandler:
        block = BashSafeModeHandler()
        block._mode = "block"
        return block

    def test_block_mode_unprefixed_sequence_expects_deny(self) -> None:
        from claude_code_hooks_daemon.core import TestType

        fixture = next(
            t
            for t in self._block_handler().get_acceptance_tests()
            if "without a prelude" in t.title
        )
        assert fixture.expected_decision == Decision.DENY
        assert fixture.test_type == TestType.BLOCKING
        assert fixture.expected_message_patterns == [r"errexit", r"pipefail"]
        assert "only_with_mutator: true" not in fixture.description

    def test_block_mode_unprefixed_fixture_really_denies(self) -> None:
        block = self._block_handler()
        fixture = next(t for t in block.get_acceptance_tests() if "without a prelude" in t.title)
        result = block.handle(_bash(fixture.command))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        for pattern in fixture.expected_message_patterns:
            assert pattern in result.reason

    def test_default_handler_unprefixed_sequence_expects_deny(
        self, handler: BashSafeModeHandler
    ) -> None:
        fixture = next(t for t in handler.get_acceptance_tests() if "without a prelude" in t.title)
        assert fixture.expected_decision == Decision.DENY

    def test_warn_mode_unprefixed_sequence_still_expects_allow(
        self, handler: BashSafeModeHandler
    ) -> None:
        handler._mode = "warn"
        fixture = next(t for t in handler.get_acceptance_tests() if "without a prelude" in t.title)
        assert fixture.expected_decision == Decision.ALLOW

    @pytest.mark.parametrize("mode", ["warn", "block"])
    def test_prelude_and_and_chain_fixtures_allow_in_both_modes(self, mode: str) -> None:
        current = BashSafeModeHandler()
        current._mode = mode
        tests = current.get_acceptance_tests()
        chain = next(t for t in tests if "&&" in t.title)
        prelude = next(t for t in tests if "prelude is silent" in t.title)
        for fixture in (chain, prelude):
            assert fixture.expected_decision == Decision.ALLOW
            assert not current.matches(_bash(fixture.command))


class TestCompoundCommandSyntaxIsNotSequencing:
    """N339: fully gated groups and loops must not be read as ungated sequences."""

    @pytest.mark.parametrize(
        "command",
        [
            'cd X && mkdir -p d && { ./qa.bash > d/o.txt 2>&1 && echo "exit=0" || echo "exit=$?"; }',
            "cd X && for b in a b c; do git -C x/$b rev-parse HEAD || exit 1; done",
            "while read -r l; do echo $l || exit 1; done < f",
            "if test -f x; then echo y || exit 1; fi",
            "case $x in a) foo;; b) bar;; esac",
        ],
    )
    def test_gated_compound_command_is_allowed(
        self, strict_handler: BashSafeModeHandler, command: str
    ) -> None:
        assert strict_handler.matches(_bash(command)) is False
        assert strict_handler.handle(_bash(command)).decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "for x in y; do a; b; done",
            "{ a; b; }",
            "if c; then a; b; fi",
            "cd X && for b in a b; do git rev-parse $b || exit 1; done; echo done",
            "for x in $(ls); do a; b; done",
            "a; done",
        ],
    )
    def test_ungated_sequencing_inside_a_compound_command_still_denies(
        self, strict_handler: BashSafeModeHandler, command: str
    ) -> None:
        assert strict_handler.matches(_bash(command)) is True
        assert strict_handler.handle(_bash(command)).decision == Decision.DENY

    def test_compound_acceptance_fixture_allows(self, handler: BashSafeModeHandler) -> None:
        fixture = next(t for t in handler.get_acceptance_tests() if "compound" in t.title)
        assert fixture.expected_decision == Decision.ALLOW
        assert not handler.matches(_bash(fixture.command))


class TestCodeModeCdPrefix:
    """Code Mode runs `cd '<dir>' && <cmd>`: the prefix never changes the verdict."""

    @pytest.mark.parametrize("directory", ["/repo", "/repo/with space"])
    @pytest.mark.parametrize(
        "command",
        ["git commit -m x", "pytest tests/", "ls -la", "git status --short"],
    )
    def test_a_single_command_stays_allowed(
        self, strict_handler: BashSafeModeHandler, directory: str, command: str
    ) -> None:
        prefixed = _bash(f"cd '{directory}' && {command}")
        assert strict_handler.matches(prefixed) is False
        assert strict_handler.handle(prefixed).decision == Decision.ALLOW

    @pytest.mark.parametrize("directory", ["/repo", "/repo/with space"])
    @pytest.mark.parametrize(
        "command",
        ["pytest tests/; git commit -m x", "grep x a; grep y b"],
    )
    def test_an_ungated_sequence_is_denied_with_or_without_the_prefix(
        self, strict_handler: BashSafeModeHandler, directory: str, command: str
    ) -> None:
        assert strict_handler.handle(_bash(command)).decision == Decision.DENY
        prefixed = _bash(f"cd '{directory}' && {command}")
        assert strict_handler.handle(prefixed).decision == Decision.DENY
        assert (
            strict_handler.handle(prefixed).rule == strict_handler.handle(_bash(command)).rule
        )

    @pytest.mark.parametrize("directory", ["/repo", "/repo/with space"])
    @pytest.mark.parametrize("command", ["pytest tests/; git commit -m x"])
    def test_default_config_judges_a_mutator_behind_the_prefix_like_the_bare_command(
        self, handler: BashSafeModeHandler, directory: str, command: str
    ) -> None:
        bare = handler.handle(_bash(command))
        prefixed = handler.handle(_bash(f"cd '{directory}' && {command}"))
        assert bare.decision == Decision.DENY
        assert prefixed.decision == bare.decision
        assert prefixed.rule == bare.rule

    @pytest.mark.parametrize("directory", ["/repo/set -e", "/repo/git commit; ls"])
    def test_a_guard_trigger_inside_the_directory_name_is_allowed(
        self, strict_handler: BashSafeModeHandler, directory: str
    ) -> None:
        assert strict_handler.handle(_bash(f"cd '{directory}' && ls")).decision == Decision.ALLOW
