"""AgentIsolationAdvisorHandler - advise worktree isolation for concurrent agents.

Plan 00200 Task 6.5. Four agents were dispatched into one ``/workspace``
checkout and the shared ``.git/index`` produced three incidents where staged
work was absorbed or lost by a peer's bare ``git commit``.

The proximate cause looked like the bare commit, and a process rule ("always
scope your commits to a pathspec") is the obvious response. But pathspec
scoping protects the *committer*, not the agent whose staged work a
bare-committing peer absorbs — so a process rule only works if every writer
follows it, which is precisely the argument for a guard instead.

The deeper fix is upstream of the commit: **do not dispatch concurrent writers
into a shared tree.** This daemon already ships a ``worktree_create`` handler
that makes isolation a one-flag decision, and only one of those four agents
genuinely needed the shared checkout — daemon-restart verification and
client-mode testing are anchored to the project root. A constraint binding one
agent had been applied to all four.

Advisory, never blocking: the handler cannot tell which case it is looking at,
and sometimes the shared tree is genuinely required.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import (
    SUBAGENT_DISPATCH_TOOL_NAMES,
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
)
from claude_code_hooks_daemon.core import Decision, GatingResult, ProjectContext, ownership
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.ownership import OwnershipHint
from claude_code_hooks_daemon.handlers.status_line.thread_registry import (
    _REGISTRY_SUBDIR,
    read_live_entries,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.subagent_tool_resolution import (
    resolve_agent_definition,
    resolve_lookup_root,
)

logger = logging.getLogger(__name__)

# The Task tool's isolation flag, and the value that already does the right
# thing. Compared case-insensitively so a differently-cased spelling still
# counts as "already isolated" rather than earning a redundant nag.
_ISOLATION_FIELD = "isolation"
_WORKTREE_ISOLATION = "worktree"
_SUBAGENT_TYPE_FIELD = "subagent_type"

# Below this many live threads there is nothing to collide with, so the handler
# stays silent. One thread is the spawning session itself.
_MIN_THREADS_TO_ADVISE = 2


class AgentIsolationAdvisorHandler(PreToolUseHandlerBase):
    """Advise ``isolation: worktree`` when peers are already active in this checkout.

    Silent in the common case. It only speaks when ALL of:

    - the Task tool is spawning an agent, and
    - more than one live thread is registered for this project, and
    - the spawn has not already asked for worktree isolation, and
    - the agent's own definition does not declare ``isolation: worktree``.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.AGENT_ISOLATION_ADVISOR,
            priority=Priority.AGENT_ISOLATION_ADVISOR,
            terminal=False,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.ADVISORY,
                HandlerTag.NON_TERMINAL,
            ],
        )
        # Test-only overrides for the agent-definition lookup (mirrors
        # dispatch_declaration): production leaves both None, which resolves
        # lazily to the project root and the real Claude config dir.
        self._project_root: Path | None = None
        self._config_dir: Path | None = None

    def _count_live_threads(self) -> int:
        """Live threads registered for this project, or 0 if that cannot be read.

        The registry is on disk and written by a different handler, so every
        failure mode degrades to 0 — which makes ``matches()`` False. A guard
        that cannot read its input must go quiet, not advise on every spawn.
        """
        try:
            registry_dir = ProjectContext.daemon_untracked_dir() / _REGISTRY_SUBDIR
            return len(read_live_entries(registry_dir, time.time()))
        except (OSError, ValueError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unreadable thread registry counts as zero threads, so the isolation advice is skipped; the advisory never blocks anything",
                level=logging.DEBUG,
            )
            return 0

    def _definition_declares_isolation(self, subagent_type: Any) -> bool:
        """Does the dispatched agent's own definition say ``isolation: worktree``?

        Plan 00468 P7: such an agent always runs in its own worktree, whatever
        the call says, so advising isolation for it is a false alarm. Project,
        user and enabled plugin agents are all read through the shared
        resolver; an agent it cannot find is treated as not declaring it.
        """
        if not isinstance(subagent_type, str):
            return False
        root = resolve_lookup_root(self._project_root, getattr(self, "_workspace_root", None))
        definition = resolve_agent_definition(subagent_type, root, config_dir=self._config_dir)
        return definition is not None and definition.declares_worktree_isolation

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """A subagent spawn that would join a shared checkout, or is due the dispatch hint."""
        tool_input = self._dispatch_input(hook_input)
        if tool_input is None:
            return False
        return self._isolation_advice_due(tool_input) or ownership.hint_pending(
            OwnershipHint.DISPATCH, hook_input.get(HookInputField.SESSION_ID)
        )

    @staticmethod
    def _dispatch_input(hook_input: dict[str, Any]) -> dict[str, Any] | None:
        """The tool input of a subagent dispatch that carries a prompt, else ``None``."""
        if hook_input.get(HookInputField.TOOL_NAME) not in SUBAGENT_DISPATCH_TOOL_NAMES:
            return None
        tool_input = hook_input.get(HookInputField.TOOL_INPUT, {})
        if not isinstance(tool_input, dict) or not tool_input.get("prompt"):
            return None
        return tool_input

    def _isolation_advice_due(self, tool_input: dict[str, Any]) -> bool:
        """True when the spawn would join a shared checkout with live peers."""
        isolation = tool_input.get(_ISOLATION_FIELD)
        if isinstance(isolation, str) and isolation.strip().lower() == _WORKTREE_ISOLATION:
            return False

        if self._count_live_threads() < _MIN_THREADS_TO_ADVISE:
            return False
        return not self._definition_declares_isolation(tool_input.get(_SUBAGENT_TYPE_FIELD))

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Suggest isolation when it applies, plus the ownership dispatch hint when due."""
        tool_input = self._dispatch_input(hook_input)
        context: list[str] = []
        if tool_input is not None and self._isolation_advice_due(tool_input):
            context.append(self._isolation_advice())
        hint = ownership.hint_once(
            OwnershipHint.DISPATCH, hook_input.get(HookInputField.SESSION_ID)
        )
        if hint:
            context.append(hint)
        return GatingResult(decision=Decision.ALLOW, context=context)

    def _isolation_advice(self) -> str:
        """Suggest isolation, and name the case where the shared tree is correct."""
        live = self._count_live_threads()
        return (
            f"🌳 CONCURRENT AGENTS: {live} live threads share this checkout\n\n"
            f"Agents dispatched into one working tree share a single .git/index. "
            f"A peer's bare `git commit` can absorb another agent's staged work, "
            f"and that failure is silent — the losing agent sees its changes "
            f"committed by someone else, or not at all.\n\n"
            f'CONSIDER: pass `isolation: "worktree"` to the Agent tool so this '
            f"agent gets its own checkout. Merge back with `git merge --no-ff` "
            f"(never cherry-pick, rebase or squash).\n\n"
            f"KEEP THE SHARED TREE when the agent needs it — daemon restart "
            f"verification and client-mode testing are anchored to the project "
            f"root and do NOT work in a worktree. Isolation is the default worth "
            f"reaching for, not a blanket rule.\n\n"
            f"Advisory only — proceeding as dispatched."
        )

    def get_claude_md(self) -> str | None:
        return (
            "## agent_isolation_advisor — isolate concurrent agents\n\n"
            "When more than one agent thread is live in this checkout, spawning "
            "another Agent without isolation is flagged (advisory, never blocked).\n\n"
            "Agents in one working tree share a single `.git/index`, so a peer's "
            "bare `git commit` can silently absorb another agent's staged work.\n\n"
            '**Prefer**: `isolation: "worktree"` on the Agent tool, then '
            "`git merge --no-ff` to bring work back (never cherry-pick, rebase or squash).\n\n"
            "**Keep the shared tree** for agents that need the real project root — "
            "daemon restart verification and client-mode testing do not work in a "
            "worktree."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the agent isolation advisor."""
        from claude_code_hooks_daemon.constants.tools import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        isolated_probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                "description": "review a module",
                "prompt": "Review src/ and report what you find.",
                "isolation": "worktree",
            },
        )

        return [
            AcceptanceTest(
                title="Agent spawned without isolation while peers are live",
                harness_cannot_produce=(
                    "The advisory fires only above two REGISTERED interactive "
                    "threads, and the registry counts statusline-emitting sessions "
                    "rather than spawned sub-agents — so the precondition is a "
                    "second attended human session, which no payload can create. "
                    "Its near-miss sibling below IS dispatched, which is what keeps "
                    "an over-broad regression visible. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_agent_isolation_advisor.py."
                ),
                command=(
                    "With TWO OR MORE interactive Claude Code sessions open on "
                    "this checkout (the thread registry counts statusline-emitting "
                    "sessions, NOT spawned sub-agents), use the Agent tool without "
                    "an isolation setting"
                ),
                description=(
                    "Advises worktree isolation when agents share a checkout. "
                    "PRECONDITION (v3.55.0 Test 214 ruling): 'live threads' are "
                    "statusline-emitting interactive sessions in the thread "
                    "registry — spawning sub-agents does NOT register peers, so "
                    "a single-terminal acceptance run observes silence. Needs a "
                    "second attended session; otherwise verify via unit tests."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"worktree", r"CONCURRENT AGENTS"],
                safety_notes=(
                    "Advisory only — never blocks. Silent below two registered interactive threads."
                ),
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Agent spawned WITH worktree isolation (near-miss allow)",
                command=isolated_probe.as_instruction(),
                tool_payload=isolated_probe,
                description="Stays silent when isolation was already requested",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Negative case (Plan 00200 Task 6.4): advising someone who already "
                    "did the right thing trains them to ignore the advisory."
                ),
                test_type=TestType.ADVISORY,
                requires_event="PreToolUse with Task tool",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
        ]
