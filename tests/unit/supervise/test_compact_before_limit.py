"""Plan 00479 Task 9.3 -- the supervisor's pre-limit `/compact`.

The daemon records `compact_before_limit` in the context sidecar when a usage
window is near its limit and the context is large. The supervisor injects ONE
continuing `/compact` per (session, window, reset) at a safe point: never while
work is in progress, never while a usage pause holds, never stacked on another
compaction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.utils import usage_pause
from claude_code_hooks_daemon.utils.usage_pause import UsagePause
from tests.unit.supervise._load import load_supervisor_module

_mod = load_supervisor_module()

_SESSION = "limit-sess"
_NOW = 1_800_000_000.0
_RESETS_AT = _NOW + 2 * 3600.0
_LIMIT: dict[str, Any] = {"window": "five_hour", "used_percent": 83.5, "resets_at": _RESETS_AT}


@pytest.fixture(autouse=True)
def _internal_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Claude Code's own records say idle unless a test says otherwise."""
    monkeypatch.setattr(_mod, "session_internal_idle", lambda _sid: (True, ""))


@pytest.fixture
def sidecar_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "context-sidecar"
    directory.mkdir()
    return directory


@pytest.fixture
def machine() -> Any:
    return _mod.CompactStateMachine(_mod.CompactPolicy())


def _write_sidecar(
    sidecar_dir: Path,
    *,
    limit: object = _LIMIT,
    omit_limit: bool = False,
    ts: float = _NOW - 1.0,
    **overrides: Any,
) -> None:
    data: dict[str, Any] = {
        "red": False,
        "critical": False,
        "compact_urgent": False,
        "tier": "orange",
        "pct": 12.0,
        "window_size": 1_000_000,
        "session_id": _SESSION,
        "ts": ts,
        "seq": 1,
        "writer_pid": 42,
        "compacting": False,
    }
    if not omit_limit:
        data["compact_before_limit"] = limit
    data.update(overrides)
    (sidecar_dir / f"{_SESSION}.json").write_text(json.dumps(data), encoding="utf-8")


def _facts(
    now: float = _NOW, *, work_idle: bool = True, true_idle: bool = True, empty: bool = True
) -> Any:
    return _mod.TickFacts(
        now_wall=now,
        idle=True,
        input_line_empty=empty,
        human_compact_submitted=False,
        work_idle=work_idle,
        true_idle=true_idle,
    )


def _decide(
    sidecar_dir: Path, machine: Any, *, now: float = _NOW, dry_run: bool = False, **facts: Any
) -> Any:
    return _mod.decide_once(
        machine,
        sidecar_dir=sidecar_dir,
        facts=_facts(now, **facts),
        dry_run=dry_run,
        freshness_seconds=_mod.CompactPolicy().freshness_seconds,
    )


def _compacts(outcome: Any) -> bool:
    """True when the tick injects a `/compact` (other families may still type)."""
    return outcome.payload is not None and outcome.payload.startswith("/compact")


class TestParsing:
    def _reading(self, limit: object, *, omit: bool = False) -> Any:
        data: dict[str, object] = {"session_id": "s"}
        if not omit:
            data["compact_before_limit"] = limit
        return _mod._build_sidecar_reading(data, _NOW, now=_NOW, freshness_seconds=60.0)

    def test_parses_the_record(self) -> None:
        parsed = self._reading(_LIMIT).compact_before_limit
        assert parsed == _mod.CompactBeforeLimit("five_hour", 83.5, _RESETS_AT)

    def test_absent_is_none(self) -> None:
        assert self._reading(None, omit=True).compact_before_limit is None

    @pytest.mark.parametrize(
        "bad",
        [
            None,
            "x",
            [],
            {},
            {"window": "hourly", "used_percent": 90.0, "resets_at": 1.0},
            {"window": "five_hour", "used_percent": "90", "resets_at": 1.0},
            {"window": "five_hour", "used_percent": 90.0, "resets_at": None},
            {"window": "five_hour", "used_percent": True, "resets_at": 1.0},
            {"window": "five_hour", "used_percent": 90.0, "resets_at": float("nan")},
            {"window": "seven_day", "used_percent": 90.0, "resets_at": -5.0},
        ],
    )
    def test_malformed_is_none(self, bad: object) -> None:
        assert self._reading(bad).compact_before_limit is None

    @pytest.mark.parametrize("resets_at", [_NOW - 1.0, _NOW])
    def test_a_reset_in_the_past_is_stale(self, resets_at: float) -> None:
        stale = {**_LIMIT, "resets_at": resets_at}
        assert self._reading(stale).compact_before_limit is None


class TestFires:
    def test_injects_a_continuing_compact(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert outcome.decision_value == _mod.Decision.WOULD_COMPACT.value
        assert outcome.payload is not None
        assert outcome.payload.startswith("/compact")
        assert "five_hour" in outcome.reason
        assert "84%" in outcome.reason
        assert "wait" not in outcome.payload.lower()
        assert machine.state is _mod.SupervisorState.AWAIT_COMPACTING

    def test_absent_field_never_fires(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, omit_limit=True)
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_malformed_field_never_fires(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, limit="garbage")
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_stale_sidecar_never_fires(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, ts=_NOW - 3600.0)
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_dry_run_types_nothing_and_does_not_repeat(
        self, sidecar_dir: Path, machine: Any
    ) -> None:
        _write_sidecar(sidecar_dir)
        first = _decide(sidecar_dir, machine, dry_run=True)
        assert first.noop_reason_log is not None
        assert "five_hour" in first.noop_reason_log
        assert first.payload is None
        assert machine.state is _mod.SupervisorState.MONITOR

    def test_dry_run_does_not_spend_the_window(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir)
        assert not _compacts(_decide(sidecar_dir, machine, dry_run=True))
        assert _decide(sidecar_dir, machine, now=_NOW + 1.0).payload is not None


def _confirm(sidecar_dir: Path, machine: Any, *, now: float) -> None:
    """The daemon's `.compacting` signal arrives and the session settles."""
    _write_sidecar(sidecar_dir, compacting=True, ts=now - 1.0)
    (sidecar_dir / f"{_SESSION}.compacting").write_text(
        json.dumps({"ts": now, "session_id": _SESSION}), "utf-8"
    )
    _decide(sidecar_dir, machine, now=now)
    (sidecar_dir / f"{_SESSION}.compacting").unlink(missing_ok=True)
    machine.state = _mod.SupervisorState.MONITOR


class TestOncePerWindow:
    def _fire(self, sidecar_dir: Path, machine: Any) -> Any:
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert outcome.payload is not None
        _confirm(sidecar_dir, machine, now=_NOW + 30.0)
        return outcome

    def test_not_repeated_for_the_same_window_and_reset(self, sidecar_dir: Path) -> None:
        machine = _mod.CompactStateMachine(_mod.CompactPolicy(cooldown_seconds=0.0))
        self._fire(sidecar_dir, machine)
        machine.state = _mod.SupervisorState.MONITOR
        _write_sidecar(sidecar_dir, ts=_NOW + 999.0)
        assert not _compacts(_decide(sidecar_dir, machine, now=_NOW + 1000.0))

    def test_a_new_reset_fires_again(self, sidecar_dir: Path) -> None:
        machine = _mod.CompactStateMachine(_mod.CompactPolicy(cooldown_seconds=0.0))
        self._fire(sidecar_dir, machine)
        machine.state = _mod.SupervisorState.MONITOR
        later = {**_LIMIT, "resets_at": _RESETS_AT + 5 * 3600.0}
        _write_sidecar(sidecar_dir, limit=later, ts=_NOW + 999.0)
        assert _decide(sidecar_dir, machine, now=_NOW + 1000.0).payload is not None

    def test_the_other_window_fires_separately(self, sidecar_dir: Path) -> None:
        machine = _mod.CompactStateMachine(_mod.CompactPolicy(cooldown_seconds=0.0))
        self._fire(sidecar_dir, machine)
        machine.state = _mod.SupervisorState.MONITOR
        other = {**_LIMIT, "window": "seven_day"}
        _write_sidecar(sidecar_dir, limit=other, ts=_NOW + 999.0)
        assert _decide(sidecar_dir, machine, now=_NOW + 1000.0).payload is not None

    def test_survives_a_worker_reload(self, sidecar_dir: Path) -> None:
        """The host ships `export_state` to a fresh worker machine."""
        policy = _mod.CompactPolicy(cooldown_seconds=0.0)
        first = _mod.CompactStateMachine(policy)
        self._fire(sidecar_dir, first)
        reloaded = _mod.CompactStateMachine(policy)
        reloaded.import_state(first.export_state())
        _write_sidecar(sidecar_dir, ts=_NOW + 999.0)
        assert not _compacts(_decide(sidecar_dir, reloaded, now=_NOW + 1000.0))

    def test_survives_a_supervisor_restart(self, sidecar_dir: Path) -> None:
        """A brand-new machine (new process) reads the persisted done record."""
        policy = _mod.CompactPolicy(cooldown_seconds=0.0)
        self._fire(sidecar_dir, _mod.CompactStateMachine(policy))
        _write_sidecar(sidecar_dir, ts=_NOW + 999.0)
        restarted = _mod.CompactStateMachine(policy)
        assert not _compacts(_decide(sidecar_dir, restarted, now=_NOW + 1000.0))

    def test_a_second_session_after_a_restart_reads_its_own_record(self, sidecar_dir: Path) -> None:
        """The first session seen after a restart must not hide another's record."""
        policy = _mod.CompactPolicy(cooldown_seconds=0.0)
        other = "other-sess"
        key = f"{_SESSION}|five_hour|{_RESETS_AT!r}"
        assert _mod._write_pre_limit_done(sidecar_dir.parent, _SESSION, key, _RESETS_AT) is None
        restarted = _mod.CompactStateMachine(policy)
        restarted.seed_pre_limit_done(other, None)
        _write_sidecar(sidecar_dir, session_id=other)
        assert _decide(sidecar_dir, restarted).payload is not None  # other: no record
        restarted.state = _mod.SupervisorState.MONITOR
        _write_sidecar(sidecar_dir, ts=_NOW + 999.0)
        assert not _compacts(_decide(sidecar_dir, restarted, now=_NOW + 1000.0))

    def test_corrupt_done_record_does_not_block_or_crash(
        self, sidecar_dir: Path, machine: Any
    ) -> None:
        _mod._pre_limit_done_path(sidecar_dir.parent, _SESSION).write_text("{nope", "utf-8")
        _write_sidecar(sidecar_dir)
        assert _decide(sidecar_dir, machine).payload is not None


class TestSafePoint:
    @pytest.mark.parametrize(
        "facts",
        [
            {"work_idle": False},
            {"true_idle": False},
            {"empty": False},
        ],
    )
    def test_defers_and_names_the_window(
        self, sidecar_dir: Path, machine: Any, facts: dict[str, bool]
    ) -> None:
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine, **facts)
        assert outcome.payload is None
        logged = (outcome.noop_reason_log or "") + (outcome.deferred_log or "")
        assert "five_hour" in logged

    def test_defers_while_a_subagent_or_task_runs(
        self, sidecar_dir: Path, machine: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_mod, "session_internal_idle", lambda _sid: (False, "sub-agent"))
        _write_sidecar(sidecar_dir)
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_a_deferral_is_not_spent(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir)
        assert not _compacts(_decide(sidecar_dir, machine, work_idle=False))
        assert _decide(sidecar_dir, machine, now=_NOW + 1.0).payload is not None

    def test_needs_no_ten_minute_settle(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir)
        assert _decide(sidecar_dir, machine).payload is not None


class TestPrecedence:
    def test_a_due_urgent_compaction_wins(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, red=True, compact_urgent=True, tier="urgent", pct=85.0)
        outcome = _decide(sidecar_dir, machine)
        assert outcome.payload is not None
        assert "five_hour" not in outcome.reason
        machine.state = _mod.SupervisorState.MONITOR
        later = _decide(sidecar_dir, machine, now=_NOW + 1.0)
        assert not _compacts(later)  # cooldown: no second compaction back to back

    def test_in_flight_compaction_blocks(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, compacting=True)
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_cooldown_after_any_compaction_blocks(self, sidecar_dir: Path, machine: Any) -> None:
        _write_sidecar(sidecar_dir, omit_limit=True, red=True, compact_urgent=True)
        assert _decide(sidecar_dir, machine).payload is not None
        machine.state = _mod.SupervisorState.MONITOR
        _write_sidecar(sidecar_dir, ts=_NOW + 4.0)
        assert not _compacts(_decide(sidecar_dir, machine, now=_NOW + 5.0))


class TestUsagePause:
    def test_a_pause_in_force_owns_the_compaction(self, sidecar_dir: Path, machine: Any) -> None:
        usage_pause.write_usage_pause(
            sidecar_dir.parent,
            UsagePause(
                session_id=_SESSION,
                paused_at=_NOW - 60.0,
                resume_at=_NOW + 3 * 3600.0,
                window=usage_pause.WINDOW_FIVE_HOUR,
                used_percentage=93.0,
                ceiling=90.0,
                reason="five_hour window at 93% (ceiling 90%)",
            ),
        )
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert outcome.payload is not None
        assert "PAUSED until" in outcome.payload
        assert "continue the work" not in outcome.payload
        assert machine.export_state()["pre_limit_compacted_for"] == {}


def _lose_and_give_up(sidecar_dir: Path, machine: Any, *, now: float) -> float:
    """The injection never compacts: AWAIT times out and the machine returns to MONITOR."""
    later = now + float(machine._policy.await_timeout_seconds) + 1.0
    _write_sidecar(sidecar_dir, ts=later - 1.0)
    _decide(sidecar_dir, machine, now=later)
    assert machine.state is _mod.SupervisorState.MONITOR
    return later


def _zero_cooldown() -> Any:
    return _mod.CompactStateMachine(_mod.CompactPolicy(cooldown_seconds=0.0))


class TestLostInjectionRetries:
    """A decision is only an attempt: the window is spent when a compaction is confirmed."""

    def test_decision_alone_writes_no_done_record(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        _write_sidecar(sidecar_dir)
        assert _decide(sidecar_dir, machine).payload is not None
        assert _mod._read_pre_limit_done(sidecar_dir.parent, _SESSION) is None
        assert machine.export_state()["pre_limit_compacted_for"] == {}

    def test_an_await_give_up_retries_the_compaction(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        _write_sidecar(sidecar_dir)
        assert _decide(sidecar_dir, machine).payload is not None
        later = _lose_and_give_up(sidecar_dir, machine, now=_NOW)
        assert _decide(sidecar_dir, machine, now=later + 1.0).payload is not None

    def test_a_dropped_payload_retries_via_the_await_timeout(self, sidecar_dir: Path) -> None:
        """A focus-hold or host-suppression drop leaves AWAIT to time out, as above."""
        machine = _zero_cooldown()
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert outcome.payload is not None
        written: list[bytes] = []
        applied = _mod._apply_decision(
            outcome, master_writer=written.append, log=None, main_focus_confirmed=False
        )
        assert applied is False
        assert written == []
        later = _lose_and_give_up(sidecar_dir, machine, now=_NOW)
        assert _decide(sidecar_dir, machine, now=later + 1.0).payload is not None

    def test_latches_after_the_attempt_budget_and_says_so(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        now = _NOW
        _write_sidecar(sidecar_dir)
        for _ in range(_mod._PRE_LIMIT_MAX_ATTEMPTS):
            assert _decide(sidecar_dir, machine, now=now).payload is not None
            now = _lose_and_give_up(sidecar_dir, machine, now=now) + 1.0
        outcome = _decide(sidecar_dir, machine, now=now)
        assert not _compacts(outcome)
        assert "given up" in (outcome.noop_reason_log or "")

    def test_a_new_reset_gets_a_fresh_budget(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        now = _NOW
        _write_sidecar(sidecar_dir)
        for _ in range(_mod._PRE_LIMIT_MAX_ATTEMPTS):
            assert _decide(sidecar_dir, machine, now=now).payload is not None
            now = _lose_and_give_up(sidecar_dir, machine, now=now) + 1.0
        later = {**_LIMIT, "resets_at": now + 5 * 3600.0}
        _write_sidecar(sidecar_dir, limit=later, ts=now - 1.0)
        assert _decide(sidecar_dir, machine, now=now).payload is not None

    def test_a_confirmed_compaction_spends_the_window_and_persists(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        _write_sidecar(sidecar_dir)
        assert _decide(sidecar_dir, machine).payload is not None
        _confirm(sidecar_dir, machine, now=_NOW + 30.0)
        assert _mod._read_pre_limit_done(sidecar_dir.parent, _SESSION) is not None
        _write_sidecar(sidecar_dir, ts=_NOW + 99.0)
        assert not _compacts(_decide(sidecar_dir, machine, now=_NOW + 100.0))

    def test_a_band_compaction_confirmation_spends_nothing(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        _write_sidecar(sidecar_dir, omit_limit=True, red=True, compact_urgent=True)
        assert _decide(sidecar_dir, machine).payload is not None
        _confirm(sidecar_dir, machine, now=_NOW + 30.0)
        assert _mod._read_pre_limit_done(sidecar_dir.parent, _SESSION) is None


class TestDeferLogs:
    def test_the_cooldown_is_logged(self, sidecar_dir: Path, machine: Any) -> None:
        machine._last_action_ts = _NOW - 1.0
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert not _compacts(outcome)
        assert "cooldown" in (outcome.noop_reason_log or "")

    def test_the_injection_cap_is_logged(self, sidecar_dir: Path) -> None:
        machine = _zero_cooldown()
        machine._injections = machine._policy.max_injections
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert not _compacts(outcome)
        assert "injection cap" in (outcome.noop_reason_log or "")


class TestGates:
    def test_rate_limit_prefill_defers(
        self, sidecar_dir: Path, machine: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_mod, "_rate_limit_prefill_blocks", lambda _f, _d: True)
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert not _compacts(outcome)
        assert "not ready" in (outcome.noop_reason_log or "")

    def test_an_ambiguous_foreground_never_fires(
        self, sidecar_dir: Path, machine: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_sidecar(sidecar_dir)
        real = _mod.load_foreground_sidecar

        def _ambiguous(*args: Any, **kwargs: Any) -> Any:
            reading, _ = real(*args, **kwargs)
            return reading, True

        monkeypatch.setattr(_mod, "load_foreground_sidecar", _ambiguous)
        assert not _compacts(_decide(sidecar_dir, machine))

    def test_a_blocked_session_never_fires(self, sidecar_dir: Path, machine: Any) -> None:
        from claude_code_hooks_daemon.core.session_mode_registry import SessionModeRegistry
        from claude_code_hooks_daemon.utils.session_modes import declared_blocked_entry

        entry = declared_blocked_entry(_SESSION, entered_at=_NOW - 60.0)
        SessionModeRegistry(sidecar_dir, clock=lambda: _NOW).enter(entry)
        _write_sidecar(sidecar_dir)
        assert not _compacts(_decide(sidecar_dir, machine))


class TestYieldsToReminders:
    def test_a_queued_reminder_goes_first(
        self, sidecar_dir: Path, machine: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_mod, "_idle_compact_yields_to", lambda *_a, **_k: True)
        _write_sidecar(sidecar_dir)
        outcome = _decide(sidecar_dir, machine)
        assert not _compacts(outcome)
        assert "reminder" in (outcome.noop_reason_log or "")

    def test_yielding_is_bounded(
        self, sidecar_dir: Path, machine: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_mod, "_idle_compact_yields_to", lambda *_a, **_k: True)
        _write_sidecar(sidecar_dir)
        assert not _compacts(_decide(sidecar_dir, machine))
        later = _NOW + _mod._PRE_LIMIT_MAX_YIELD_SECONDS + 1.0
        _write_sidecar(sidecar_dir, ts=later - 1.0)
        assert _decide(sidecar_dir, machine, now=later).payload is not None


class TestReaping:
    def test_done_records_of_past_resets_are_reaped(self, sidecar_dir: Path) -> None:
        status_dir = sidecar_dir.parent
        _mod._write_pre_limit_done(status_dir, "old", "old|five_hour|1.0", _NOW - 10.0)
        _mod._write_pre_limit_done(status_dir, "live", "live|five_hour|2.0", _NOW + 3600.0)
        _mod.reap_pre_limit_done(status_dir, now=_NOW)
        assert _mod._read_pre_limit_done(status_dir, "old") is None
        assert _mod._read_pre_limit_done(status_dir, "live") is not None

    def test_a_malformed_record_is_reaped_by_age(self, sidecar_dir: Path) -> None:
        path = _mod._pre_limit_done_path(sidecar_dir.parent, "junk")
        path.write_text("{nope", "utf-8")
        far_future = path.stat().st_mtime + _mod._DEFAULT_REAP_TTL_SECONDS + 1.0
        _mod.reap_pre_limit_done(sidecar_dir.parent, now=far_future)
        assert not path.exists()
