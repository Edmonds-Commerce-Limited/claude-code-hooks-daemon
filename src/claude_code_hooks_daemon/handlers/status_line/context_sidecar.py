"""Observe-only context sidecar handler (status_line).

Plan 00135 Slice 1. On every status-line render this handler writes a small
JSON "sidecar" recording the current context-window state, so an
out-of-process supervisor (the PTY ``claude-supervise`` typist) can decide
when to inject ``/compact`` — WITHOUT the daemon ever typing anything itself.

This handler is the SENSOR half of the observe-only design boundary
(Plan 00135 Decision A / the ARCH-B pivot): the daemon *observes and records*;
a separate supervisor process *actuates*. Concretely this handler:

- renders NOTHING to the status line (returns an empty ``context``),
- injects NOTHING into the session,
- only writes ``{red, tier, pct, ...}`` atomically to the daemon untracked dir.

The ``red`` flag is the trigger signal (Plan 00135 Decision J): it is computed
via the SAME ``context_tiers`` classifier the status line uses, so
"supervisor should compact" and "status line shows red" can never drift —
change a tier/model/config threshold once and both follow. The supervisor
reads ``red`` straight from the sidecar and never re-thresholds a raw
percentage.

Opt-in (``get_default_enabled() -> False``): it ships dormant and is only
useful when a supervisor is watching. It shares its threshold options with
``model_context`` (``shares_options_with``) so any per-project threshold
override applies to both, keeping the two in lock-step.
"""

import json
import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.core import AdvisoryResult
from claude_code_hooks_daemon.core.handler_bases import StatusLineHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.segment_explanation import SegmentExplanation
from claude_code_hooks_daemon.core.usage_compaction import (
    UsageRiseMeter,
    pre_limit_compaction_due,
    projected_minutes,
    status_context_tokens,
)
from claude_code_hooks_daemon.core.usage_snapshot import UsageTracker, resolve_usage_history_file
from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
    _CONTEXT_TIER_200K_CRITICAL_PCT,
    _CONTEXT_TIER_200K_ORANGE_PCT,
    _CONTEXT_TIER_200K_RED_PCT,
    _CONTEXT_TIER_1000K_CRITICAL_PCT,
    _CONTEXT_TIER_1000K_ORANGE_PCT,
    _CONTEXT_TIER_1000K_RED_PCT,
    CompactWindowTracker,
    TierConfig,
    TierThresholds,
    classify_context,
    is_compact_urgent,
    is_critical,
    is_red,
    read_total_input_tokens,
    tier_window_size,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path
from claude_code_hooks_daemon.utils.usage_environment import load_project_config
from claude_code_hooks_daemon.utils.usage_pause_gate import session_ceiling

logger = logging.getLogger(__name__)

# Subdirectory (under the daemon untracked dir) that holds the per-session
# sidecar files. Kept distinct from the supervisor's own decision.log so the
# sensor output (daemon-written) and actuator output (supervisor-written)
# never collide.
_SIDECAR_SUBDIR = "context-sidecar"

# Bumped when the on-disk schema changes in a way a reader must notice.
_SCHEMA_VERSION = 1

# Sidecar field carrying the pre-limit compaction due record, or null (Plan 00479 Phase 9).
# An extra field: the supervisor reader ignores keys it does not know, so the schema
# version is not bumped.
COMPACT_BEFORE_LIMIT_FIELD = "compact_before_limit"


# Filename stem used when the Status payload carries no usable session id.
_SESSION_ID_FALLBACK = "unknown"

# Any character outside this safe set is replaced with '_' before the session
# id is used as a filename component (session ids are normally UUIDs, but we
# never trust an external value to be path-safe).
_UNSAFE_SESSION_CHARS = re.compile(r"[^A-Za-z0-9_.-]")


def sidecar_path(untracked: Path, session_id: str) -> Path:
    """The per-session sidecar file under ``untracked``; the id is sanitised, never trusted."""
    stem = _UNSAFE_SESSION_CHARS.sub("_", session_id) if session_id else _SESSION_ID_FALLBACK
    return untracked / _SIDECAR_SUBDIR / f"{stem}.json"


class ContextSidecarHandler(StatusLineHandlerBase):
    """Write an observe-only context-state sidecar for the PTY supervisor."""

    # Opt-in: dormant unless a supervisor is watching the sidecar.
    default_enabled = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.CONTEXT_SIDECAR,
            priority=Priority.CONTEXT_SIDECAR,
            terminal=False,
            tags=[HandlerTag.STATUS, HandlerTag.NON_TERMINAL],
            shares_options_with=HandlerID.MODEL_CONTEXT.config_key,
        )
        # Per-tier context thresholds — overridable via config options, and
        # inherited from model_context via shares_options_with so the sidecar's
        # "red" is defined by exactly the same numbers the status line uses.
        self._200k_orange_pct: int = _CONTEXT_TIER_200K_ORANGE_PCT
        self._200k_red_pct: int = _CONTEXT_TIER_200K_RED_PCT
        self._200k_critical_pct: int = _CONTEXT_TIER_200K_CRITICAL_PCT
        self._1000k_orange_pct: int = _CONTEXT_TIER_1000K_ORANGE_PCT
        self._1000k_red_pct: int = _CONTEXT_TIER_1000K_RED_PCT
        self._1000k_critical_pct: int = _CONTEXT_TIER_1000K_CRITICAL_PCT
        # Monotonic per-writer sequence number. Resets to 0 when the daemon
        # restarts (new writer_pid); readers pair it with writer_pid + ts to
        # detect a fresh writer rather than treating a reset as staleness.
        self._seq: int = 0
        # Injectable seam (tests substitute a fake); not a config option.
        self._config_loader: Callable[[], Config] = load_project_config
        # Recent usage readings for the projected-time compaction trigger; lock-guarded
        # inside the meter because status-line renders are concurrent.
        self._rise_meter = UsageRiseMeter()
        # Remembers each session's auto-compact window so red/critical/compact_urgent
        # do not toggle with rounding of used_percentage.
        self._window_tracker = CompactWindowTracker()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Run on every status event (writing is cheap and idempotent)."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Write the context-state sidecar; render/inject nothing.

        Args:
            hook_input: Status event input with model and context_window data

        Returns:
            AdvisoryResult with an empty context (this handler is display-silent)
        """
        ctx_data = hook_input.get("context_window", {})
        used_pct = float(ctx_data.get("used_percentage") or 0)
        window_size = int(ctx_data.get("context_window_size") or 0)
        total_tokens = read_total_input_tokens(ctx_data)
        # Same re-basing as the status line: used_percentage is progress to the
        # auto-compact trigger, so red/critical/compact_urgent are judged by the
        # 200k tier and fire shortly before Claude Code compacts, not at 60% of it.
        session_id = str(hook_input.get(HookInputField.SESSION_ID, "") or "")
        compact_relative = self._window_tracker.is_compact_relative(
            session_id, used_pct, window_size, total_tokens
        )
        tier_size = tier_window_size(window_size, compact_relative=compact_relative)

        model_data = hook_input.get("model", {})
        model_id = str(model_data.get("id", ""))

        cfg = self._build_tier_config()
        tier = classify_context(used_pct, tier_size, cfg)

        self._seq += 1
        payload: dict[str, Any] = {
            "schema_version": _SCHEMA_VERSION,
            "red": is_red(used_pct, tier_size, cfg),
            "critical": is_critical(used_pct, tier_size, cfg),
            "compact_urgent": is_compact_urgent(used_pct, tier_size, cfg),
            "tier": tier.value,
            "pct": used_pct,
            "window_size": window_size,
            "total_input_tokens": total_tokens,
            "cost_usd": self._read_cost(hook_input),
            "effort": self._read_effort(hook_input),
            "session_id": session_id,
            "model_id": model_id,
            "ts": self._now(),
            "seq": self._seq,
            "writer_pid": os.getpid(),
            COMPACT_BEFORE_LIMIT_FIELD: self._guarded_compact_before_limit(hook_input),
        }

        self._write_sidecar(session_id, payload)
        return AdvisoryResult(context=[])

    def _guarded_compact_before_limit(
        self, hook_input: dict[str, Any]
    ) -> dict[str, str | float | int] | None:
        """``_compact_before_limit``, or None when it fails, so the sidecar is still written."""
        due: dict[str, str | float | int] | None = None
        try:
            due = self._compact_before_limit(hook_input)
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "compact_before_limit is an optional sidecar field; the red/critical "
                    "signals must still be written"
                ),
            )
        return due

    def _compact_before_limit(
        self, hook_input: dict[str, Any]
    ) -> dict[str, str | float | int] | None:
        """The pre-limit compaction due record for this render, or None (Plan 00479 Task 9.2).

        Usage is read from this payload's own ``rate_limits`` through a throwaway
        tracker (the shared parser, nothing persisted); a payload without usable
        usage is never due. The context size is the payload's ``used_percentage``
        of ``context_window_size``.
        """
        now = self._now()
        tracker = UsageTracker()
        tracker.update_from_status_event(hook_input, now=now)
        snapshot = tracker.latest(now=now)
        if snapshot is None:
            return None
        minutes = projected_minutes(
            self._rise_meter, snapshot, now, history_file=resolve_usage_history_file
        )
        config = self._config_loader()
        due = pre_limit_compaction_due(
            snapshot,
            status_context_tokens(hook_input),
            config.usage_compaction,
            session_ceiling(config, hook_input),
            now=now,
            minutes_to_limit=minutes,
        )
        return None if due is None else due.as_dict()

    def _read_cost(self, hook_input: dict[str, Any]) -> float | None:
        """Extract session cost in USD if the payload carries it, else None.

        The Status payload's ``cost.total_cost_usd`` is best-effort (not every
        Claude Code version sends it), so this is nullable by design — the
        supervisor treats a missing cost as "unknown", never as zero.
        """
        cost_data = hook_input.get("cost")
        if isinstance(cost_data, dict):
            total = cost_data.get("total_cost_usd")
            if total is not None:
                return float(total)
        return None

    def _read_effort(self, hook_input: dict[str, Any]) -> str | None:
        """Extract the live effort level if the payload carries it, else None.

        Only the live ``effort.level`` field counts (Plan 00278): a session-only
        override is visible nowhere else, and the sensor must report what the
        session is actually running — the settings.json fallback is a display
        concern, not a sensor concern. Nullable by design: readers treat a
        missing level as "unknown", never as a specific tier.
        """
        effort_data = hook_input.get("effort")
        if isinstance(effort_data, dict):
            level = effort_data.get("level")
            if isinstance(level, str):
                return level
        return None

    def _write_sidecar(self, session_id: str, payload: dict[str, Any]) -> None:
        """Atomically write ``payload`` to the per-session sidecar file.

        Atomicity (tmp write + ``Path.replace()``) guarantees a concurrent
        reader never sees a half-written JSON document. Failures are logged,
        never silently swallowed, and never propagated into the status-line
        render.
        """
        try:
            final_path = sidecar_path(ProjectContext.daemon_untracked_dir(), session_id)
            final_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = unique_temp_path(final_path)

            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            tmp_path.replace(final_path)
        except RuntimeError as e:
            # ProjectContext not initialised (default-config / standalone
            # entry-point branch). Skip rather than fail the dispatch.
            log_and_continue(
                logger,
                e,
                reason="without a project context there is nowhere to write the context sidecar, so the supervisor reads none; the status line render itself proceeds",
            )
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason="an unwritable context sidecar loses only this render's context figure for the supervisor; the next render writes a fresh one and the status line proceeds",
            )

    def _now(self) -> float:
        """Return the current epoch time (seam for deterministic tests)."""
        return time.time()

    def _build_tier_config(self) -> TierConfig:
        """Build a TierConfig from this handler's (possibly overridden) options.

        Mirrors ``ModelContextHandler._build_tier_config`` so both surfaces
        classify against identical thresholds (Plan 00135 Decision J).
        """
        return TierConfig(
            t200k=TierThresholds(
                orange_pct=self._200k_orange_pct,
                red_pct=self._200k_red_pct,
                critical_pct=self._200k_critical_pct,
            ),
            t1000k=TierThresholds(
                orange_pct=self._1000k_orange_pct,
                red_pct=self._1000k_red_pct,
                critical_pct=self._1000k_critical_pct,
            ),
        )

    def explain_segment(self) -> SegmentExplanation:
        """Describe this segment; it never has a visible icon (see body)."""
        sidecar_count = 0
        try:
            sidecar_dir = ProjectContext.daemon_untracked_dir() / _SIDECAR_SUBDIR
            if sidecar_dir.is_dir():
                sidecar_count = sum(
                    1 for p in sidecar_dir.glob("*.json") if not p.name.startswith(".")
                )
            current_value = (
                f"Not shown in the status line — it never renders an icon. "
                f"{sidecar_count} per-session sidecar file(s) currently on disk."
            )
        except RuntimeError as e:
            logger.debug("Failed to resolve daemon untracked dir for explain_segment: %s", e)
            current_value = f"Not shown in the status line — it never renders an icon ({e})."
        return SegmentExplanation(
            glyphs=(),
            name="Context Sidecar",
            what_it_is=(
                "An observe-only sensor: writes this session's context-usage state to "
                "disk (for the ccy PTY supervisor to read) but never renders anything "
                "itself. Opt-in, off by default."
            ),
            how_to_read="No glyph — this segment never appears in the visible status line.",
            current_value=current_value,
        )

    def get_claude_md(self) -> str | None:
        # Observe-only: writes nothing to the session and blocks nothing, so
        # there is no handler behaviour an agent needs to avoid fighting.
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="context sidecar handler test",
                command='echo "test"',
                description="Tests that the observe-only context sidecar handler runs",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r".*"],
                safety_notes="Observe-only status handler - writes a sidecar, injects nothing",
                test_type=TestType.CONTEXT,
                requires_event="StatusLine event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
