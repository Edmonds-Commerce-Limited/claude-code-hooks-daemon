"""Unit tests for the observe-only context sidecar handler (Plan 00135 Slice 1)."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import HookResult
from claude_code_hooks_daemon.handlers.status_line.context_sidecar import (
    _SESSION_ID_FALLBACK,
    _SIDECAR_SUBDIR,
    ContextSidecarHandler,
)


def _hook_input(
    *,
    tokens: float | None = 20_000,
    used_pct: float | None = None,
    window_size: int | None = 200_000,
    session_id: str | None = "sess-abc",
    model_id: str = "claude-opus-4-8",
    cost_usd: float | None = None,
    effort: Any = None,
    version: str | None = None,
) -> dict[str, Any]:
    """Build a minimal Status-event payload for the sidecar handler."""
    payload: dict[str, Any] = {"model": {"id": model_id}}
    if effort is not None:
        payload["effort"] = effort
    if version is not None:
        payload["version"] = version
    ctx: dict[str, Any] = {}
    if tokens is not None:
        ctx["total_input_tokens"] = tokens
    if used_pct is not None:
        ctx["used_percentage"] = used_pct
    if window_size is not None:
        ctx["context_window_size"] = window_size
    payload["context_window"] = ctx
    if session_id is not None:
        payload["session_id"] = session_id
    if cost_usd is not None:
        payload["cost"] = {"total_cost_usd": cost_usd}
    return payload


class TestContextSidecarHandler:
    @pytest.fixture(autouse=True)
    def mock_project_context(self, tmp_path: Path):
        """Point daemon_untracked_dir at a tmp dir so the handler can write."""
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "claude_code_hooks_daemon.handlers.status_line.context_sidecar."
                "ProjectContext.daemon_untracked_dir",
                classmethod(lambda cls: tmp_path),
            )
            self._untracked = tmp_path
            yield

    @pytest.fixture
    def handler(self) -> ContextSidecarHandler:
        return ContextSidecarHandler()

    def _sidecar_dir(self) -> Path:
        return self._untracked / _SIDECAR_SUBDIR

    def _read_sidecar(self, session_id: str) -> dict[str, Any]:
        path = self._sidecar_dir() / f"{session_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    # ---- init / metadata ------------------------------------------------

    def test_init_name(self, handler: ContextSidecarHandler) -> None:
        assert handler.name == HandlerID.CONTEXT_SIDECAR.display_name

    def test_init_priority(self, handler: ContextSidecarHandler) -> None:
        assert handler.priority == Priority.CONTEXT_SIDECAR

    def test_init_is_non_terminal(self, handler: ContextSidecarHandler) -> None:
        assert handler.terminal is False

    def test_init_tags(self, handler: ContextSidecarHandler) -> None:
        assert HandlerTag.STATUS in handler.tags
        assert HandlerTag.NON_TERMINAL in handler.tags

    def test_opt_in_by_default(self, handler: ContextSidecarHandler) -> None:
        assert handler.get_default_enabled() is False

    def test_shares_options_with_model_context(self, handler: ContextSidecarHandler) -> None:
        assert handler.shares_options_with == HandlerID.MODEL_CONTEXT.config_key

    # ---- matches --------------------------------------------------------

    def test_matches_always_true(self, handler: ContextSidecarHandler) -> None:
        assert handler.matches(_hook_input()) is True

    def test_matches_empty_input_true(self, handler: ContextSidecarHandler) -> None:
        assert handler.matches({}) is True

    # ---- handle: return value + display silence -------------------------

    def test_handle_returns_hook_result(self, handler: ContextSidecarHandler) -> None:
        assert isinstance(handler.handle(_hook_input()), HookResult)

    def test_handle_renders_nothing(self, handler: ContextSidecarHandler) -> None:
        result = handler.handle(_hook_input())
        assert result.context == []

    # ---- handle: file writing + schema ----------------------------------

    def test_handle_writes_sidecar_file(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="sess-abc"))
        assert (self._sidecar_dir() / "sess-abc.json").exists()

    def test_sidecar_has_schema_version(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["schema_version"] == 1

    def test_sidecar_records_tokens_window_and_the_share_of_it(
        self, handler: ContextSidecarHandler
    ) -> None:
        """``pct`` is the tokens' share of the full window, whatever the auto-compact setting."""
        handler.handle(
            _hook_input(tokens=85_000, used_pct=100.0, window_size=200_000, session_id="s")
        )
        data = self._read_sidecar("s")
        assert data["total_input_tokens"] == 85_000
        assert data["pct"] == 42.5
        assert data["window_size"] == 200_000

    def test_older_payload_records_tokens_derived_from_the_percentage(
        self, handler: ContextSidecarHandler
    ) -> None:
        handler.handle(
            _hook_input(
                tokens=None, used_pct=40.0, window_size=1_000_000, version="2.1.90", session_id="s"
            )
        )
        data = self._read_sidecar("s")
        assert data["total_input_tokens"] == 400_000
        assert data["red"] is True

    def test_unknown_tokens_fail_closed(self, handler: ContextSidecarHandler) -> None:
        """A current payload with no token count: no figure, no trigger flag."""
        handler.handle(
            _hook_input(
                tokens=None, used_pct=99.0, window_size=1_000_000, version="2.1.400", session_id="s"
            )
        )
        data = self._read_sidecar("s")
        assert data["total_input_tokens"] is None
        assert data["pct"] == 0.0
        assert (data["red"], data["critical"], data["compact_urgent"]) == (False, False, False)
        assert data["tier"] == "green"

    def test_sidecar_records_model_and_session(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(model_id="claude-opus-4-8", session_id="s"))
        data = self._read_sidecar("s")
        assert data["model_id"] == "claude-opus-4-8"
        assert data["session_id"] == "s"

    # ---- handle: the `red` trigger signal (Decision J) ------------------

    def test_low_tokens_are_not_red(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=20_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["red"] is False
        assert data["tier"] == "green"

    def test_high_tokens_are_red_at_200k(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=160_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["red"] is True
        assert data["tier"] == "red"

    # ---- handle: flags are absolute token thresholds -----------------------

    def test_one_million_window_flags_at_absolute_tokens(
        self, handler: ContextSidecarHandler
    ) -> None:
        """1M tier: red from 400k, compact-urgent from 500k, critical from 600k."""
        flags: dict[int, tuple[bool, bool, bool]] = {}
        for tokens in (399_999, 400_000, 499_999, 500_000, 599_999, 600_000):
            handler.handle(_hook_input(tokens=tokens, window_size=1_000_000, session_id="s"))
            data = self._read_sidecar("s")
            flags[tokens] = (data["red"], data["compact_urgent"], data["critical"])
        assert flags == {
            399_999: (False, False, False),
            400_000: (True, False, False),
            499_999: (True, False, False),
            500_000: (True, True, False),
            599_999: (True, True, False),
            600_000: (True, True, True),
        }

    def test_auto_compact_setting_makes_no_difference(self, handler: ContextSidecarHandler) -> None:
        """Compact window 400K (pct 100) or auto-compact off (pct 40): identical flags."""
        handler.handle(
            _hook_input(
                tokens=400_000,
                used_pct=100.0,
                window_size=1_000_000,
                version="2.1.400",
                session_id="on",
            )
        )
        handler.handle(
            _hook_input(
                tokens=400_000,
                used_pct=40.0,
                window_size=1_000_000,
                version="2.1.400",
                session_id="off",
            )
        )
        on, off = self._read_sidecar("on"), self._read_sidecar("off")
        for key in ("red", "critical", "compact_urgent", "tier", "pct", "total_input_tokens"):
            assert on[key] == off[key]

    # ---- handle: the `critical` escalation signal (Plan 00151) ----------

    def test_critical_tokens_are_critical_at_200k(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=190_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["critical"] is True
        # Still red: critical is the band ABOVE red, so the compact trigger holds.
        assert data["red"] is True
        assert data["tier"] == "critical"

    def test_red_but_not_critical_at_200k(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=160_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["critical"] is False
        assert data["red"] is True

    def test_critical_defaults_false_when_low(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=20_000, window_size=200_000, session_id="s"))
        assert self._read_sidecar("s")["critical"] is False

    def test_critical_respects_config_override(self, handler: ContextSidecarHandler) -> None:
        # 85% of 200k = 170k; the default critical is 180k.
        handler._200k_critical_pct = 85
        handler.handle(_hook_input(tokens=176_000, window_size=200_000, session_id="s"))
        assert self._read_sidecar("s")["critical"] is True

    # ---- handle: the `compact_urgent` midpoint signal (Plan 00152) ------

    def test_compact_urgent_true_in_upper_red_band(self, handler: ContextSidecarHandler) -> None:
        # 170k at 200k is red AND at/above the 83% (166k) midpoint -> compact-urgent.
        handler.handle(_hook_input(tokens=170_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["compact_urgent"] is True
        assert data["red"] is True
        assert data["critical"] is False

    def test_compact_urgent_false_in_lower_red_band(self, handler: ContextSidecarHandler) -> None:
        # 156k at 200k is red but below the 166k midpoint -> patient band.
        handler.handle(_hook_input(tokens=156_000, window_size=200_000, session_id="s"))
        data = self._read_sidecar("s")
        assert data["compact_urgent"] is False
        assert data["red"] is True

    def test_compact_urgent_true_when_critical(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=190_000, window_size=200_000, session_id="s"))
        assert self._read_sidecar("s")["compact_urgent"] is True

    def test_compact_urgent_defaults_false_when_low(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=20_000, window_size=200_000, session_id="s"))
        assert self._read_sidecar("s")["compact_urgent"] is False

    def test_red_respects_window_tier(self, handler: ContextSidecarHandler) -> None:
        # 400k tokens is RED for a 1M window but CRITICAL-band for a 200k one.
        handler.handle(_hook_input(tokens=160_000, window_size=1_000_000, session_id="big"))
        handler.handle(_hook_input(tokens=160_000, window_size=200_000, session_id="std"))
        assert self._read_sidecar("big")["red"] is False
        assert self._read_sidecar("std")["red"] is True

    def test_red_respects_config_override(self, handler: ContextSidecarHandler) -> None:
        # 50% of 200k = 100k (as shares_options_with would carry from config).
        handler._200k_red_pct = 50
        handler.handle(_hook_input(tokens=110_000, window_size=200_000, session_id="s"))
        assert self._read_sidecar("s")["red"] is True

    # ---- handle: missing / nullable fields ------------------------------

    def test_missing_context_window_defaults(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(tokens=None, window_size=None, session_id="s"))
        data = self._read_sidecar("s")
        assert data["pct"] == 0.0
        assert data["window_size"] == 0
        assert data["total_input_tokens"] is None
        assert data["red"] is False

    def test_cost_usd_null_when_absent(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(cost_usd=None, session_id="s"))
        assert self._read_sidecar("s")["cost_usd"] is None

    def test_cost_usd_populated_when_present(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(cost_usd=1.25, session_id="s"))
        assert self._read_sidecar("s")["cost_usd"] == 1.25

    # ---- handle: effort level (Plan 00278) ------------------------------

    def test_effort_null_when_absent(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["effort"] is None

    def test_effort_populated_from_live_field(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s", effort={"level": "xhigh"}))
        assert self._read_sidecar("s")["effort"] == "xhigh"

    def test_effort_null_when_malformed(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s", effort="xhigh"))
        assert self._read_sidecar("s")["effort"] is None

    def test_effort_null_when_level_not_string(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s", effort={"level": 3}))
        assert self._read_sidecar("s")["effort"] is None

    # ---- handle: session id -> filename ---------------------------------

    def test_missing_session_id_uses_fallback_name(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id=None))
        assert (self._sidecar_dir() / f"{_SESSION_ID_FALLBACK}.json").exists()

    def test_unsafe_session_id_is_sanitised(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="a/b/../c"))
        # No path traversal: everything unsafe collapses to underscores.
        assert (self._sidecar_dir() / "a_b_.._c.json").exists()

    # ---- handle: writer metadata ----------------------------------------

    def test_seq_increments_across_calls(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["seq"] == 1
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["seq"] == 2

    def test_writer_pid_is_current_process(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["writer_pid"] == os.getpid()

    def test_ts_uses_now_seam(
        self, handler: ContextSidecarHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(handler, "_now", lambda: 1234.5)
        handler.handle(_hook_input(session_id="s"))
        assert self._read_sidecar("s")["ts"] == 1234.5

    # ---- handle: atomicity ----------------------------------------------

    def test_no_tmp_file_left_behind(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_hook_input(session_id="s"))
        leftovers = [p.name for p in self._sidecar_dir().iterdir() if p.suffix == ".tmp"]
        assert leftovers == []

    # ---- handle: resilience (explicit, logged, never silent) ------------

    def test_uninitialised_project_context_is_survived(
        self, handler: ContextSidecarHandler
    ) -> None:
        def _raise(cls: Any) -> Path:
            raise RuntimeError("ProjectContext not initialised")

        # A local context, not the `monkeypatch` fixture: this class's autouse
        # fixture has already patched this same attribute, and two patches on
        # one attribute unwind in fixture-teardown order rather than nesting
        # order — leaving the FIXTURE's value installed process-wide (Plan
        # 00348).
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "claude_code_hooks_daemon.handlers.status_line.context_sidecar."
                "ProjectContext.daemon_untracked_dir",
                classmethod(_raise),
            )
            # Must not raise; still returns a display-silent result.
            result = handler.handle(_hook_input(session_id="s"))

        assert result.context == []

    def test_os_error_is_survived(
        self, handler: ContextSidecarHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(*args: Any, **kwargs: Any) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.status_line.context_sidecar.os.replace",
            _raise,
        )
        result = handler.handle(_hook_input(session_id="s"))
        assert result.context == []

    # ---- guidance / acceptance ------------------------------------------

    def test_get_claude_md_is_none(self, handler: ContextSidecarHandler) -> None:
        assert handler.get_claude_md() is None

    def test_get_acceptance_tests_present(self, handler: ContextSidecarHandler) -> None:
        tests = handler.get_acceptance_tests()
        assert len(tests) == 1
