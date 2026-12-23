"""ScratchSweepHandler - the session's scratch directory at SessionStart (Plan 00627, Plan 00665).

Each session works in today's directory ``ttl-24h/<unix>-s-<YYYYMMDD>-<session id>``
under the scratch root its checkout resolves to: the main checkout's when S1 proves
it, else the checkout's own, with the reason said (DESIGN-scratch-ttl.md 8.02). This
handler creates it (once per session id and UTC day, so resume and compact reuse it),
announces it as "your scratch directory" with the ``scratch new <name> --ttl`` command,
and names the migration date (8.07).

It fires on every source because a compaction drops the earlier announcement.
It never raises and never blocks: a failure to create the directory is said in
one line, and an unusable session id is silent. Section 10 names this ONE
handler for the scratch summary too: :func:`render_inventory_report` reads only
the cached inventory, and each run starts a background refresh of it.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.config.models import Config, ScratchCapsConfig, ScratchConfig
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
from claude_code_hooks_daemon.core.session_start_tiers import (
    SessionStartVerifiable,
    SessionTier,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import GitRepo
from claude_code_hooks_daemon.utils.scratch_dir import ensure_scratch_dir

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.scratch_hold_store import HoldListing
    from claude_code_hooks_daemon.core.scratch_inventory import InventoryReading

logger = logging.getLogger(__name__)

_ICON = "🗒️"

#: An inventory older than this is said to be stale.
STALE_AFTER_SECONDS: Final[float] = 24 * 3600.0
#: An archive expiring within this window is announced with its restore command.
EXPIRY_WINDOW_SECONDS: Final[float] = 48 * 3600.0
_MAX_LISTED: Final[int] = 10


def _start_refresh(project_root: Path) -> None:
    """Refresh the cached inventory in a short-lived child process; never raises."""
    from claude_code_hooks_daemon.daemon.cli import start_scratch_inventory_refresh

    try:
        start_scratch_inventory_refresh(project_root)
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="scratch inventory refresh not started; the session-start report "
            "uses the cached file",
            level=logging.ERROR,
        )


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


def _caps_config(project_root: Path) -> ScratchCapsConfig:
    """The project's ``scratch.caps``; the defaults when the config cannot be read."""
    try:
        config = Config.load_or_default(Config.project_config_path(project_root))
    except (OSError, ValueError) as exc:
        logger.info("scratch caps: config unreadable (%s); using defaults", type(exc).__name__)
        return ScratchCapsConfig()
    return config.scratch.caps


def _held_share(project_root: Path) -> HoldListing | None:
    """The hold store's share, read-only, from the main checkout; ``None`` without a store."""
    # The hold store loads when a session starts, not when the daemon does.
    from claude_code_hooks_daemon.core.scratch_hold_store import hold_limits_of, project_held_share

    try:
        scratch = Config.load_or_default(Config.project_config_path(project_root)).scratch
    except (OSError, ValueError) as exc:
        logger.info("hold limits: config unreadable (%s); using defaults", type(exc).__name__)
        scratch = ScratchConfig()
    project = GitRepo.resolve_for(project_root)
    main = project.main_worktree_root() if project is not None else project_root
    return project_held_share(main, hold_limits_of(scratch))


def _problem_lines(reading: InventoryReading, now: float) -> list[str]:
    inventory = reading.inventory
    if inventory is None:
        return [
            f"{_ICON} Scratch inventory {reading.problem}: the counts below are unknown; "
            "a refresh has been started."
        ]
    lines: list[str] = []
    if inventory.incomplete:
        reasons = "; ".join(inventory.incomplete_reasons) or "no reason recorded"
        lines.append(f"{_ICON} Scratch inventory is incomplete ({reasons}): counts are a floor.")
    age = now - inventory.generated_at
    if age > STALE_AFTER_SECONDS:
        lines.append(f"{_ICON} Scratch inventory is stale ({age / 3600:.0f}h old); refreshing.")
    return lines


def render_inventory_report(
    reading: InventoryReading,
    caps: ScratchCapsConfig,
    *,
    now: float,
    held: HoldListing | None = None,
) -> list[str]:
    """The SessionStart scratch report, from the cached inventory only.

    Silent when the inventory is complete, fresh, has nothing due to file, no
    archive about to expire and every cap below warn; never silent when the
    inventory is missing, unreadable, incomplete or stale. ``held`` is the hold
    store's share: shown next to the cap lines when the report speaks, and on its own
    when the store is full; it never counts in a cap.
    """
    from claude_code_hooks_daemon.core.scratch_hold_store import hold_status_lines

    lines = _problem_lines(reading, now)
    held_lines = [] if held is None else [f"   {line}" for line in hold_status_lines(held)]
    inventory = reading.inventory
    if inventory is None:
        return lines
    # The inventory readers load when a session starts, not when the daemon does.
    from claude_code_hooks_daemon.core.scratch_caps import CapLevel
    from claude_code_hooks_daemon.core.scratch_inventory import inventory_caps

    overdue = [entry for entry in inventory.entries if entry.due and entry.filing_command]
    expiring = [
        archive
        for archive in inventory.archives
        if archive.expires_at - now <= EXPIRY_WINDOW_SECONDS
    ]
    cap_report = inventory_caps(inventory, caps)
    over = cap_report.at_or_above(CapLevel.WARN)
    if not (lines or overdue or expiring or over):
        return held_lines if held is not None and held.full else []
    verdicts = Counter(entry.verdict for entry in inventory.entries)
    counts = ", ".join(f"{verdict} {count}" for verdict, count in sorted(verdicts.items()))
    lines.append(f"{_ICON} Scratch entries by verdict: {counts or 'none'}")
    if overdue:
        lines.append(f"   Overdue, to file ({len(overdue)}):")
        lines.extend(f"     {e.name}: `{e.filing_command}`" for e in overdue[:_MAX_LISTED])
    if expiring:
        lines.append(f"   Archives expiring within {EXPIRY_WINDOW_SECONDS / 3600:.0f}h:")
        lines.extend(
            f"     {a.archive_id} ({', '.join(a.original_paths)}): `{a.restore_command}`"
            for a in expiring[:_MAX_LISTED]
        )
    for check in over:
        enforced = "" if cap_report.enforce else " (advise only)"
        lines.append(
            f"   Cap {check.key}: {check.count} is at {check.level.name} "
            f"(warn {check.warn}, block {check.block}){enforced}; run "
            f"`{daemon_cli_command_for_docs('housekeeping', '--run', 'scratch-sweep-apply')}`."
        )
    return [*lines, *held_lines]


def sweep_action_required(reading: InventoryReading, caps: ScratchCapsConfig) -> bool:
    """Whether the must-do list should carry "run ``housekeeping --run scratch-sweep-apply``"""
    inventory = reading.inventory
    if inventory is None:
        return False
    if any(entry.due for entry in inventory.entries):
        return True
    from claude_code_hooks_daemon.core.scratch_caps import CapLevel
    from claude_code_hooks_daemon.core.scratch_inventory import inventory_caps

    return bool(inventory_caps(inventory, caps).at_or_above(CapLevel.WARN))


class ScratchSweepHandler(SessionStartVerifiable, SessionStartHandlerBase):
    """Create and announce this session's scratch directory."""

    def __init__(self) -> None:
        # INFO is the floor: the verifier raises the handler to ACTION_REQUIRED
        # while the sweep has work, which puts it on the must-do list.
        SessionStartVerifiable.__init__(self, declared_tier=SessionTier.INFO)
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

    def verify_still_needed(self) -> bool:
        """True while an entry is due or a cap is at warn; reads the cached inventory only."""
        from claude_code_hooks_daemon.core.scratch_inventory import inventory_path, read_inventory

        project_root = self._get_project_root()
        reading = read_inventory(inventory_path(project_root))
        return sweep_action_required(reading, _caps_config(project_root))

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
        from claude_code_hooks_daemon.core.scratch_inventory import inventory_path, read_inventory

        command = daemon_cli_command_for_docs("scratch", "new")
        project_root = self._get_project_root()
        reading = read_inventory(inventory_path(project_root))
        report = render_inventory_report(
            reading,
            _caps_config(project_root),
            now=time.time(),
            held=_held_share(project_root),
        )
        _start_refresh(project_root)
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
                *report,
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
            "the one-off migration of older scratch into `ttl-24h`. "
            "The same handler then reports, from the cached "
            "`untracked/scratch-inventory.json` only (refreshed in the background at each "
            "SessionStart and by every scratch deletion run)"
            "overdue entries with their filing command, archives expiring within 48h with "
            "their restore command, and any cap at warn or block. It is silent when all of "
            "that is clean, and always speaks when the inventory is missing, incomplete or "
            "stale. Advisory only; never blocks."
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
