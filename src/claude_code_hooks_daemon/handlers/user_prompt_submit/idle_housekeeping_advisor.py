"""IdleHousekeepingAdvisoryHandler - turn repeated no-op recovery ticks into
useful, bounded, report-first housekeeping (Plan 00161).

The daemon ships a failsafe recovery cron that fires a ``FAILSAFE RECOVERY
CHECK`` prompt hourly while the REPL is idle. When there is nothing to resume,
each tick is a no-op and the agent re-stops -- wasting idle time. This handler
detects a run of consecutive no-op ticks (the session is demonstrably
idle-and-caught-up) and injects guidance to enter a bounded **housekeeping
mode**: dispatch specialist housekeeping sub-agents (protecting main-thread
context) that run report-first audits and write shareable markdown reports.

BETA (Plan 00161 Decision 4): opt-in / OFF by default, and strictly
report-only -- it surfaces issues/suggestions, it never auto-mutates or
auto-commits. Reports are markdown files (Decision 5) written to an untracked
reports directory so they can be shared agent-to-agent, via Slack, or as a
GitHub issue.
"""

import logging
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, TypeGuard

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.paths import DaemonPath
from claude_code_hooks_daemon.core import BlockingResult, Decision, ProjectContext
from claude_code_hooks_daemon.core.handler_bases import UserPromptSubmitHandlerBase
from claude_code_hooks_daemon.core.transcript_reader import TranscriptMessage, TranscriptReader
from claude_code_hooks_daemon.daemon.housekeeping import report_only_steps
from claude_code_hooks_daemon.handlers.utils.bounded_fifo_map import BoundedFifoMap
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.stale_checkouts import (
    DEFAULT_MAX_IDLE_DAYS,
    SCAN_BUDGET_SECONDS,
    ScanDeadline,
    collect_stale_report,
)
from claude_code_hooks_daemon.utils.stale_litter import collect_gone_branch_ref_report

logger = logging.getLogger(__name__)

# The stable marker every failsafe-recovery-cron prompt carries, including ones
# created before the ``[tick:failsafe]`` sentinel line. Mirrors the heading of
# ``recovery_cron_advisor.CANONICAL_CRON_PROMPT`` -- matching it is exact, not
# heuristic (the daemon authors the prompt).
_RECOVERY_MARKER: Final[str] = "FAILSAFE RECOVERY CHECK"

# Defaults (overridable via handler options in hooks-daemon.yaml).
_DEFAULT_NOOP_THRESHOLD: Final[int] = 2
_DEFAULT_MAX_PASSES_PER_SESSION: Final[int] = 1
_DEFAULT_REPORTS_DIR: Final[str] = "untracked/reports"

# Custom project guidance (Plan 00161): a project may point the handler at its own
# housekeeping doc, either ADDED to the default guidance or REPLACING it entirely.
_DEFAULT_CUSTOM_GUIDANCE_MODE: Final[str] = "additive"
_MODE_REPLACE: Final[str] = "replace"

# Bound the per-session pass-count map so a long-lived daemon cannot leak memory
# across many sessions.
_MAX_TRACKED_SESSIONS: Final[int] = 256

_TOOL_USE_BLOCK: Final[str] = "tool_use"
_ASSISTANT_ROLE: Final[str] = "assistant"
_USER_ROLES: Final[frozenset[str]] = frozenset({"user", "human"})


_STALE_DAYS_OPTION: Final[str] = "stale_worktree_days"
_SCRATCH_DIR: Final[str] = "scratch"


def _is_day_count(value: object) -> TypeGuard[int]:
    """Whether ``value`` is a usable day-count option.

    ``True`` is an ``int`` to Python but never a day count, and ``0`` would call
    everything old.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _day_count_problem(option: str, value: object) -> str | None:
    """Why ``value`` is not a usable ``option``, or None when it is."""
    if _is_day_count(value):
        return None
    return f"{option} must be an integer >= 1, got {value!r}"


class _DayCountOption:
    """A handler attribute that accepts only a whole number of days >= 1.

    Bad config is rejected AT LOAD with a message naming the option, rather than
    silently making every worktree idle or every scratch file old.
    """

    def __init__(self, option: str) -> None:
        self._option = option
        self._slot = f"_day_count_{option}"

    def __get__(self, instance: object, owner: type | None = None) -> int:
        value: int = getattr(instance, self._slot)
        return value

    def __set__(self, instance: object, value: object) -> None:
        problem = _day_count_problem(self._option, value)
        if problem is not None:
            raise ValueError(problem)
        setattr(instance, self._slot, value)


def scratch_sweep_report(project_root: Path) -> str | None:
    """What the scratch sweep has due, from its cached inventory only, or None.

    Plan 00627 Task 7.2: this replaces a per-file age walk that printed a
    ``find ... -delete``. It never walks scratch and never suggests a delete:
    it names the sweep's dry run, which judges each entry before anything is
    removed. Quiet when nothing is due and the inventory is complete; never
    quiet when the inventory is unusable while a scratch root exists, or
    incomplete.
    """
    # Imported where the report is built: only an idle prompt asks for it, and the
    # inventory reader stays out of daemon start-up.
    from claude_code_hooks_daemon.core.scratch_inventory import INVENTORY_FILE, read_inventory

    untracked = project_root / DaemonPath.UNTRACKED_DIR
    reading = read_inventory(untracked / INVENTORY_FILE)
    sweep = daemon_cli_command_for_docs("scratch-sweep")
    inventory = reading.inventory
    if inventory is None:
        if not (untracked / _SCRATCH_DIR).is_dir():
            return None
        return (
            f"SCRATCH (report only): the scratch inventory is {reading.problem}, so what is "
            f"due is unknown. Run `{sweep}` (a dry run that changes nothing) to judge "
            f"`{DaemonPath.UNTRACKED_DIR}/{_SCRATCH_DIR}/`."
        )
    due = Counter(entry.verdict for entry in inventory.entries if entry.due)
    if not due and not inventory.incomplete:
        return None
    lines = [
        "SCRATCH DUE (report only; this advisory removes nothing, and nothing is removed on age alone):"
    ]
    if inventory.incomplete:
        reasons = "; ".join(inventory.incomplete_reasons) or "no reason recorded"
        lines.append(f"INVENTORY INCOMPLETE: {reasons}, so the count below is a floor.")
    total = sum(due.values())
    noun = "entry" if total == 1 else "entries"
    by_verdict = ", ".join(f"{verdict} {count}" for verdict, count in sorted(due.items()))
    lines.append(f"  - {total} {noun} due" + (f" ({by_verdict})" if by_verdict else ""))
    lines.append(
        f"  Run `{sweep}` for the table and its filing proposals; its `--apply` is the "
        "housekeeping pass's mutating step, held here."
    )
    return "\n".join(lines)


def count_trailing_noop_recovery_ticks(messages: list[TranscriptMessage], marker: str) -> int:
    """Count consecutive no-op recovery ticks at the tail of the transcript.

    Walks newest -> oldest. A *no-op tick* is a user message containing
    ``marker`` whose only follow-up (before the next tick) was a text-only
    assistant stop. The run ends -- and counting stops -- as soon as we hit
    either an assistant message that used a tool (real work happened) or a
    user message that is NOT a recovery tick (a real prompt, or a tool result).

    This is intentionally conservative: any sign of work (a tool_use) in the
    trailing window yields the count so far, so housekeeping never fires while
    the agent is actually doing something.

    Args:
        messages: Transcript messages, oldest first.
        marker: The recovery-tick marker substring to match.

    Returns:
        The number of consecutive trailing no-op recovery ticks.
    """
    count = 0
    for message in reversed(messages):
        if message.role == _ASSISTANT_ROLE:
            if any(block.block_type == _TOOL_USE_BLOCK for block in message.content_blocks):
                return count
            continue
        if message.role in _USER_ROLES:
            if marker in message.content:
                count += 1
                continue
            # A real user prompt or a tool result -> boundary.
            return count
        # Other roles (system, etc.) are skipped.
    return count


class IdleHousekeepingAdvisoryHandler(UserPromptSubmitHandlerBase):
    """After N consecutive no-op recovery ticks, advise a report-first
    housekeeping pass dispatched to specialist sub-agents (beta, opt-in)."""

    _stale_worktree_days = _DayCountOption(_STALE_DAYS_OPTION)

    # Opt-in (beta): it changes how idle time is spent, so it waits for field
    # time. Enable with
    # `handlers.user_prompt_submit.idle_housekeeping_advisory.enabled: true`.
    default_enabled = False

    # Sends an idle session off to do housekeeping nobody asked for: gated on the
    # project's `autonomy:` config (Plan 00498).
    drives_autonomy = True

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.IDLE_HOUSEKEEPING_ADVISORY,
            priority=Priority.IDLE_HOUSEKEEPING_ADVISORY,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.NON_TERMINAL],
        )
        # Defaults; the registry overrides these from handler options via setattr.
        self._noop_threshold: int = _DEFAULT_NOOP_THRESHOLD
        self._max_passes_per_session: int = _DEFAULT_MAX_PASSES_PER_SESSION
        self._reports_dir: str = _DEFAULT_REPORTS_DIR
        # Optional project-defined guidance doc + how it combines with the default.
        self._custom_guidance_doc: str = ""
        self._custom_guidance_mode: str = _DEFAULT_CUSTOM_GUIDANCE_MODE
        # Stale worktree/daemon report (Plan 00470 Task 4.2).
        self._report_stale_checkouts: bool = True
        # Empty means "the repository's own default branch".
        self._base_branch: str = ""
        self._stale_worktree_days = DEFAULT_MAX_IDLE_DAYS
        # The scratch sweep's due entries (Plan 00627) and changed-green refs of gone branches.
        self._report_stale_scratch: bool = True
        self._report_gone_branch_refs: bool = True
        # Per-session housekeeping-pass counter (in-memory; resets on daemon
        # restart, which is acceptable for a bounded beta safety-net feature).
        # Bounded with atomic FIFO eviction.
        self._passes_by_session: BoundedFifoMap[str, int] = BoundedFifoMap(
            max_entries=_MAX_TRACKED_SESSIONS
        )

    @staticmethod
    def validate_options(options: Mapping[str, Any]) -> dict[str, str]:
        """The configured options this handler refuses, keyed by option name.

        Read by ``register_all`` before any value is applied, so a bad one is
        reported at session start while the handler runs on its default.
        """
        problems: dict[str, str] = {}
        for option in (_STALE_DAYS_OPTION,):
            if option in options:
                problem = _day_count_problem(option, options[option])
                if problem is not None:
                    problems[option] = problem
        return problems

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match any string prompt (branching happens in handle)."""
        return isinstance(hook_input.get(HookInputField.PROMPT), str)

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Fire housekeeping guidance once the idle-tick threshold is reached."""
        prompt = hook_input.get(HookInputField.PROMPT)
        if not isinstance(prompt, str):
            return BlockingResult(decision=Decision.ALLOW)

        session_id = str(hook_input.get(HookInputField.SESSION_ID, ""))

        # A real (non-tick) user prompt means new work is starting: reset this
        # session's housekeeping budget and get out of the way.
        if _RECOVERY_MARKER not in prompt:
            self._passes_by_session.pop(session_id, None)
            return BlockingResult(decision=Decision.ALLOW)

        # Recovery tick. Respect the per-session pass cap.
        if self._passes_by_session.get(session_id, 0) >= self._max_passes_per_session:
            return BlockingResult(decision=Decision.ALLOW)

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        if not isinstance(transcript_path, str) or not transcript_path:
            return BlockingResult(decision=Decision.ALLOW)

        reader = TranscriptReader()
        try:
            # Bounded tail read (Plan 00231). ``count_trailing_noop_recovery_ticks``
            # walks ``reversed(messages)`` and returns at the FIRST boundary, so it
            # can never inspect more than the trailing handful — while ``load()``
            # parsed the ENTIRE transcript into dataclasses to supply them. This
            # handler is hot on every recovery tick once enabled, i.e. exactly the
            # long-idle sessions whose transcripts are largest.
            #
            # A truncated window can only ever UNDERCOUNT consecutive ticks, which
            # makes housekeeping fire less eagerly rather than more — the safe
            # direction for an opt-in advisory.
            reader.load_tail(transcript_path)
        except (OSError, ValueError) as exc:
            logger.debug("housekeeping: could not load transcript %s: %s", transcript_path, exc)
            return BlockingResult(decision=Decision.ALLOW)

        count = count_trailing_noop_recovery_ticks(reader.get_messages(), _RECOVERY_MARKER)
        if count < self._noop_threshold:
            return BlockingResult(decision=Decision.ALLOW)

        self._record_pass(session_id)
        return BlockingResult(decision=Decision.ALLOW, context=[self._build_guidance()])

    def _record_pass(self, session_id: str) -> None:
        """Increment this session's pass count, bounding the tracking map.

        The read and the write are two locked steps, not one: a session's
        prompts arrive one at a time, so two increments for the SAME session
        never race, and different sessions touch different keys.
        """
        self._passes_by_session[session_id] = self._passes_by_session.get(session_id, 0) + 1

    def _build_guidance(self) -> str:
        """Compose the injected guidance from the default and any project doc.

        A project may set ``custom_guidance_doc`` to a markdown file (absolute,
        or relative to the project root). ``custom_guidance_mode: replace`` uses
        ONLY that doc; ``additive`` (default) appends it to the built-in
        guidance. A configured-but-unreadable doc fails safe to the default.
        """
        default = self._default_guidance()
        custom = self._load_custom_guidance()
        if custom is None:
            guidance = default
        elif self._custom_guidance_mode == _MODE_REPLACE:
            guidance = custom
        else:
            guidance = (
                f"{default}\n\n---\n\nPROJECT-SPECIFIC HOUSEKEEPING GUIDANCE "
                f"(from {self._custom_guidance_doc}):\n{custom}"
            )
        # One budget for the two scans: their sum must stay under the chain deadline. The
        # scratch report reads one cached file and needs none.
        deadline = ScanDeadline(SCAN_BUDGET_SECONDS)
        reports = (
            self._stale_checkouts_report(deadline),
            self._stale_scratch_report(),
            self._gone_branch_refs_report(deadline),
        )
        return "\n\n".join([guidance, *(report for report in reports if report is not None)])

    def _stale_scratch_report(self) -> str | None:
        """What the scratch sweep has due, or None. Report-first, never deleted."""
        if not self._report_stale_scratch:
            return None
        return scratch_sweep_report(ProjectContext.project_root())

    def _gone_branch_refs_report(self, deadline: ScanDeadline) -> str | None:
        """Changed-green refs of branches that no longer exist, or None. Never deleted."""
        if not self._report_gone_branch_refs:
            return None
        return collect_gone_branch_ref_report(ProjectContext.project_root(), deadline=deadline)

    def _stale_checkouts_report(self, deadline: ScanDeadline) -> str | None:
        """Stale worktrees and daemons found this pass, or None when there are none.

        Report-first (Plan 00470 Task 4.2): the text names what is stale and the
        exact command that clears it, and nothing here runs one. Quiet when
        nothing is stale or the option is off.
        """
        if not self._report_stale_checkouts:
            return None
        # An unset base branch is resolved INSIDE the scan, under its time budget.
        return collect_stale_report(
            ProjectContext.project_root(),
            self._base_branch or None,
            self._stale_worktree_days,
            deadline=deadline,
        )

    def _load_custom_guidance(self) -> str | None:
        """Read the project's custom guidance doc, or None if unset/absent.

        Uses precondition checks (not try/except-return) so the common "unset"
        and "file absent" cases degrade cleanly to the default guidance, while a
        genuine read error (permissions, bad encoding) fails fast into the
        daemon's per-handler fail-open rather than being silently swallowed.
        """
        raw = (self._custom_guidance_doc or "").strip()
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            path = ProjectContext.project_root() / path
        if not path.is_file():
            logger.debug("housekeeping: custom guidance doc not found: %s", path)
            return None
        text = path.read_text(encoding="utf-8").strip()
        return text or None

    def _default_guidance(self) -> str:
        """The built-in housekeeping-mode guidance.

        The audits are the report-only steps of the shared housekeeping pass
        (Plan 00330 Decision 7): this advisory is the idle TRIGGER for the same
        pass the ``housekeeping`` CLI verb prints in full, so the list is
        derived, not restated.
        """
        audits = ", ".join(f"`{' '.join(step.cli_argv)}`" for step in report_only_steps())
        return (
            "🧹 HOUSEKEEPING MODE (idle detected — repeated no-op recovery ticks).\n"
            "The session is caught up: clean tree, nothing to resume, several "
            "consecutive no-op failsafe-recovery ticks. Rather than re-stopping, "
            "spend this idle time on useful, LOW-priority, REPORT-ONLY housekeeping.\n\n"
            "HOW (protect main-thread context — do NOT run the audits inline):\n"
            f"  • Run `{daemon_cli_command_for_docs('housekeeping')}` "
            "and follow the procedure it prints: one "
            "SUB-AGENT per step, each writing a detailed **markdown report "
            f"file** under `{self._reports_dir}/` (e.g. `YYYY-MM-DD-<step>.md`) "
            "and replying with only its verdict, report path and what it "
            "CHANGED — never the audit's output.\n"
            f"  • The report-only steps, in order: {audits}.\n"
            "  • This is REPORT-ONLY (beta): the pass's mutating steps stay HELD "
            "here. Do NOT pass `--apply`, auto-fix, auto-commit, or make "
            "decisions that are the user's to make.\n\n"
            "SHARE the report via: agent-to-agent hand-off, Slack/colleague, or a "
            "GitHub issue. See docs/guides/CREATING_REPORTS.md for the format and "
            "sharing channels.\n\n"
            "RULES: housekeeping is strictly lower priority than real work — a real "
            "user prompt aborts it immediately. When the pass is done (or nothing "
            "actionable remains), summarise what the report covers and stop with "
            "`STOPPING BECAUSE: housekeeping pass complete; report at <path>`. Do "
            "NOT loop: this fires once per idle stretch."
        )

    def get_claude_md(self) -> str | None:
        return (
            "## idle_housekeeping_advisory — report-first idle housekeeping (beta, opt-in)\n\n"
            "When the session is idle and caught up (repeated no-op failsafe-recovery "
            "ticks), this advisory suggests a bounded HOUSEKEEPING MODE: dispatch "
            "specialist housekeeping sub-agents that run read-only audits and write "
            "shareable **markdown report files** (default `untracked/reports/`). The "
            "audits are the report-only steps of the housekeeping pass that "
            f"`{daemon_cli_command_for_docs('housekeeping')}` prints in full (the same pass the "
            "hooks-daemon skill runs on `housekeeping`). It is "
            "REPORT-ONLY — never auto-fix or auto-commit — and strictly lower priority "
            "than real work (a real user prompt aborts it). Off by default; enable via "
            "`handlers.user_prompt_submit.idle_housekeeping_advisory.enabled: true`. "
            "A project can point it at its own doc via the `custom_guidance_doc` option "
            "(`custom_guidance_mode: additive` appends it to the default, `replace` uses "
            "only the project doc). The guidance also lists STALE worktrees (branch merged "
            "into `base_branch`, directory missing, or no commit for `stale_worktree_days`) "
            "and stale daemons (dead pid file, project root gone) with the exact cleanup "
            "command for each; it only names them, never runs them, and stays quiet when "
            "nothing is stale (`report_stale_checkouts: false` turns it off). It also "
            "reports the scratch entries the sweep's cached inventory marks due, by "
            "verdict, and names the `scratch-sweep` dry run that judges them; it never "
            "walks scratch and never suggests a delete (`report_stale_scratch: false` turns "
            "it off) and "
            "`refs/integration/changed-green/*` refs whose branch no longer exists locally "
            "or on a remote (at most 5 named, with one `git update-ref --stdin` command that "
            "deletes every one of them) "
            "(`report_gone_branch_refs: false` turns it off). "
            "See docs/guides/CREATING_REPORTS.md."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Idle housekeeping advisory fires after repeated no-op ticks",
                command='echo "test"',
                description=(
                    "Opt-in advisory (off by default). After N consecutive no-op "
                    "failsafe-recovery ticks it injects housekeeping-mode guidance "
                    "to dispatch report-writing sub-agents. Hard to trigger "
                    "synthetically; covered by unit tests."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"(housekeeping|report)"],
                safety_notes="Advisory only — never blocks; report-only guidance.",
                test_type=TestType.CONTEXT,
                requires_event="UserPromptSubmit event (cannot be triggered by subagent)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
