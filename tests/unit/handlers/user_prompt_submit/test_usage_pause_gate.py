"""Tests for UsagePauseGateHandler (Plan 00479 Tasks 4.1, 4.6, 4.7).

The UserPromptSubmit gate pauses a session whose host usage ceiling is reached.
``decision: "block"`` shows its reason to the USER and never adds it to the
model's context, so the directive that makes the model replace its crons is
delivered as ``additionalContext`` on an ALLOWED prompt; every later prompt
while the pause holds (cron tick, supervisor message, anything) is blocked
before it reaches the model, except the one-shot resume cron.

Every test uses an isolated tmp dir for the pause record and injects the usage
snapshot, so nothing here touches a live daemon's snapshot or a real session.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.fake_proc import (
    DAEMON_ARGV,
    INITIAL_WORKER_ARGV,
    SPARE_WORKER_ARGV,
    add_proc,
    add_thread,
)

from claude_code_hooks_daemon.config.models import (
    Config,
    HostConfig,
    PersistentCronConfig,
    PersistentCronsConfig,
    UsageBackstopConfig,
    UsageCeilingConfig,
)
from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.handlers.post_tool_use.recovery_cron_advisor import (
    CANONICAL_CRON_PROMPT,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.usage_pause_gate import (
    UsagePauseGateHandler,
)
from claude_code_hooks_daemon.utils import usage_pause_gate as gate
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.usage_pause import (
    WINDOW_FIVE_HOUR,
    UsagePause,
    override_path,
    read_usage_pause,
    write_usage_override,
    write_usage_pause,
)

_SESSION = "sess-1"
_HOST = "runner"
_NOW = 1_790_000_000.0
_FIVE_RESET = int(_NOW + 3 * 3600)
_SEVEN_RESET = int(_NOW + 3 * 86400)


def _config(
    limit: float | None = 80.0, *, jobs: list[PersistentCronConfig] | None = None
) -> Config:
    hosts = (
        {_HOST: HostConfig(usage_ceiling=UsageCeilingConfig(max_used_percent=limit))}
        if limit is not None
        else {}
    )
    return Config(
        hosts=hosts,
        persistent_crons=PersistentCronsConfig(enabled=bool(jobs), jobs=jobs or []),
    )


def _snapshot(five: float | None = None, seven: float | None = None) -> UsageSnapshot:
    return UsageSnapshot(
        five_hour=UsageWindow(five, _FIVE_RESET, _NOW) if five is not None else None,
        seven_day=UsageWindow(seven, _SEVEN_RESET, _NOW) if seven is not None else None,
    )


def _handler(
    tmp_path: Path,
    *,
    config: Config | None = None,
    snapshot: UsageSnapshot | None = None,
) -> UsagePauseGateHandler:
    handler = UsagePauseGateHandler()
    handler._clock = lambda: _NOW
    handler._config_loader = lambda: config if config is not None else _config()
    handler._usage_loader = lambda now: snapshot
    return handler


def _input(prompt: str = "please do the next thing", session: str = _SESSION) -> dict[str, Any]:
    return {
        "prompt": prompt,
        "session_id": session,
        "hooks_daemon_hostname": _HOST,
    }


def _run(handler: UsagePauseGateHandler, tmp_path: Path, hook_input: dict[str, Any]) -> Any:
    with patch.object(ProjectContext, "daemon_untracked_dir", return_value=tmp_path):
        assert handler.matches(hook_input) is True
        return handler.handle(hook_input)


def _record(tmp_path: Path, *, session: str = _SESSION, resume_at: float = _NOW + 3600) -> None:
    write_usage_pause(
        tmp_path,
        UsagePause(
            session_id=session,
            paused_at=min(_NOW - 60, resume_at - 3600),
            resume_at=resume_at,
            window=WINDOW_FIVE_HOUR,
            used_percentage=91.0,
            ceiling=80.0,
            reason="five_hour window at 91% (ceiling 80%)",
        ),
    )


class TestInit:
    def test_identity_and_priority(self) -> None:
        handler = UsagePauseGateHandler()
        assert handler.name == HandlerID.USAGE_PAUSE_GATE.display_name
        assert handler.priority == Priority.USAGE_PAUSE_GATE

    def test_terminal_so_a_held_prompt_reaches_no_later_handler(self) -> None:
        """Only a DENY ends the chain (an ALLOW never does, core/chain.py), so the
        entry and lift directives, which ride on ALLOWs, are unaffected."""
        assert UsagePauseGateHandler().terminal is True


class TestDataSafety:
    """Task 4.7: missing data never pauses a session, and a debug line says why."""

    def test_no_ceiling_for_the_host(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=99.0))
        with caplog.at_level(logging.DEBUG):
            result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "no usage ceiling" in caplog.text

    def test_unknown_hostname(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=99.0))
        hook_input = _input()
        hook_input["hooks_daemon_hostname"] = "somewhere-else"
        result = _run(handler, tmp_path, hook_input)
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_no_snapshot(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        handler = _handler(tmp_path, snapshot=None)
        with caplog.at_level(logging.DEBUG):
            result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "no usage snapshot" in caplog.text

    def test_snapshot_with_no_windows(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot())
        assert _run(handler, tmp_path, _input()).decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_below_the_ceiling(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=79.9, seven=10.0))
        with caplog.at_level(logging.DEBUG):
            result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        assert not result.context
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "below" in caplog.text

    def test_no_project_context_fails_open(self) -> None:
        handler = UsagePauseGateHandler()
        handler._clock = lambda: _NOW
        handler._config_loader = lambda: _config()
        handler._usage_loader = lambda now: _snapshot(five=99.0)
        with patch.object(ProjectContext, "daemon_untracked_dir", side_effect=RuntimeError("x")):
            result = handler.handle(_input())
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_a_failed_record_write_fails_open(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=99.0))
        with patch(
            "claude_code_hooks_daemon.utils.usage_pause_gate.write_usage_pause",
            side_effect=OSError("disk full"),
        ):
            result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        assert not result.context


class TestEntry:
    """Task 4.1: reaching the ceiling records the pause and delivers the directive."""

    def test_at_the_ceiling_the_pause_is_recorded(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=80.0))
        _run(handler, tmp_path, _input())
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.window == WINDOW_FIVE_HOUR
        assert pause.resume_at == _FIVE_RESET + gate.RESUME_MARGIN_SECONDS
        assert pause.ceiling == 80.0

    def test_the_directive_rides_on_an_allowed_prompt(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.4))
        result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "five_hour" in text
        assert "91%" in text
        assert "80%" in text
        assert "CronList" in text and "CronDelete" in text and "CronCreate" in text
        assert "[tick:usage-resume]" in text
        assert "Do NOT act on" in text

    def test_the_resume_time_is_the_latest_reset_among_breached_windows(
        self, tmp_path: Path
    ) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=95.0, seven=85.0))
        _run(handler, tmp_path, _input())
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at == _SEVEN_RESET + gate.RESUME_MARGIN_SECONDS

    def test_a_cron_tick_that_trips_the_ceiling_also_gets_the_directive(
        self, tmp_path: Path
    ) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=95.0))
        result = _run(handler, tmp_path, _input(CANONICAL_CRON_PROMPT))
        assert result.decision == Decision.ALLOW
        assert "CronCreate" in "\n".join(result.context)


def _record_due(tmp_path: Path, *, session: str = _SESSION) -> None:
    """A record whose resume time has come: the recurring resume cron's tick now counts."""
    _record(tmp_path, session=session, resume_at=_NOW - 30)


class TestWhilePaused:
    def test_an_ordinary_prompt_is_blocked_before_the_model(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input("please do the next thing"))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "paused" in result.reason.lower()

    def test_a_failsafe_cron_tick_is_blocked(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        assert _run(handler, tmp_path, _input(CANONICAL_CRON_PROMPT)).decision == Decision.DENY

    def test_a_declared_job_tick_is_blocked(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        assert _run(handler, tmp_path, _input("[tick:job:x]\nwork")).decision == Decision.DENY

    def test_the_block_reason_names_the_resume_time(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input())
        assert result.reason is not None
        assert gate.resume_time_text(_NOW + 3600) in result.reason

    def test_another_session_is_not_blocked(self, tmp_path: Path) -> None:
        _record(tmp_path, session="someone-else")
        handler = _handler(tmp_path, snapshot=None)
        assert _run(handler, tmp_path, _input()).decision == Decision.ALLOW

    def test_an_expired_record_no_longer_blocks(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW - 7200)
        handler = _handler(tmp_path, snapshot=None)
        assert _run(handler, tmp_path, _input()).decision == Decision.ALLOW


class TestResume:
    """Task 4.6: the resume cron's tick re-reads usage."""

    def test_below_the_ceiling_lifts_the_pause(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        text = "\n".join(result.context)
        assert "PAUSE LIFTED" in text
        assert "CronList" in text
        assert "continue" in text.lower()

    def test_a_window_past_its_reset_reads_as_absent_so_the_pause_lifts(
        self, tmp_path: Path
    ) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=None)
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "PAUSE LIFTED" in "\n".join(result.context)

    def test_still_over_refreshes_the_pause_and_asks_for_the_next_resume_cron(
        self, tmp_path: Path
    ) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=30.0, seven=85.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at == _SEVEN_RESET + gate.RESUME_MARGIN_SECONDS
        text = "\n".join(result.context)
        assert "STILL OVER" in text
        assert "Do NOT create another" in text  # the recurring resume cron is already in place

    def test_an_early_resume_tick_is_dropped_at_zero_cost_and_the_pause_holds(
        self, tmp_path: Path
    ) -> None:
        """Round 4 R3-2: the cron fires every ten minutes, so ticks before resume_at are noise."""
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))  # still over the ceiling
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.DENY
        assert not result.context
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_the_first_tick_at_the_resume_time_lifts_the_pause(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "PAUSE LIFTED" in "\n".join(result.context)

    def test_a_tick_one_second_early_over_the_ceiling_is_dropped(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 1)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        assert _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).decision == Decision.DENY

    def test_the_lift_tells_the_model_to_delete_the_recurring_resume_cron(
        self, tmp_path: Path
    ) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        text = "\n".join(_run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).context)
        assert text.index("[tick:usage-resume]") < text.index("Re-establish")
        assert "CronDelete" in text

    def test_a_resume_tick_with_no_record_still_lifts_when_under(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert "PAUSE LIFTED" in "\n".join(result.context)

    def test_a_resume_tick_with_no_ceiling_configured_lifts(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=99.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert "PAUSE LIFTED" in "\n".join(result.context)
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_the_lift_directive_carries_the_declared_jobs(self, tmp_path: Path) -> None:
        job = PersistentCronConfig(
            id="issue-sdlc", schedule="*/20 * * * *", prompt="Run the issue loop."
        )
        handler = _handler(tmp_path, config=_config(jobs=[job]), snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        text = "\n".join(result.context)
        assert "issue-sdlc" in text
        assert "*/20 * * * *" in text
        assert "[tick:job:issue-sdlc]" in text

    def test_a_later_thread_is_not_told_to_recreate_the_declared_jobs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Plan 00470 Task 6.4: only the initial thread holds the declared crons."""
        proc = tmp_path / "proc"
        proc.mkdir()
        add_proc(proc, 1, 0, ["init"])
        add_proc(proc, 589, 1, DAEMON_ARGV, start=777)
        add_thread(proc, 589, 591, 700, INITIAL_WORKER_ARGV)
        add_thread(proc, 589, 592, 701, SPARE_WORKER_ARGV)
        job = PersistentCronConfig(
            id="issue-sdlc", schedule="*/20 * * * *", prompt="Run the issue loop."
        )

        def lifted_text(session: str, pid: int) -> str:
            handler = _handler(tmp_path, config=_config(jobs=[job]), snapshot=_snapshot(five=10.0))
            monkeypatch.setattr(handler, "_proc_root", lambda: proc)
            monkeypatch.setattr(handler, "_thread_groups_path", lambda: tmp_path / "groups.json")
            hook_input = {**_input(gate.USAGE_RESUME_PROMPT, session), "hooks_daemon_peer_pid": pid}
            return "\n".join(_run(handler, tmp_path, hook_input).context)

        assert "issue-sdlc" in lifted_text("initial", 700)
        later = lifted_text("later", 701)
        assert "PAUSE LIFTED" in later
        assert "issue-sdlc" not in later

    def test_the_lift_directive_carries_the_failsafe_cron_when_none_is_declared(
        self, tmp_path: Path
    ) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert "[tick:failsafe]" in "\n".join(result.context)

    def test_a_failed_clear_does_not_claim_a_lift(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        with patch(
            "claude_code_hooks_daemon.utils.usage_pause_gate.clear_usage_pause",
            side_effect=OSError("denied"),
        ):
            result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "LIFTED" not in text
        assert "NOT lifted" in text

    def test_a_window_resetting_in_seconds_still_over_stays_paused_with_a_future_cron(
        self, tmp_path: Path
    ) -> None:
        """Round 2 N5: never say usage is back under unless a fresh read shows it."""
        _record_due(tmp_path)
        near = UsageSnapshot(five_hour=UsageWindow(95.0, int(_NOW + 30), _NOW), seven_day=None)
        handler = _handler(tmp_path, snapshot=near)
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        text = "\n".join(result.context)
        assert "STILL OVER" in text
        assert "usage is back under" not in text
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at >= _NOW + gate.RESUME_MARGIN_SECONDS

    def test_the_verified_lift_says_usage_is_back_under(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert "back under the ceiling" in "\n".join(result.context)

    def test_an_override_that_ends_the_pause_does_not_claim_usage_is_under(
        self, tmp_path: Path
    ) -> None:
        _record_due(tmp_path)
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        text = "\n".join(result.context)
        assert "NOT confirmed" in text
        assert "usage is back under" not in text
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_a_pause_that_cannot_be_renewed_does_not_claim_usage_is_under(
        self, tmp_path: Path
    ) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=95.0))
        with patch(
            "claude_code_hooks_daemon.utils.usage_pause_gate.write_usage_pause",
            side_effect=OSError("full"),
        ):
            result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        text = "\n".join(result.context)
        assert "usage is back under" not in text


def _snapshot_observed(
    *, five: float | None = None, seven: float | None = None, age: float
) -> UsageSnapshot:
    """A snapshot whose windows were last observed ``age`` seconds before now."""
    seen = _NOW - age
    return UsageSnapshot(
        five_hour=UsageWindow(five, _FIVE_RESET, seen) if five is not None else None,
        seven_day=UsageWindow(seven, _SEVEN_RESET, seen) if seven is not None else None,
    )


class TestEarlyTickReadsAFreshSnapshot:
    """Issue #132: an early resume tick consults a FRESH snapshot instead of dropping unread."""

    def test_field_case_a_new_account_under_the_ceiling_lifts_a_pause_days_from_resume(
        self, tmp_path: Path
    ) -> None:
        _record(tmp_path, resume_at=_NOW + 2.5 * 86400)
        handler = _handler(tmp_path, snapshot=_snapshot_observed(seven=19.0, age=5.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        text = "\n".join(result.context)
        assert "PAUSE LIFTED" in text
        assert "back under" in text.lower()  # a verified lift

    def test_a_reading_exactly_at_the_freshness_limit_counts(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        snapshot = _snapshot_observed(five=10.0, age=gate.EARLY_READING_MAX_AGE_SECONDS)
        result = _run(
            _handler(tmp_path, snapshot=snapshot), tmp_path, _input(gate.USAGE_RESUME_PROMPT)
        )
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_a_reading_one_second_past_the_freshness_limit_is_dropped_unread(
        self, tmp_path: Path
    ) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        snapshot = _snapshot_observed(five=10.0, age=gate.EARLY_READING_MAX_AGE_SECONDS + 1)
        result = _run(
            _handler(tmp_path, snapshot=snapshot), tmp_path, _input(gate.USAGE_RESUME_PROMPT)
        )
        assert result.decision == Decision.DENY
        assert not result.context
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_one_stale_window_makes_the_whole_reading_stale(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        snapshot = UsageSnapshot(
            five_hour=UsageWindow(10.0, _FIVE_RESET, _NOW - 1),
            seven_day=UsageWindow(10.0, _SEVEN_RESET, _NOW - 10_000),
        )
        result = _run(
            _handler(tmp_path, snapshot=snapshot), tmp_path, _input(gate.USAGE_RESUME_PROMPT)
        )
        assert result.decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_no_snapshot_drops_the_tick(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        result = _run(_handler(tmp_path, snapshot=None), tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_snapshot_with_no_windows_drops_the_tick(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, snapshot=UsageSnapshot(five_hour=None, seven_day=None))
        assert _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).decision == Decision.DENY

    def test_an_unreadable_snapshot_drops_the_tick(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path)

        def unreadable(_now: float) -> UsageSnapshot | None:
            raise OSError("snapshot file unreadable")

        handler._usage_loader = unreadable
        assert _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_still_over_on_another_accounts_window_silently_re_bases_the_resume_time(
        self, tmp_path: Path
    ) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)  # recorded against a five-hour window
        handler = _handler(tmp_path, snapshot=_snapshot_observed(seven=85.0, age=5.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.DENY
        assert not result.context  # a silent re-base costs the model no turn
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at == _SEVEN_RESET + gate.RESUME_MARGIN_SECONDS
        assert pause.paused_at == _NOW - 60  # when it began is not rewritten

    def test_still_over_with_the_same_resume_time_leaves_the_record_alone(
        self, tmp_path: Path
    ) -> None:
        resume_at = _FIVE_RESET + gate.RESUME_MARGIN_SECONDS + gate.REBASE_TOLERANCE_SECONDS
        _record(tmp_path, resume_at=resume_at)
        before = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot_observed(five=91.0, age=5.0))
        assert _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) == before

    def test_a_difference_past_the_tolerance_is_re_based(self, tmp_path: Path) -> None:
        resume_at = _FIVE_RESET + gate.RESUME_MARGIN_SECONDS + gate.REBASE_TOLERANCE_SECONDS + 1
        _record(tmp_path, resume_at=resume_at)
        handler = _handler(tmp_path, snapshot=_snapshot_observed(five=91.0, age=5.0))
        assert _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).decision == Decision.DENY
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at == _FIVE_RESET + gate.RESUME_MARGIN_SECONDS

    def test_a_failed_re_base_write_keeps_the_old_record(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, snapshot=_snapshot_observed(seven=85.0, age=5.0))
        with patch.object(gate, "write_usage_pause", side_effect=OSError("disk full")):
            result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.DENY
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at == _NOW + 3600

    def test_a_failed_clear_on_the_early_lift_does_not_claim_a_lift(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, snapshot=_snapshot_observed(five=10.0, age=5.0))
        with patch(
            "claude_code_hooks_daemon.handlers.user_prompt_submit.usage_pause_gate.clear_pause",
            return_value=False,
        ):
            result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert "PAUSE LIFTED" not in "\n".join(result.context)

    def test_no_ceiling_for_the_host_lifts_an_early_pause(self, tmp_path: Path) -> None:
        _record(tmp_path, resume_at=_NOW + 3600)
        handler = _handler(tmp_path, config=_config(limit=None), snapshot=None)
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None


class TestHeldPromptReResolvesTheCeiling:
    """Plan 00479 C2(a): a held prompt re-checks the ceiling, so the owner is never
    locked out by a stale record."""

    def test_a_host_that_no_longer_has_a_ceiling_lifts_the_pause(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=99.0))
        result = _run(handler, tmp_path, _input("an owner prompt"))
        assert result.decision == Decision.ALLOW
        assert "PAUSE LIFTED" in "\n".join(result.context)
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_usage_below_the_ceiling_lifts_the_pause(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=5.0))
        result = _run(handler, tmp_path, _input("an owner prompt"))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_a_window_past_its_reset_reads_absent_and_lifts_the_pause(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=None)
        result = _run(handler, tmp_path, _input("an owner prompt"))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_still_over_holds_the_prompt(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        assert _run(handler, tmp_path, _input("an owner prompt")).decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_failed_clear_on_the_hold_path_does_not_claim_a_lift(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=None)
        with patch(
            "claude_code_hooks_daemon.utils.usage_pause_gate.clear_usage_pause",
            side_effect=OSError("denied"),
        ):
            result = _run(handler, tmp_path, _input("an owner prompt"))
        text = "\n".join(result.context)
        assert "LIFTED" not in text
        assert "NOT lifted" in text


class TestNoSessionId:
    """Plan 00479 minor 1: no session id never pauses and never holds."""

    def test_never_pauses(self, tmp_path: Path) -> None:
        handler = _handler(tmp_path, snapshot=_snapshot(five=99.0))
        hook_input = _input()
        del hook_input["session_id"]
        result = _run(handler, tmp_path, hook_input)
        assert result.decision == Decision.ALLOW
        assert not result.context
        assert list(tmp_path.rglob("*.usage-paused")) == []

    def test_never_holds(self, tmp_path: Path) -> None:
        _record(tmp_path, session="unknown")
        handler = _handler(tmp_path, snapshot=_snapshot(five=99.0))
        hook_input = _input()
        del hook_input["session_id"]
        assert _run(handler, tmp_path, hook_input).decision == Decision.ALLOW


class TestEntryNearReset:
    """Round 2 N5/N6: there is no "too close to pause" shortcut."""

    def test_a_reset_seconds_away_still_pauses_with_a_future_resume_cron(
        self, tmp_path: Path
    ) -> None:
        near = UsageSnapshot(five_hour=UsageWindow(95.0, int(_NOW + 30), _NOW), seven_day=None)
        handler = _handler(tmp_path, snapshot=near)
        result = _run(handler, tmp_path, _input())
        assert result.decision == Decision.ALLOW
        assert "USAGE CEILING REACHED" in "\n".join(result.context)
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.resume_at >= _NOW + gate.RESUME_MARGIN_SECONDS


class TestOwnerOverride:
    """Round 2 N4: after ``usage-pause clear`` no gate starts a pause until the window resets."""

    def test_the_next_prompt_is_not_re_paused_while_the_override_is_valid(
        self, tmp_path: Path
    ) -> None:
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        result = _run(handler, tmp_path, _input("owner: I cleared it, do the thing"))
        assert result.decision == Decision.ALLOW
        assert "USAGE CEILING REACHED" not in "\n".join(result.context)
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_the_prompt_says_the_ceiling_is_suppressed_while_usage_is_over(
        self, tmp_path: Path
    ) -> None:
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        result = _run(handler, tmp_path, _input("owner: carry on"))
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "five_hour" in text
        assert "90%" in text
        assert "80%" in text
        assert "override" in text

    def test_no_notice_while_the_override_is_valid_but_usage_is_under(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        result = _run(handler, tmp_path, _input("owner: carry on"))
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_a_raising_usage_loader_under_an_override_still_allows(self, tmp_path: Path) -> None:
        """The gate is a SAFETY handler: an exception would become a DENY of every prompt."""
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))

        def boom(_now: float) -> UsageSnapshot | None:
            raise RuntimeError("snapshot parse bug")

        handler._usage_loader = boom
        result = _run(handler, tmp_path, _input("owner: carry on"))
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_no_notice_without_usage_data(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=None)
        assert not _run(handler, tmp_path, _input()).context

    def test_no_notice_for_synthetic_traffic(self, tmp_path: Path) -> None:
        """A probe's exemption is an override too; its verdict must not gain context."""
        write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        hook_input = {**_input(), "synthetic_source": "test-probe"}
        assert not _run(handler, tmp_path, hook_input).context

    def test_the_override_ends_with_its_window(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, _SESSION, until=_NOW + 10, now=_NOW)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        handler._clock = lambda: _NOW + 11
        result = _run(handler, tmp_path, _input("later"))
        assert "USAGE CEILING REACHED" in "\n".join(result.context)


def _override(tmp_path: Path) -> None:
    write_usage_override(tmp_path, _SESSION, until=_NOW + 3600, now=_NOW)


def _unreadable_override(tmp_path: Path) -> None:
    """A marker that exists but cannot be read: a directory sits where the file should."""
    override_path(tmp_path, _SESSION).mkdir(parents=True)


def _backstop_config(limit: float | None = 80.0, **backstop: Any) -> Config:
    base = _config(limit)
    if not backstop:
        return base
    return Config(hosts=base.hosts, usage_backstop=UsageBackstopConfig.model_validate(backstop))


class TestBackstopPausesThroughTheOverride:
    """Plan 00479 Task 6.2: at 95% of either window the override no longer suppresses the pause."""

    def test_a_window_at_the_backstop_pauses_despite_the_override(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=95.0))
        result = _run(handler, tmp_path, _input("carry on"))
        assert result.decision == Decision.ALLOW
        assert "USAGE CEILING REACHED" in "\n".join(result.context)
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert "backstop" in pause.reason

    def test_the_seven_day_window_trips_it_too(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(seven=96.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_just_below_the_backstop_the_override_still_holds(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=94.9))
        result = _run(handler, tmp_path, _input("carry on"))
        assert "USAGE CEILING REACHED" not in "\n".join(result.context)
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_a_host_with_no_ceiling_is_still_paused_at_the_backstop(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=97.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_the_threshold_is_configurable(self, tmp_path: Path) -> None:
        _override(tmp_path)
        config = _backstop_config(threshold_percent=90)
        handler = _handler(tmp_path, config=config, snapshot=_snapshot(five=91.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_per_window_threshold_beats_the_shared_one(self, tmp_path: Path) -> None:
        _override(tmp_path)
        config = _backstop_config(threshold_percent=90, five_hour=99)
        handler = _handler(tmp_path, config=config, snapshot=_snapshot(five=96.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_switched_off_the_override_suppresses_as_before(self, tmp_path: Path) -> None:
        _override(tmp_path)
        config = _backstop_config(enabled=False)
        handler = _handler(tmp_path, config=config, snapshot=_snapshot(five=99.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_without_an_override_the_hosts_own_ceiling_decides(self, tmp_path: Path) -> None:
        """The backstop only caps the override; a host with a higher ceiling keeps it."""
        handler = _handler(tmp_path, config=_config(99.0), snapshot=_snapshot(five=96.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_an_unreadable_marker_does_not_suppress_the_backstop(self, tmp_path: Path) -> None:
        """No known end counts as an override, and an override never beats the backstop."""
        _unreadable_override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=96.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_an_unreadable_marker_still_suppresses_below_the_backstop(self, tmp_path: Path) -> None:
        _unreadable_override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        result = _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None
        assert "cannot be read" in "\n".join(result.context)


class TestBackstopNeverBelowTheHostCeiling:
    """The backstop only applies above the host's ceiling: an override never pauses EARLIER."""

    def test_a_window_between_the_backstop_and_a_higher_ceiling_is_not_paused(
        self, tmp_path: Path
    ) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(98.0), snapshot=_snapshot(five=96.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_a_window_at_the_higher_ceiling_is_paused(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(98.0), snapshot=_snapshot(five=98.5))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_lower_ceiling_leaves_the_backstop_in_force(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(80.0), snapshot=_snapshot(five=94.0))
        _run(handler, tmp_path, _input("carry on"))
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_the_ceiling_is_taken_per_window(self, tmp_path: Path) -> None:
        _override(tmp_path)
        config = Config(
            hosts={
                _HOST: HostConfig(usage_ceiling=UsageCeilingConfig(five_hour=99.0, seven_day=80.0))
            }
        )
        handler = _handler(tmp_path, config=config, snapshot=_snapshot(five=96.0, seven=96.0))
        _run(handler, tmp_path, _input("carry on"))
        pause = read_usage_pause(tmp_path, _SESSION, now=_NOW)
        assert pause is not None
        assert pause.window == "seven_day"


class TestOverrideNoticeNamesTheBackstop:
    def test_a_readable_marker_names_the_backstop_not_a_never_paused_claim(
        self, tmp_path: Path
    ) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        text = "\n".join(_run(handler, tmp_path, _input("carry on")).context)
        assert "backstop" in text
        assert "95%" in text
        assert "while the override lasts" not in text

    def test_an_unreadable_marker_names_the_backstop_too(self, tmp_path: Path) -> None:
        _unreadable_override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        text = "\n".join(_run(handler, tmp_path, _input("carry on")).context)
        assert "NOT paused even if usage is over the ceiling" not in text
        assert "95%" in text

    def test_with_the_backstop_off_the_notice_says_it_is_off_and_names_no_percentage(
        self, tmp_path: Path
    ) -> None:
        _override(tmp_path)
        config = _backstop_config(enabled=False)
        handler = _handler(tmp_path, config=config, snapshot=_snapshot(five=90.0))
        text = "\n".join(_run(handler, tmp_path, _input("carry on")).context)
        assert "backstop is off" in text
        assert "95%" not in text


class TestBackstopPauseHolds:
    def test_a_held_prompt_is_not_lifted_by_a_host_without_a_ceiling(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=97.0))
        _run(handler, tmp_path, _input("starts the pause"))
        result = _run(handler, tmp_path, _input("a later prompt"))
        assert result.decision == Decision.DENY

    def test_the_held_prompt_lifts_once_usage_is_below_the_backstop(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=97.0))
        _run(handler, tmp_path, _input("starts the pause"))
        handler._usage_loader = lambda now: _snapshot(five=90.0)
        result = _run(handler, tmp_path, _input("a later prompt"))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is None

    def test_an_early_resume_tick_keeps_a_backstop_pause_without_a_ceiling(
        self, tmp_path: Path
    ) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, config=_config(None), snapshot=_snapshot(five=97.0))
        _run(handler, tmp_path, _input("starts the pause"))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert result.decision == Decision.DENY
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_due_resume_tick_still_over_the_backstop_stays_paused(self, tmp_path: Path) -> None:
        _override(tmp_path)
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=97.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        assert "STILL OVER" in "\n".join(result.context)
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None


class TestResumeUnderAnOverrideCarriesTheNotice:
    """The lift under an override tells the model the ceiling is still suppressed."""

    def test_the_lift_carries_the_suppression_notice(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=90.0))
        result = _run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT))
        text = "\n".join(result.context)
        assert "PAUSE" in text
        assert "USAGE CEILING SUPPRESSED" in text
        assert "usage is back under" not in text

    def test_a_lift_without_an_override_carries_no_notice(self, tmp_path: Path) -> None:
        _record_due(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=10.0))
        text = "\n".join(_run(handler, tmp_path, _input(gate.USAGE_RESUME_PROMPT)).context)
        assert "SUPPRESSED" not in text


class TestCompactionPassesTheHold:
    """A held session can still compact: the pre-limit compaction and a supervisor compact."""

    @pytest.mark.parametrize(
        "prompt",
        ["/compact", "/compact do nothing until the resume cron fires", "/compact\nkeep the plan"],
    )
    def test_a_compact_prompt_passes_a_held_session(self, tmp_path: Path, prompt: str) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input(prompt))
        assert result.decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    @pytest.mark.parametrize(
        "prompt",
        ["/compactor", "please /compact now", "/compaction x", "  /compact\n", "\n/compact"],
    )
    def test_a_prompt_that_only_mentions_compact_is_still_held(
        self, tmp_path: Path, prompt: str
    ) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        assert _run(handler, tmp_path, _input(prompt)).decision == Decision.DENY

    def test_a_compact_passes_a_backstop_pause_under_an_override(self, tmp_path: Path) -> None:
        _override(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=97.0))
        _run(handler, tmp_path, _input("starts the pause"))
        assert _run(handler, tmp_path, _input("/compact")).decision == Decision.ALLOW
        assert read_usage_pause(tmp_path, _SESSION, now=_NOW) is not None

    def test_a_compact_is_not_the_prompt_that_starts_a_pause(self, tmp_path: Path) -> None:
        """The pre-limit compaction arrives before any pause: it must run, not be refused."""
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input("/compact"))
        assert result.decision == Decision.ALLOW
        assert "USAGE CEILING REACHED" not in "\n".join(result.context)

    def test_no_precompact_handler_consults_the_usage_pause(self) -> None:
        """PreCompact is gated by nothing in the usage pause: no handler there reads it."""
        import claude_code_hooks_daemon.handlers.pre_compact as pre_compact

        for path in Path(pre_compact.__file__).parent.glob("*.py"):
            assert "usage_pause" not in path.read_text(encoding="utf-8"), path.name


class TestOwnerEscapeIsDocumented:
    """Plan 00479 C2(c) and round 2 N4: the rule says exactly what the escape does."""

    def test_the_rule_names_the_cli_and_not_a_config_edit(self) -> None:
        rule = UsagePauseGateHandler().get_rules()[0]
        assert "usage-pause clear" in rule.verbose
        assert "restart the daemon" not in rule.verbose

    def test_the_rule_describes_the_override_exactly(self) -> None:
        verbose = " ".join(UsagePauseGateHandler().get_rules()[0].verbose.split())
        assert "latest reset" in verbose
        assert "no pause is started" in verbose
        assert "at once" not in verbose  # clear is not instant relief while usage is over

    def test_the_rule_gives_the_paste_ready_bang_form(self) -> None:
        """The owner typed ``! <command>`` in a paused session and the pause lifted."""
        verbose = " ".join(UsagePauseGateHandler().get_rules()[0].verbose.split())
        assert "! " + daemon_cli_command_for_docs("usage-pause", "clear") in verbose
        assert "may or may not" not in verbose

    def test_the_hold_reason_gives_the_paste_ready_bang_form(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input("an owner prompt"))
        assert result.reason is not None
        assert "! " + daemon_cli_command_for_docs("usage-pause", "clear") in result.reason

    def test_the_hold_reason_names_the_cli(self, tmp_path: Path) -> None:
        _record(tmp_path)
        handler = _handler(tmp_path, snapshot=_snapshot(five=91.0))
        result = _run(handler, tmp_path, _input("an owner prompt"))
        assert result.reason is not None
        assert "usage-pause clear" in result.reason


class TestRules:
    def test_the_block_has_a_rule_for_explain_rule(self) -> None:
        rules = UsagePauseGateHandler().get_rules()
        assert [rule.rule_id for rule in rules] == ["R-USAGE-PAUSE-PROMPT"]

    def test_acceptance_tests_are_declared(self) -> None:
        assert UsagePauseGateHandler().get_acceptance_tests()

    def test_guidance_is_resident(self) -> None:
        text = UsagePauseGateHandler().get_claude_md()
        assert text is not None
        assert "usage_pause_gate" in text
