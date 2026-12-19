"""Handler to ensure gh pr view commands request the body and the comments."""

from __future__ import annotations

from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.gh_view_comments import (
    suggest_with_comments,
    uncommented_view_segment,
)

_NOUN = "pr"


class GhPrCommentsHandler(PreToolUseHandlerBase):
    """Ensure gh pr view commands use --json with body and comments.

    Review comments and general conversation on GitHub pull requests often
    contain critical context, review feedback, and decisions that aren't in
    the PR body. Claude should always read them.
    """

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        super().__init__(
            handler_id=HandlerID.GH_PR_COMMENTS,
            priority=Priority.GH_PR_COMMENTS,
            tags=[HandlerTag.WORKFLOW, HandlerTag.GITHUB, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        self._rule = Rule(
            rule_id=RuleID.GH_PR_VIEW_NO_COMMENTS,
            blocked="`gh pr view` that does not request the comments (`--json` with `comments`)",
            why="PR comments contain review feedback and discussion context not in the PR body",
            fix="Use --json with body and comments (--comments alone omits the body)",
            verbose=(
                "WHY REQUIRED:\n"
                "  • PR comments contain review feedback and discussion context\n"
                "  • Reviewer requests and decisions are often discussed in comments\n"
                "  • Without comments, you miss half the conversation"
            ),
        )
        self._formatter = RuleFormatter()

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's deny path."""
        return [self._rule]

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if this runs a gh pr view command that does not request the comments."""
        command = get_bash_command(hook_input)
        if not command:
            return False

        # Only a view the command RUNS counts (ledger N408): a mention in an
        # echo, a message or a grep pattern is not one, and the flags are read
        # from that view's own segment, so a flag in a chained command cannot
        # satisfy it.
        return uncommented_view_segment(command, _NOUN) is not None

    def _compute_suggested_command(self, command: str) -> str:
        """Compute the suggested corrected command string.

        Scoped to the `gh pr view` segment that lacks the request, not the
        whole command: a whole-command append put the request after a chained
        command's own trailing arguments (`gh pr view 123 && echo done` ->
        `... && echo done --json ...`, fixing nothing).

        Args:
            command: Original bash command

        Returns:
            Corrected command string requesting the body and the comments
        """
        view = uncommented_view_segment(command, _NOUN)
        if view is None:  # pragma: no cover - handle() only calls this after a match
            return suggest_with_comments(command, command, _NOUN)
        return suggest_with_comments(command, view, _NOUN)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block and suggest a `--json` request for the body and the comments."""
        command = get_bash_command(hook_input)
        if not command:
            return GatingResult(decision=Decision.ALLOW)

        suggested_command = self._compute_suggested_command(command)

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        rule_id = self._rule.rule_id

        if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
            message = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, rule_id)
            message = self._formatter.verbose(self._rule)

        # The suggested command is invocation-specific and always shown,
        # regardless of disclosure state -- it is the concrete fix, not
        # teaching content.
        message += (
            "\n\nREQUIRED ACTION:\n"
            "  Fetch the body AND the comments. `--comments` alone omits the body when output\n"
            "  is not a terminal, which is always the case in this shell:\n\n"
            f"  {suggested_command}\n"
        )

        return GatingResult(decision=Decision.DENY, reason=message)

    def get_claude_md(self) -> str | None:
        return (
            "## gh_pr_comments — read the comments with gh pr view\n\n"
            "A `gh pr view` that does not request the comments is blocked. PR comments often "
            "contain review feedback, reviewer requests, and decisions not in the PR body.\n\n"
            "**Blocked**: `gh pr view 123`, `gh pr view 123 --repo owner/repo`\n\n"
            "**Allowed**: `gh pr view 123 --json title,body,state,author,comments`\n\n"
            "Use `--json` with body and comments: in non-interactive output (always the case in "
            "an agent's Bash tool) `--comments` alone omits the body and prints nothing for a PR "
            "with no comments, and gh refuses `--comments` together with `--json`. Include "
            "`comments` in the `--json` field list. A quoted argument that merely mentions "
            "`gh pr view` is text, not a view, and is allowed."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Gh Pr Comments."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="gh pr view without a --json request for comments is blocked",
                command="bash -n -c 'gh pr view 999999999'",
                dispatch_as_bash=True,
                description="Blocks gh pr view that does not request the comments",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"--comments"],
                safety_notes="bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
