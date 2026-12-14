"""Tests for AncestryPreservingMergeHandler (Plan 00207).

A squash merge collapses N commits into one new commit on the target, and a
rebase merge replays them as new commits with new shas. In both cases the
branch's original commits never become ancestors of the target, so
`git branch -d` refuses the branch permanently even though its content is
fully upstream. This handler blocks the three ancestry-severing spellings
that fire from a Bash tool call: `git merge --squash`, `gh pr merge --squash`
and `gh pr merge --rebase`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import commit_content, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.claude_md_injector import COMMIT_MESSAGE_GENERATED
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.project_layout import ProjectLayout
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.handlers.pre_tool_use.ancestry_preserving_merge import (
    AncestryPreservingMergeHandler,
)


def _bash(command: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker():
    """Reset the shared DaemonDataLayer singleton around every test (Plan 00116)."""
    reset_data_layer()
    yield
    reset_data_layer()


class TestInitialisation:
    """Handler identity: name, priority, terminal flag, config key."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_config_key(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.config_key == "ancestry_preserving_merge"

    def test_priority_in_safety_band(self, handler: AncestryPreservingMergeHandler) -> None:
        # Plan 00207: "priority in the 10-20 safety band alongside destructive_git"
        assert 10 <= handler.priority <= 20

    def test_not_terminal(self, handler: AncestryPreservingMergeHandler) -> None:
        """`mode: warn` returns ALLOW, and a terminal ALLOW ends the chain.

        The chain breaks on ANY terminal match whatever it decided, so a
        terminal handler here would silently disable every higher-numbered
        handler for that command whenever warn mode allowed one through.
        Denying is unaffected: core/chain.py keeps the most restrictive
        decision seen, so a non-terminal deny still denies.
        """
        assert handler.terminal is False

    def test_default_mode_is_block(self, handler: AncestryPreservingMergeHandler) -> None:
        assert hasattr(handler, "_mode")
        assert handler._mode == "block"


class TestMatchesGitMergeSquash:
    """git merge --squash — the direct case."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_squash_flag_before_branch(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git merge --squash feature-branch")) is True

    def test_squash_flag_after_branch(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git merge feature-branch --squash")) is True

    def test_case_insensitive(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("GIT MERGE --SQUASH feature-branch")) is True

    def test_in_command_chain(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git fetch && git merge --squash feature-branch")) is True


class TestMatchesGitMergeSquashEvasion:
    """Plan 00202 evasion spellings: global options + line continuation."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_git_dash_c_global_option(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git -C /workspace merge --squash feature")) is True

    def test_no_pager_global_option(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git --no-pager merge --squash feature")) is True

    def test_trailing_backslash_line_continuation(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        assert handler.matches(_bash("git \\\n  merge --squash feature-branch")) is True

    def test_dash_c_plus_line_continuation(self, handler: AncestryPreservingMergeHandler) -> None:
        assert (
            handler.matches(_bash("git \\\n  -C /workspace \\\n  merge --squash feature-branch"))
            is True
        )


class TestMatchesGhPrMergeSquash:
    """gh pr merge --squash."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_squash_flag(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("gh pr merge --squash 123")) is True

    def test_squash_flag_after_number(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("gh pr merge 123 --squash")) is True

    def test_case_insensitive(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("GH PR MERGE --SQUASH 123")) is True


class TestMatchesGhPrMergeRebase:
    """gh pr merge --rebase — the case that widened this plan's scope."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_rebase_flag(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("gh pr merge --rebase 123")) is True

    def test_rebase_flag_after_number(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("gh pr merge 123 --rebase")) is True

    def test_case_insensitive(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("GH PR MERGE --REBASE 123")) is True


class TestFalsePositivesStayAllowed:
    """Every command Success Criteria says must stay ALLOWED."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_plain_git_merge(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git merge feature-branch")) is False

    def test_git_merge_no_ff(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git merge --no-ff feature-branch")) is False

    def test_gh_pr_merge_merge_flag(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("gh pr merge --merge 123")) is False

    def test_local_git_rebase_onto_main(self, handler: AncestryPreservingMergeHandler) -> None:
        # A LOCAL rebase preserves ancestry once merged with --no-ff; it is the
        # REBASE MERGE integration button that severs it, not this command.
        assert handler.matches(_bash("git rebase main")) is False

    def test_word_squash_in_commit_message(self, handler: AncestryPreservingMergeHandler) -> None:
        hook_input = _bash('git commit -m "squash these debug prints later"')
        assert handler.matches(hook_input) is False

    def test_word_rebase_in_commit_message(self, handler: AncestryPreservingMergeHandler) -> None:
        hook_input = _bash('git commit -m "rebase workflow notes"')
        assert handler.matches(hook_input) is False

    def test_word_squash_in_filename(self, handler: AncestryPreservingMergeHandler) -> None:
        hook_input = _bash("git add docs/squash-and-rebase-notes.md")
        assert handler.matches(hook_input) is False

    def test_git_status(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("git status")) is False

    def test_non_bash_tool(self, handler: AncestryPreservingMergeHandler) -> None:
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": "test.sh", "content": "git merge --squash x"},
        }
        assert handler.matches(hook_input) is False

    def test_empty_command(self, handler: AncestryPreservingMergeHandler) -> None:
        assert handler.matches(_bash("")) is False

    def test_none_command(self, handler: AncestryPreservingMergeHandler) -> None:
        hook_input = {"tool_name": "Bash", "tool_input": {"command": None}}
        assert handler.matches(hook_input) is False


class TestMentionsAreDataNotCommands:
    """N405: text that only names a squash/rebase merge is not one."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    @pytest.mark.parametrize(
        "command",
        [
            'git commit -m "never use gh pr merge --squash"',
            "git commit -m 'git merge --squash is blocked here'",
            "grep -rn 'git merge --squash' docs/",
            "echo 'gh pr merge --rebase is blocked here'",
            'echo "git merge --squash feature-branch"',
            'echo "gh pr merge --squash 123"',
            "cat <<'EOF'\nnever run gh pr merge --squash 12\nEOF",
            "git commit -F - <<'EOF'\nDocument git merge --squash\nEOF",
            "git commit -m \"$(cat <<'EOF'\nwhy gh pr merge --rebase is out\nEOF\n)\"",
        ],
    )
    def test_mention_is_allowed(
        self, handler: AncestryPreservingMergeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git merge --squash feature",
            "git fetch && gh pr merge 5 --rebase",
            "echo done; git merge --squash feature",
            'git commit -m "x" && git merge --squash feature',
            "bash <<'EOF'\ngit merge --squash feature\nEOF",
            "bash -c 'git merge --squash feature'",
            "cat <<'EOF' | bash\ngh pr merge --rebase 5\nEOF",
            "sudo git merge --squash feature",
            "git -C /w merge --squash feature",
            "if true; then git merge --squash feature; fi",
            "eval 'gh pr merge 5 --squash'",
            "f() { git merge --squash x; }; f",
            "function f { gh pr merge 5 --rebase; }; f",
            "f() ( git merge --squash x ); f",
        ],
    )
    def test_real_command_still_denies(
        self, handler: AncestryPreservingMergeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True


class TestNoEscapeHatch:
    """Issue #629 removed MUST_SQUASH_BECAUSE: no squash route has a bypass."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    @pytest.mark.parametrize(
        "command",
        [
            'MUST_SQUASH_BECAUSE="platform mandates squash-only merging"; '
            "git merge --squash feature-branch",
            'MUST_SQUASH_BECAUSE="platform mandates rebase-only merging"; gh pr merge --rebase 123',
            'MUST_SQUASH_BECAUSE="tidy"; git rebase --autosquash main',
        ],
    )
    def test_former_hatch_no_longer_bypasses(
        self, handler: AncestryPreservingMergeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True

    def test_reason_does_not_offer_a_hatch(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert "MUST_SQUASH_BECAUSE" not in (result.reason or "")

    def test_guidance_does_not_offer_a_hatch(self, handler: AncestryPreservingMergeHandler) -> None:
        assert "MUST_SQUASH_BECAUSE" not in (handler.get_claude_md() or "")

    @pytest.mark.parametrize(
        "command",
        [
            "git merge --squash feature-branch",
            "gh pr merge --squash 123",
            "git rebase --autosquash main",
        ],
    )
    def test_variable_in_the_environment_still_refuses(
        self,
        handler: AncestryPreservingMergeHandler,
        command: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MUST_SQUASH_BECAUSE", "reason")
        assert handler.matches(_bash(command)) is True
        assert handler.handle(_bash(command)).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'MUST_SQUASH_BECAUSE="x" git merge --squash feature-branch',
            'MUST_SQUASH_BECAUSE="x"; gh pr merge --squash 123',
            'MUST_SQUASH_BECAUSE="x"; git rebase --autosquash main',
        ],
    )
    def test_variable_in_the_command_still_denies(
        self, handler: AncestryPreservingMergeHandler, command: str
    ) -> None:
        result = handler.handle(_bash(command))
        assert result.decision == Decision.DENY
        assert "MUST_SQUASH_BECAUSE" not in (result.reason or "")


class TestHandleBlockMode:
    """handle() in the default 'block' mode."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_returns_deny(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert result.decision == Decision.DENY

    def test_reason_explains_ancestry_not_style(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert result.reason is not None
        assert "ancestor" in result.reason.lower()
        assert "branch -d" in result.reason

    def test_reason_names_no_ff_alternative(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert result.reason is not None
        assert "--no-ff" in result.reason

    @pytest.mark.parametrize(
        ("command", "rule_id"),
        [
            ("git merge --squash feature-branch", RuleID.GIT_MERGE_SQUASH),
            ("gh pr merge --squash 123", RuleID.GH_PR_MERGE_SQUASH),
            ("gh pr merge --rebase 123", RuleID.GH_PR_MERGE_REBASE),
        ],
    )
    def test_the_deny_carries_the_rule_it_matched(
        self, handler: AncestryPreservingMergeHandler, command: str, rule_id: str
    ) -> None:
        """N393: the verdict log records which of the three rules denied."""
        result = handler.handle(_bash(command))
        assert result.decision == Decision.DENY
        assert result.rule == rule_id

    def test_gh_pr_merge_squash_reason(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("gh pr merge --squash 123"))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "squash" in result.reason.lower()

    def test_gh_pr_merge_rebase_reason(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("gh pr merge --rebase 123"))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "rebase" in result.reason.lower()


class TestHandleWarnMode:
    """handle() in 'warn' mode: advisory only, never denies."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        handler = AncestryPreservingMergeHandler()
        handler._mode = "warn"
        return handler

    def test_returns_allow(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert result.decision == Decision.ALLOW

    def test_guidance_present(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(_bash("git merge --squash feature-branch"))
        assert result.guidance is not None
        assert "ancestor" in result.guidance.lower()

    def test_matches_unaffected_by_mode(self) -> None:
        block_handler = AncestryPreservingMergeHandler()
        warn_handler = AncestryPreservingMergeHandler()
        warn_handler._mode = "warn"

        hook_input = _bash("git merge --squash feature-branch")
        assert block_handler.matches(hook_input) == warn_handler.matches(hook_input)


class TestGetClaudeMd:
    def test_returns_content(self) -> None:
        handler = AncestryPreservingMergeHandler()
        content = handler.get_claude_md()
        assert content is not None

    def test_mentions_ancestry_not_style_opinion(self) -> None:
        handler = AncestryPreservingMergeHandler()
        content = handler.get_claude_md() or ""
        assert "ancestor" in content.lower() or "ancestry" in content.lower()

    def test_documents_web_ui_non_goal(self) -> None:
        """Plan 00207 Non-Goals: must not imply coverage of web-UI squash merges."""
        handler = AncestryPreservingMergeHandler()
        content = handler.get_claude_md() or ""
        assert "web" in content.lower()

    def test_documents_every_route_and_the_push_guard(self) -> None:
        content = AncestryPreservingMergeHandler().get_claude_md() or ""
        for phrase in ("--autosquash", "--fixup", "reset --soft", "--ff-only", "git push"):
            assert phrase in content
        assert "allow_direct_commits" in content


class TestGetRules:
    """get_rules() declares one Rule per route (Decision B, issue #629)."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def test_returns_eleven_rules(self, handler: AncestryPreservingMergeHandler) -> None:
        rules = handler.get_rules()
        assert len(rules) == 12
        assert all(isinstance(rule, Rule) for rule in rules)

    def test_rule_ids_match_constants(self, handler: AncestryPreservingMergeHandler) -> None:
        expected = {
            RuleID.GIT_MERGE_SQUASH,
            RuleID.GH_PR_MERGE_SQUASH,
            RuleID.GH_PR_MERGE_REBASE,
            RuleID.GIT_REBASE_SQUASH,
            RuleID.GIT_COMMIT_SQUASH,
            RuleID.GIT_RESET_SQUASH,
            RuleID.GIT_MERGE_FF_DEFAULT,
            RuleID.GIT_PUSH_NON_MERGE_DEFAULT,
            RuleID.GIT_REAPPLY_DEFAULT,
            RuleID.GIT_PUSH_RELANDED_TOPIC,
            RuleID.FORGE_LINEAR_SETTING,
            RuleID.GH_API_DEFAULT_REF_WRITE,
        }
        actual = {rule.rule_id for rule in handler.get_rules()}
        assert actual == expected

    def test_every_rule_has_non_empty_verbose(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        for rule in handler.get_rules():
            assert rule.verbose


class TestDisclosureLadder:
    """Verbose-first / terse-after per-agent disclosure ladder (Plan 00116)."""

    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    def _hook_input(self, command: str, transcript_path: str) -> dict:
        return {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "transcript_path": transcript_path,
        }

    def test_deny_leads_with_rule_id(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(
            self._hook_input("git merge --squash feature", "/tmp/agent-a/transcript.jsonl")
        )
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.GIT_MERGE_SQUASH}]")

    def test_first_fire_is_verbose(self, handler: AncestryPreservingMergeHandler) -> None:
        result = handler.handle(
            self._hook_input("git merge --squash feature", "/tmp/agent-a/transcript.jsonl")
        )
        assert result.reason is not None
        assert "WHY THIS MATTERS" in result.reason

    def test_second_fire_same_rule_same_agent_is_terse(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("git merge --squash feature", transcript_path))
        result = handler.handle(self._hook_input("git merge --squash other", transcript_path))
        assert result.reason is not None
        assert "WHY THIS MATTERS" not in result.reason
        assert "Fix:" in result.reason

    def test_different_rule_same_agent_is_independently_verbose(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        transcript_path = "/tmp/agent-a/transcript.jsonl"
        handler.handle(self._hook_input("git merge --squash feature", transcript_path))
        result = handler.handle(self._hook_input("gh pr merge --squash 123", transcript_path))
        assert result.reason is not None
        assert "WHY THIS MATTERS" in result.reason

    def test_different_agent_is_independently_verbose(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        handler.handle(
            self._hook_input("git merge --squash feature", "/tmp/agent-a/transcript.jsonl")
        )
        result = handler.handle(
            self._hook_input("git merge --squash feature", "/tmp/agent-b/transcript.jsonl")
        )
        assert result.reason is not None
        assert "WHY THIS MATTERS" in result.reason

    def test_missing_transcript_path_fails_toward_verbose_every_time(
        self, handler: AncestryPreservingMergeHandler
    ) -> None:
        hook_input = _bash("git merge --squash feature")
        first = handler.handle(hook_input)
        second = handler.handle(hook_input)
        assert first.reason is not None
        assert second.reason is not None
        assert "WHY THIS MATTERS" in first.reason
        assert "WHY THIS MATTERS" in second.reason


class TestGetAcceptanceTests:
    def test_block_mode_returns_deny_tests(self) -> None:
        handler = AncestryPreservingMergeHandler()
        tests = handler.get_acceptance_tests()
        deny_tests = [t for t in tests if t.expected_decision == Decision.DENY]
        assert len(deny_tests) >= 3

    def test_includes_allow_case(self) -> None:
        """False-positive coverage: at least one test must expect ALLOW."""
        handler = AncestryPreservingMergeHandler()
        tests = handler.get_acceptance_tests()
        allow_tests = [t for t in tests if t.expected_decision == Decision.ALLOW]
        assert len(allow_tests) >= 1

    def test_warn_mode_returns_allow_tests(self) -> None:
        handler = AncestryPreservingMergeHandler()
        handler._mode = "warn"
        tests = handler.get_acceptance_tests()
        assert all(t.expected_decision == Decision.ALLOW for t in tests)


# ---------------------------------------------------------------------------
# Issue #629: every squash route, fast-forward landings, and the push guard.
# ---------------------------------------------------------------------------


def _bash_in(command: str, cwd: Path) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _identity(repo: Path) -> None:
    run_git(repo, "config", "user.email", "t@t")
    run_git(repo, "config", "user.name", "tester")
    run_git(repo, "config", "commit.gpgsign", "false")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone on `main` in sync with a bare `origin` (origin/HEAD set)."""
    seed = tmp_path / "seed"
    seed.mkdir()
    run_git(seed, "init", "-b", "main")
    _identity(seed)
    commit_content(seed, "root")
    bare = tmp_path / "remote.git"
    run_git(tmp_path, "clone", "--bare", str(seed), str(bare))
    work = tmp_path / "work"
    run_git(tmp_path, "clone", str(bare), str(work))
    _identity(work)
    return work


class TestSquashRoutesDeny:
    @pytest.fixture
    def handler(self) -> AncestryPreservingMergeHandler:
        return AncestryPreservingMergeHandler()

    @pytest.mark.parametrize(
        ("command", "rule_id"),
        [
            ("git rebase --autosquash main", RuleID.GIT_REBASE_SQUASH),
            ("GIT_SEQUENCE_EDITOR=true git rebase -i main", RuleID.GIT_REBASE_SQUASH),
            ("git -c sequence.editor=true rebase -i main", RuleID.GIT_REBASE_SQUASH),
            ("git commit --fixup=abc123", RuleID.GIT_COMMIT_SQUASH),
            ("git commit --squash abc123", RuleID.GIT_COMMIT_SQUASH),
            ("git reset --soft HEAD~3 && git commit -m one", RuleID.GIT_RESET_SQUASH),
        ],
    )
    def test_route_is_denied_with_its_rule(
        self, handler: AncestryPreservingMergeHandler, command: str, rule_id: str
    ) -> None:
        assert handler.matches(_bash(command)) is True
        result = handler.handle(_bash(command))
        assert result.decision == Decision.DENY
        assert result.rule == rule_id

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main",
            "git rebase --exec 'make test' main",
            "git commit -m 'plain'",
            "git reset HEAD a.py && git commit -m one",
            "echo git commit --fixup=abc",
        ],
    )
    def test_ordinary_commands_stay_allowed(
        self, handler: AncestryPreservingMergeHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is False

    def test_warn_mode_allows_a_route(self) -> None:
        handler = AncestryPreservingMergeHandler()
        handler._mode = "warn"
        result = handler.handle(_bash("git rebase --autosquash main"))
        assert result.decision == Decision.ALLOW


class TestResetToAnotherCommit:
    def test_bare_soft_reset_on_main_is_denied(self, clone: Path) -> None:
        commit_content(clone, "two")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in("git reset --soft HEAD~1", clone)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).rule == RuleID.GIT_RESET_SQUASH

    def test_bare_soft_reset_on_a_topic_branch_is_denied(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "two")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in("git reset --soft HEAD~1", clone)
        assert handler.handle(hook_input).rule == RuleID.GIT_RESET_SQUASH

    def test_mode_less_reset_to_a_branch_name_is_denied(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "two")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in("git reset origin/main", clone)
        assert handler.handle(hook_input).rule == RuleID.GIT_RESET_SQUASH

    @pytest.mark.parametrize(
        "command", ["git reset", "git reset HEAD", "git reset -- a.txt", "git reset main"]
    )
    def test_resets_that_move_no_tip_are_allowed(self, clone: Path, command: str) -> None:
        handler = AncestryPreservingMergeHandler()
        assert handler.matches(_bash_in(command, clone)) is False

    def test_reset_of_a_path_named_like_a_branch_is_allowed(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "two")
        (clone / "main").write_text("x\n", encoding="utf-8")
        handler = AncestryPreservingMergeHandler()
        assert handler.matches(_bash_in("git reset main", clone)) is False


class TestFastForwardIntoDefaultBranch:
    def _topic(self, repo: Path) -> None:
        run_git(repo, "checkout", "-b", "topic")
        commit_content(repo, "topic work")
        run_git(repo, "checkout", "main")

    @pytest.mark.parametrize(
        "command", ["git merge --ff-only topic", "git merge --ff topic", "git merge topic"]
    )
    def test_fast_forward_landing_on_main_is_denied(self, clone: Path, command: str) -> None:
        self._topic(clone)
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in(command, clone)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_MERGE_FF_DEFAULT
        assert "--no-ff" in (result.reason or "")

    @pytest.mark.parametrize(
        "command",
        ["git merge --no-ff topic", "git pull --ff-only", "git merge --ff-only origin/main"],
    )
    def test_merge_commit_and_sync_are_allowed(self, clone: Path, command: str) -> None:
        self._topic(clone)
        assert AncestryPreservingMergeHandler().matches(_bash_in(command, clone)) is False

    def test_ff_only_on_a_topic_branch_is_allowed(self, clone: Path) -> None:
        self._topic(clone)
        run_git(clone, "checkout", "-b", "other", "main")
        hook_input = _bash_in("git merge --ff-only topic", clone)
        assert AncestryPreservingMergeHandler().matches(hook_input) is False

    @pytest.mark.parametrize(
        "command", ["git pull origin topic", "git fetch origin topic && git merge FETCH_HEAD"]
    )
    def test_plain_pull_and_fetch_head_landings_are_denied(self, clone: Path, command: str) -> None:
        self._topic(clone)
        run_git(clone, "push", "origin", "topic")
        result = AncestryPreservingMergeHandler().handle(_bash_in(command, clone))
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_MERGE_FF_DEFAULT

    def test_checkout_main_then_ff_merge_and_push_is_denied(self, clone: Path) -> None:
        self._topic(clone)
        run_git(clone, "checkout", "topic")
        command = "git checkout main && git merge --ff-only topic && git push origin main"
        result = AncestryPreservingMergeHandler().handle(_bash_in(command, clone))
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_MERGE_FF_DEFAULT


class TestPushGuard:
    def test_default_allow_direct_commits_is_off(self) -> None:
        assert AncestryPreservingMergeHandler()._allow_direct_commits is False

    def test_direct_code_commit_pushed_to_main_is_denied(self, clone: Path) -> None:
        commit_content(clone, "direct work")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in("git push origin main", clone)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_PUSH_NON_MERGE_DEFAULT
        assert "direct work" in (result.reason or "")

    def test_merge_commit_landing_push_is_allowed(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "topic work")
        run_git(clone, "checkout", "main")
        run_git(clone, "merge", "--no-ff", "-m", "Merge topic", "topic")
        assert AncestryPreservingMergeHandler().matches(_bash_in("git push", clone)) is False

    def test_plan_only_commit_push_is_allowed(self, clone: Path) -> None:
        plan = clone / "CLAUDE" / "Plan" / "00001-x"
        plan.mkdir(parents=True)
        (plan / "PLAN.md").write_text("plan\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-m", "plan")
        assert AncestryPreservingMergeHandler().matches(_bash_in("git push", clone)) is False

    def test_configured_plan_dir_is_read_from_the_layout(self, clone: Path) -> None:
        plan = clone / "docs" / "plans" / "00001-x"
        plan.mkdir(parents=True)
        (plan / "PLAN.md").write_text("plan\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-m", "plan")
        handler = AncestryPreservingMergeHandler()
        assert handler.matches(_bash_in("git push", clone)) is True
        handler._project_layout = dataclasses.replace(
            ProjectLayout.built_in_default(), plan_dir="docs/plans"
        )
        assert handler.matches(_bash_in("git push", clone)) is False

    def test_regenerated_claude_md_commit_push_is_allowed(self, clone: Path) -> None:
        (clone / "CLAUDE.md").write_text("guidance\n", encoding="utf-8")
        run_git(clone, "add", "CLAUDE.md")
        run_git(clone, "commit", "-m", COMMIT_MESSAGE_GENERATED)
        assert AncestryPreservingMergeHandler().matches(_bash_in("git push", clone)) is False

    def test_allow_direct_commits_option_allows_the_push(self, clone: Path) -> None:
        commit_content(clone, "direct work")
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        assert handler.matches(_bash_in("git push origin main", clone)) is False

    def test_single_branch_mode_allows_the_direct_push(self, clone: Path) -> None:
        """Plan 00654: choosing single-branch mode is the owner allowing direct commits."""
        commit_content(clone, "direct work")
        handler = AncestryPreservingMergeHandler()
        handler._branches = BranchesConfig.model_validate({"mode": "single-branch"})
        assert handler.matches(_bash_in("git push origin main", clone)) is False

    def test_single_branch_mode_still_denies_squash(self) -> None:
        handler = AncestryPreservingMergeHandler()
        handler._branches = BranchesConfig.model_validate({"mode": "single-branch"})
        assert handler.matches(_bash("git merge --squash topic")) is True

    def test_allow_direct_commits_does_not_reenable_squash(self) -> None:
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        assert handler.matches(_bash("git merge --squash topic")) is True

    def test_push_with_no_cwd_is_not_judged(self) -> None:
        assert AncestryPreservingMergeHandler().matches(_bash("git push origin main")) is False

    def test_push_after_a_default_move_in_the_same_command_is_denied(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "topic work")
        hook_input = _bash_in("git branch -f main topic && git push origin main", clone)
        result = AncestryPreservingMergeHandler().handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_PUSH_NON_MERGE_DEFAULT
        assert "separate call" in (result.reason or "")

    def test_push_after_a_default_move_is_allowed_with_direct_commits(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "topic work")
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        hook_input = _bash_in("git branch -f main topic && git push origin main", clone)
        assert handler.matches(hook_input) is False


def _cherry_picked_behind_a_merge(repo: Path) -> str:
    """A topic's commit cherry-picked onto a merge branch merged --no-ff into main.

    Returns the topic's original commit; main is checked out.
    """
    run_git(repo, "checkout", "-b", "topic")
    commit_content(repo, "topic work")
    original = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    run_git(repo, "checkout", "-b", "main-merge-branch", "main")
    run_git(repo, "cherry-pick", "-x", "topic")
    run_git(repo, "checkout", "main")
    run_git(repo, "merge", "--no-ff", "-m", "Merge main-merge-branch", "main-merge-branch")
    return original


class TestRelandedTopicPush:
    """Plan 00655 Task 2.7: a push landing a copy of another branch's commit is denied."""

    def test_copy_behind_a_merge_is_denied_naming_the_topic(self, clone: Path) -> None:
        original = _cherry_picked_behind_a_merge(clone)
        handler = AncestryPreservingMergeHandler()
        result = handler.handle(_bash_in("git push origin main", clone))
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_PUSH_RELANDED_TOPIC
        assert f"re-lands {original[:12]} from topic" in (result.reason or "")
        assert "merge topic instead" in (result.reason or "")

    def test_no_ff_merge_of_the_topic_is_allowed(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "topic work")
        run_git(clone, "checkout", "main")
        run_git(clone, "merge", "--no-ff", "-m", "Merge topic", "topic")
        assert AncestryPreservingMergeHandler().matches(_bash_in("git push", clone)) is False

    def test_allow_direct_commits_does_not_allow_a_copy(self, clone: Path) -> None:
        _cherry_picked_behind_a_merge(clone)
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        result = handler.handle(_bash_in("git push origin main", clone))
        assert result.rule == RuleID.GIT_PUSH_RELANDED_TOPIC

    def test_direct_copy_on_main_is_reported_as_a_relanding(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        commit_content(clone, "topic work")
        run_git(clone, "checkout", "main")
        run_git(clone, "cherry-pick", "-x", "topic")
        result = AncestryPreservingMergeHandler().handle(_bash_in("git push origin main", clone))
        assert result.rule == RuleID.GIT_PUSH_RELANDED_TOPIC
        assert "Non-merge commits this push adds" in (result.reason or "")

    def test_stacked_branch_on_a_rebased_topic_is_allowed_with_advice(self, clone: Path) -> None:
        """Review finding S2: landing rebased A is correct; B still holds A's old commit."""

        def commit(name: str) -> None:
            (clone / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
            run_git(clone, "add", f"{name}.txt")
            run_git(clone, "commit", "-m", name)

        run_git(clone, "checkout", "-b", "a")
        commit("a-work")
        run_git(clone, "checkout", "-b", "b")
        commit("b-work")
        run_git(clone, "checkout", "main")
        commit("main-work")
        run_git(clone, "push", "origin", "main")
        run_git(clone, "checkout", "a")
        run_git(clone, "rebase", "main")
        run_git(clone, "checkout", "main")
        run_git(clone, "merge", "--no-ff", "-m", "Merge a", "a")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in("git push origin main", clone)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert any("b carries a stale copy" in line for line in result.context)

    def test_push_of_a_topic_branch_is_not_judged(self, clone: Path) -> None:
        _cherry_picked_behind_a_merge(clone)
        hook_input = _bash_in("git push origin main-merge-branch", clone)
        assert AncestryPreservingMergeHandler().matches(hook_input) is False


class TestAcceptanceCoverage:
    def test_every_rule_has_a_deny_acceptance_test(self) -> None:
        tests = AncestryPreservingMergeHandler().get_acceptance_tests()
        joined = " ".join(t.command for t in tests if t.expected_decision == Decision.DENY)
        for spelling in (
            "--autosquash",
            "--fixup",
            "reset --soft",
            "--ff-only",
            "push",
            "cherry-pick",
            "--enable-squash-merge",
        ):
            assert spelling in joined


class TestReapplyOntoDefaultBranch:
    @pytest.mark.parametrize(
        "command", ["git cherry-pick HEAD", "git rebase origin/main", "git pull --rebase"]
    )
    def test_reapplying_on_main_is_denied(self, clone: Path, command: str) -> None:
        commit_content(clone, "local work on main")
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in(command, clone)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).rule == RuleID.GIT_REAPPLY_DEFAULT

    def test_reapplying_on_a_topic_branch_is_allowed(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        hook_input = _bash_in("git cherry-pick HEAD", clone)
        assert AncestryPreservingMergeHandler().matches(hook_input) is False


class TestGhMergeShortFlagsAndApi:
    @pytest.mark.parametrize(
        ("command", "rule_id"),
        [
            ("gh pr merge -s 12", RuleID.GH_PR_MERGE_SQUASH),
            ("gh pr merge 12 -r", RuleID.GH_PR_MERGE_REBASE),
            ("gh pr merge -ds 12", RuleID.GH_PR_MERGE_SQUASH),
            ("gh pr merge 12 -rd", RuleID.GH_PR_MERGE_REBASE),
            (
                "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash",
                RuleID.GH_PR_MERGE_SQUASH,
            ),
            (
                "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=rebase",
                RuleID.GH_PR_MERGE_REBASE,
            ),
        ],
    )
    def test_short_flags_and_api_merges_are_denied(self, command: str, rule_id: str) -> None:
        handler = AncestryPreservingMergeHandler()
        assert handler.matches(_bash(command)) is True
        assert handler.handle(_bash(command)).rule == rule_id

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr merge -m 12",
            "gh pr merge -d --merge 12",
            "gh pr merge 12 --merge -t 'subject -s'",
            "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=merge",
        ],
    )
    def test_merge_commit_spellings_stay_allowed(self, command: str) -> None:
        assert AncestryPreservingMergeHandler().matches(_bash(command)) is False


class TestGhApiDefaultRefWrite:
    @pytest.mark.parametrize(
        "command",
        [
            "gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=abc -F force=true",
            "gh api -X DELETE repos/o/r/git/refs/heads/main",
            "gh api repos/o/r -X GET && gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=abc",
        ],
    )
    def test_moving_the_default_branch_ref_is_denied(self, clone: Path, command: str) -> None:
        handler = AncestryPreservingMergeHandler()
        hook_input = _bash_in(command, clone)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).rule == RuleID.GH_API_DEFAULT_REF_WRITE

    @pytest.mark.parametrize(
        "command",
        [
            "gh api repos/o/r/git/refs/heads/main",
            "gh api -X PATCH repos/o/r/git/refs/heads/topic -f sha=abc -F force=true",
        ],
    )
    def test_reads_and_other_branches_are_allowed(self, clone: Path, command: str) -> None:
        assert AncestryPreservingMergeHandler().matches(_bash_in(command, clone)) is False


class TestForgeSettingCommands:
    @pytest.mark.parametrize(
        "command",
        [
            "gh repo edit --enable-squash-merge",
            "gh api -X PATCH repos/o/r -F allow_rebase_merge=true",
            "gh api -X PUT repos/o/r/branches/main/protection -F required_linear_history=true",
        ],
    )
    def test_enabling_a_linearising_setting_is_denied(self, command: str) -> None:
        handler = AncestryPreservingMergeHandler()
        assert handler.matches(_bash(command)) is True
        assert handler.handle(_bash(command)).rule == RuleID.FORGE_LINEAR_SETTING

    def test_enabling_merge_commits_is_allowed(self) -> None:
        assert (
            AncestryPreservingMergeHandler().matches(_bash("gh repo edit --enable-merge-commit"))
            is False
        )


class TestHotPathReadsNoRepositoryState:
    """Plan 00655: a command no state rule judges spawns no git (per-Bash CPU budget)."""

    @pytest.mark.parametrize(
        "command",
        [
            "ls -la",
            "git status --short",
            "git log --oneline -5",
            "git fetch origin && git diff",
            "git checkout -b topic && git commit -m work",
            "gh pr list",
            "gh api repos/o/r/pulls",
        ],
    )
    def test_no_process_is_spawned(
        self, clone: Path, command: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        handler = AncestryPreservingMergeHandler()

        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError(f"spawned a process: {args}")

        monkeypatch.setattr(subprocess, "Popen", refuse)
        assert handler.matches(_bash_in(command, clone)) is False
