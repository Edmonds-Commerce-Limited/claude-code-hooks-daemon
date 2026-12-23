"""ScratchSweepHandler - the session's scratch directory at SessionStart (Plan 00627, Plan 00665).

Each session works in today's directory ``ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``
under the scratch root its checkout resolves to: the main checkout's when S1 proves
it, else the checkout's own, with the reason said (DESIGN-scratch-ttl.md 8.02). This
handler creates it (once per session id and UTC day, so resume and compact reuse it),
announces it as "your scratch directory" with the ``scratch new <name> --ttl`` command,
and names the migration date (8.07).

It fires on every source because a compaction drops the earlier announcement.
It never raises and never blocks: a failure to create the directory is said in
one line, and an unusable session id is silent.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.paths import DaemonPath, ProjectPath
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.scratch_session import SessionError, check_session_id
from claude_code_hooks_daemon.core.scratch_ttl import scratch_root_for, session_dir
from claude_code_hooks_daemon.core.scratch_ttl_runner import (
    RECORD_NAME,
    read_or_announce,
    schedule_line,
    session_scratch_step,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import GitRepo
from claude_code_hooks_daemon.utils.scratch_dir import ensure_scratch_dir

logger = logging.getLogger(__name__)

_ICON = "🗒️"


def _linked_component(checkout: Path) -> str | None:
    """The first of ``untracked/`` and ``untracked/scratch/`` that is a symlink, else None.

    The sweep refuses a root that leaves ``untracked/`` once links resolve, so
    a session directory made through a link would sit where nothing ever
    sweeps it. It is not created, and the reason is said instead.
    """
    for relative in (DaemonPath.UNTRACKED_DIR, ProjectPath.SCRATCH_DIR):
        if (checkout / relative).is_symlink():
            return str(relative)
    return None


class ScratchSweepHandler(SessionStartHandlerBase):
    """Create and announce this session's scratch directory."""

    def __init__(self) -> None:
        SessionStartHandlerBase.__init__(
            self,
            handler_id=HandlerID.SCRATCH_SWEEP,
            priority=Priority.SCRATCH_SWEEP,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.NON_TERMINAL, HandlerTag.WORKFLOW],
        )

    def _get_project_root(self) -> Path:
        try:
            return ProjectContext.project_root()
        except RuntimeError:
            logger.debug("ProjectContext not initialised; using cwd for the scratch directory")
            return Path.cwd()

    def _checkout(self, hook_input: dict[str, Any]) -> Path:
        """The checkout the session starts in: its cwd's worktree of THIS project, else the project root."""
        project_root = self._get_project_root()
        cwd = hook_input.get(HookInputField.CWD)
        if not isinstance(cwd, str) or not cwd:
            return project_root
        found = GitRepo.resolve_for(Path(cwd))
        project = GitRepo.resolve_for(project_root)
        if found is None or project is None:
            return project_root
        if found.main_worktree_root().resolve() != project.main_worktree_root().resolve():
            return project_root
        return found.root

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Every source: compact drops the earlier announcement."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Create the directory if absent and say where it is; one line on failure."""
        session_id = hook_input.get(HookInputField.SESSION_ID)
        if not isinstance(session_id, str):
            return AdvisoryResult(decision=Decision.ALLOW, context=[])
        try:
            check_session_id(session_id)
        except SessionError:
            return AdvisoryResult(decision=Decision.ALLOW, context=[])
        checkout = self._checkout(hook_input)
        now = time.time()
        try:
            linked = _linked_component(checkout)
            if linked is not None:
                raise SessionError(f"{linked} is a symlink, which the sweep never follows")
            root, fallback = scratch_root_for(checkout)
            if fallback is None:
                ensure_scratch_dir(root.parent.parent)
            else:
                ensure_scratch_dir(checkout)
            made = session_dir(root, session_id, now=now)
        except (SessionError, OSError, ValueError) as exc:
            reason = str(exc) if not isinstance(exc, OSError) else type(exc).__name__
            logger.info("scratch session directory not created: %s", reason)
            return AdvisoryResult(
                decision=Decision.ALLOW,
                context=[f"{_ICON} Scratch session directory not created: {reason}"],
            )
        command = daemon_cli_command_for_docs("scratch", "new")
        # A starting session is live: the migration must never rename its old-shape directory.
        # The per-prompt step also remembers today's directory, so the first prompt announces nothing.
        session_scratch_step(root, session_id, now=now)
        schedule = schedule_line(read_or_announce(root.parent / RECORD_NAME, now), now)
        return AdvisoryResult(
            decision=Decision.ALLOW,
            context=[
                f"{_ICON} Your scratch directory: {made}",
                f"   Make each piece of throwaway work an entry: `{command} <name> --ttl "
                "<1m|5m|60m|24h>` prints its path, and the entry is removed once its time "
                "limit is up. There is no keep: file anything worth keeping where git carries it.",
                *([f"   Scratch is this checkout's own: {fallback}"] if fallback else []),
                *([f"   {schedule}"] if schedule else []),
            ],
        )

    def get_claude_md(self) -> str | None:
        """The session scratch directory is a standing convention."""
        command = daemon_cli_command_for_docs("scratch", "new")
        return (
            "## scratch_sweep — your session's scratch directory\n\n"
            "At every SessionStart the daemon creates (once per session id and UTC day) and "
            "announces `untracked/scratch/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>/` in the "
            "main checkout's scratch, which a session in a linked worktree shares. Make each "
            f"piece of throwaway work an entry with `{command} <name> --ttl <1m|5m|60m|24h>`, "
            "which prints its path; the entry is removed once its time limit is up. There is "
            "no keep: anything worth keeping is filed where git carries it (a plan's "
            "`subagent-reports/`, a journal entry, a test). The start also names the date of "
            "the one-off migration of older scratch into `ttl-24h`. Advisory only; never blocks."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance test: the directory is announced, never blocks."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="scratch sweep - announces the session scratch directory",
                command='echo "test"',
                description=(
                    "On SessionStart the handler creates this session's directory under "
                    "untracked/scratch/ (idempotent) and announces it as 'Your scratch "
                    "directory', with the `scratch new` command. It never blocks."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"Your scratch directory|scratch session directory"],
                safety_notes="Creates one ignored directory under untracked/scratch/",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
