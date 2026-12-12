"""ForgeSettingsAdvisorHandler - flag forge settings that undo merge-commit landings (issue #629).

At a new session it reads the repository's GitHub settings through ``gh api``
(cached for a day by :mod:`claude_code_hooks_daemon.utils.forge_settings`) and
names any that let the forge linearise history: squash or rebase merging
allowed, ``required_linear_history`` on the default branch (protection or a
ruleset), or force pushes allowed on it. Advisory only: changing the settings
is the repository owner's decision. When ``gh`` is missing, unauthenticated or
answers something unreadable, it says nothing and logs the reason (fail-open).
"""

from __future__ import annotations

import logging
import subprocess  # nosec B404 - runs the fixed gh executable with an argument list
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority, Timeout
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.utils.forge_settings import GhRunner, read_forge_settings
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session

logger = logging.getLogger(__name__)

_CACHE_NAME: Final[str] = "forge-settings.json"
_GH: Final[str] = "gh"


def _run_gh(args: Sequence[str]) -> tuple[int, str, str]:
    """Run ``gh`` with ``args`` in the project root; a missing gh answers 127."""
    cwd = ProjectContext.project_root() if ProjectContext.is_initialized() else None
    try:
        completed = subprocess.run(  # nosec B603 - fixed executable, argument list
            [_GH, *args],
            capture_output=True,
            text=True,
            timeout=Timeout.GH_API_QUERY,
            cwd=cwd,
            check=False,
        )
    except FileNotFoundError:
        return 127, "", "gh: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"gh timed out after {Timeout.GH_API_QUERY}s"
    return completed.returncode, completed.stdout, completed.stderr


class ForgeSettingsAdvisorHandler(SessionStartHandlerBase):
    """Name GitHub settings that allow squash/rebase merges, linear history or force pushes."""

    def __init__(self) -> None:
        """Initialise as a non-terminal advisory."""
        super().__init__(
            handler_id=HandlerID.FORGE_SETTINGS_ADVISOR,
            priority=Priority.FORGE_SETTINGS_ADVISOR,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.GITHUB, HandlerTag.NON_TERMINAL],
        )
        #: Injectable for tests; the default runs the real gh.
        self.run_gh: GhRunner = _run_gh
        #: Injectable for tests; the default lives in the daemon's untracked dir.
        self.cache_path: Path | None = None

    def _cache(self) -> Path | None:
        if self.cache_path is not None:
            return self.cache_path
        if not ProjectContext.is_initialized():
            return None
        return ProjectContext.daemon_untracked_dir() / _CACHE_NAME

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """A new session only, never a resume."""
        return not is_resume_session(hook_input)

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Name each offending setting; silent when clean or unreadable."""
        cache = self._cache()
        if cache is None:
            logger.info("forge_settings_advisor: no project context, settings not read")
            return AdvisoryResult(decision=Decision.ALLOW, context=[])
        reading = read_forge_settings(self.run_gh, cache, now=time.time())
        if reading.reason is not None:
            logger.info("forge_settings_advisor: %s", reading.reason)
        if not reading.findings:
            return AdvisoryResult(decision=Decision.ALLOW, context=[])
        return AdvisoryResult(
            decision=Decision.ALLOW,
            context=[
                "Forge settings defeat merge-commit landings (issue #629):",
                *(f"  - {finding}" for finding in reading.findings),
                "Work lands on the default branch only by merge commit. Changing these "
                "settings is the repository owner's decision: raise it with the owner, "
                "do not change them yourself.",
            ],
        )

    def get_acceptance_tests(self) -> list[Any]:
        """One CONTEXT case: a repository allowing squash merges is named at session start."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="forge settings advisor - names squash/rebase/linear/force-push settings",
                command='echo "test"',
                description=(
                    "In a GitHub repository that allows squash or rebase merges, requires "
                    "linear history or allows force pushes on the default branch, a new "
                    "session start names each setting. Silent when clean, on resume, and "
                    "when gh is unavailable (the reason is logged)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"merge-commit landings"],
                safety_notes="Advisory only - reads settings with gh api, never changes them.",
                test_type=TestType.CONTEXT,
                recommended_model=RecommendedModel.HAIKU,
                requires_event="SessionStart event (new session only)",
                requires_main_thread=False,
            ),
        ]

    def get_claude_md(self) -> str | None:
        """No resident guidance: the advisory carries its own text when it fires."""
        return None
