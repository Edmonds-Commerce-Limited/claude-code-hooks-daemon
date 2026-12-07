"""Tests for ModelContextHandler."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.handlers.status_line import ModelContextHandler

_SIZE_200K = 200_000
_SIZE_1M = 1_000_000


class TestModelContextHandler:
    """Tests for ModelContextHandler."""

    @pytest.fixture
    def handler(self) -> ModelContextHandler:
        """Create handler instance."""
        return ModelContextHandler()

    def test_handler_properties(self, handler: ModelContextHandler) -> None:
        """Test handler has correct properties."""
        assert handler.name == "status-model-context"
        assert handler.priority == 10
        assert handler.terminal is False
        assert "status" in handler.tags
        assert "display" in handler.tags

    def test_matches_always_returns_true(self, handler: ModelContextHandler) -> None:
        """Handler should always match for status events."""
        assert handler.matches({}) is True
        assert handler.matches({"model": {"display_name": "Claude"}}) is True

    @staticmethod
    def _payload(
        total: int | None,
        size: int | None = _SIZE_1M,
        *,
        pct: float | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        ctx: dict[str, Any] = {}
        if total is not None:
            ctx["total_input_tokens"] = total
        if size is not None:
            ctx["context_window_size"] = size
        if pct is not None:
            ctx["used_percentage"] = pct
        payload: dict[str, Any] = {
            "model": {"id": "", "display_name": "Claude"},
            "context_window": ctx,
        }
        if version is not None:
            payload["version"] = version
        return payload

    @staticmethod
    def _render(handler: ModelContextHandler, payload: dict[str, Any]) -> str:
        with patch.object(handler, "_get_settings_path", return_value=Path("/nonexistent")):
            return handler.handle(payload).context[0]

    def test_handle_with_full_data(self, handler: ModelContextHandler) -> None:
        """The segment is the model and the token figure, with no percentage."""
        hook_input = self._payload(284_400, pct=71.0)
        hook_input["model"] = {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"}

        with patch.object(handler, "_get_settings_path", return_value=Path("/nonexistent")):
            result = handler.handle(hook_input)

        assert result.decision == "allow"
        assert len(result.context) == 1
        assert "Sonnet 4.6" in result.context[0]
        assert "284K" in result.context[0]
        assert "%" not in result.context[0]
        assert "🤖" in result.context[0]

    def test_renders_the_token_count_in_k(self, handler: ModelContextHandler) -> None:
        text = self._render(handler, self._payload(400_000))
        assert "400K" in text
        assert "/1M" not in text

    def test_no_pie_glyph_in_any_tier(self, handler: ModelContextHandler) -> None:
        for tokens in (0, 200_000, 350_000, 450_000, 700_000):
            text = self._render(handler, self._payload(tokens))
            assert not set("◔◑◕●") & set(text)

    def test_handle_with_defaults(self, handler: ModelContextHandler) -> None:
        """No context figure at all: the context segment is omitted, never a wrong one."""
        text = self._render(handler, {})

        assert "Claude" in text
        assert "%" not in text
        assert " | " not in text

    def test_auto_compact_on_or_off_renders_identically(self, handler: ModelContextHandler) -> None:
        """used_percentage (a share of the compact window or of the full one) is not read."""
        on = self._render(handler, self._payload(400_000, pct=100.0, version="2.1.400"))
        off = self._render(handler, self._payload(400_000, pct=40.0, version="2.1.400"))
        assert on == off

    def test_color_coding_green(self, handler: ModelContextHandler) -> None:
        assert "\033[42m" in self._render(handler, self._payload(49_000, _SIZE_200K))

    def test_color_coding_yellow(self, handler: ModelContextHandler) -> None:
        assert "\033[43m" in self._render(handler, self._payload(100_000, _SIZE_200K))

    def test_color_coding_orange(self, handler: ModelContextHandler) -> None:
        assert "\033[48;5;208m" in self._render(handler, self._payload(140_000, _SIZE_200K))

    def test_color_coding_red(self, handler: ModelContextHandler) -> None:
        assert "\033[41m" in self._render(handler, self._payload(160_000, _SIZE_200K))

    def test_color_coding_critical(self, handler: ModelContextHandler) -> None:
        """CRITICAL renders a distinct loud call to action, not plain red."""
        text = self._render(handler, self._payload(190_000, _SIZE_200K))

        assert "COMPACT NOW" in text
        assert "🛑" in text
        assert "190K" in text
        assert "\033[101m" in text

    def test_compact_now_only_from_600k_on_a_million_window(
        self, handler: ModelContextHandler
    ) -> None:
        assert "COMPACT NOW" not in self._render(handler, self._payload(599_000))
        assert "COMPACT NOW" in self._render(handler, self._payload(600_000))

    def test_older_payload_derives_tokens_from_the_percentage(
        self, handler: ModelContextHandler
    ) -> None:
        text = self._render(handler, self._payload(None, pct=42.5, version="2.1.90"))
        assert "425K" in text
        assert "\033[41m" in text  # 425k of a 1M window is red

    def test_current_payload_without_tokens_shows_no_figure(
        self, handler: ModelContextHandler
    ) -> None:
        """used_percentage is a share of the compact window there: not turned into tokens."""
        text = self._render(handler, self._payload(None, pct=71.0, version="2.1.400"))
        assert "Claude" in text
        assert "K" not in text.replace("\033", "")
        assert " | " not in text
        assert "\033[4" not in text

    def test_payload_without_version_or_tokens_shows_no_figure(
        self, handler: ModelContextHandler
    ) -> None:
        text = self._render(handler, self._payload(None, pct=71.0))
        assert " | " not in text

    def test_boolean_total_input_tokens_is_ignored(self, handler: ModelContextHandler) -> None:
        payload = self._payload(None, pct=60.0, version="2.1.400")
        payload["context_window"]["total_input_tokens"] = True
        assert " | " not in self._render(handler, payload)

    def test_null_used_percentage_with_tokens_still_renders(
        self, handler: ModelContextHandler
    ) -> None:
        payload = self._payload(12_000, _SIZE_200K)
        payload["context_window"]["used_percentage"] = None
        text = self._render(handler, payload)
        assert "12K" in text
        assert "\033[42m" in text

    def test_color_reset_included(self, handler: ModelContextHandler) -> None:
        assert "\033[0m" in self._render(handler, self._payload(50_000))

    # --- Effort bars: explicit settings (5-tier: low/medium/high/xhigh/max) ---

    def test_explicit_low_effort_shows_one_of_five_bars(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Explicitly set low effort shows one orange bar, four dim."""
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "low"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌\033[2;37m▌▌▌▌\033[0m" in result.context[0]

    def test_explicit_medium_effort_shows_two_of_five_bars(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Explicitly set medium effort shows two orange bars, three dim."""
        hook_input = {
            "model": {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "medium"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌\033[2;37m▌▌▌\033[0m" in result.context[0]

    def test_explicit_high_effort_shows_three_of_five_bars(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Explicitly set high effort shows three orange bars, two dim."""
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "high"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌\033[2;37m▌▌\033[0m" in result.context[0]

    def test_explicit_xhigh_effort_shows_four_of_five_bars(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Explicitly set xhigh effort shows four orange bars, one dim."""
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "xhigh"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌▌\033[2;37m▌\033[0m" in result.context[0]

    def test_explicit_max_effort_shows_five_of_five_bars_no_dim(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Explicitly set max effort shows all five bars orange, none dim.

        'max' is settable this-session-only via /effort (not persisted to
        settings.json's effortLevel, whose schema only allows low/medium/
        high/xhigh) but the live hook_input signal (tested separately below)
        is how it actually reaches the handler in practice.
        """
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "max"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌▌▌\033[0m" in result.context[0]
        assert "\033[2;37m" not in result.context[0]

    # --- Effort bars: live hook_input["effort"]["level"] takes priority ---
    # Claude Code sends the authoritative, live effort level directly on every
    # Status event (confirmed via daemon log dogfooding: 'effort': {'level': 'max'}
    # appears in the raw hook_input). This is the ONLY way to see session-only
    # /effort overrides, since those are never written to settings.json.

    def test_live_hook_input_effort_overrides_stale_settings_json(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """A live hook_input effort level wins over a stale settings.json value.

        Regression test: switching effort via `/effort max` (this session only)
        does NOT update ~/.claude/settings.json, so a handler that reads only
        settings.json renders the OLD level forever. The live hook_input field
        must be checked first.
        """
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
            "effort": {"level": "max"},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "low"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        # Live "max" wins: five bars, not the stale settings.json "low" (one bar)
        assert "\033[38;5;208m▌▌▌▌▌\033[0m" in result.context[0]

    def test_live_hook_input_effort_low_overrides_stale_settings_high(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Live hook_input effort wins even when settings.json claims a higher tier."""
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
            "effort": {"level": "low"},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "high"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌\033[2;37m▌▌▌▌\033[0m" in result.context[0]

    def test_live_hook_input_effort_shown_even_for_unrecognized_model_id(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Live effort field is trusted even when model_id fails the version regex.

        Claude Code itself decided to send the field, so it is authoritative --
        the handler should not second-guess it via _model_supports_effort().
        """
        hook_input = {
            "model": {"id": "", "display_name": "Claude"},
            "context_window": {"used_percentage": 30.0},
            "effort": {"level": "high"},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌\033[2;37m▌▌\033[0m" in result.context[0]

    def test_missing_hook_input_effort_falls_back_to_settings_json(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """No 'effort' key in hook_input (older Claude Code) falls back cleanly."""
        hook_input = {
            "model": {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "medium"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌\033[2;37m▌▌▌\033[0m" in result.context[0]

    def test_null_hook_input_effort_level_falls_back_to_settings_json(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """A present-but-null 'level' (defensive) falls back to settings.json."""
        hook_input = {
            "model": {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            "context_window": {"used_percentage": 30.0},
            "effort": {"level": None},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "medium"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌\033[2;37m▌▌▌\033[0m" in result.context[0]

    def test_non_dict_hook_input_effort_falls_back_to_settings_json(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """A malformed non-dict 'effort' value (defensive) doesn't crash the handler."""
        hook_input = {
            "model": {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            "context_window": {"used_percentage": 30.0},
            "effort": "high",
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"effortLevel": "medium"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌\033[2;37m▌▌▌\033[0m" in result.context[0]

    def test_unrecognized_live_effort_level_defaults_to_high_bars(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """An unrecognized future effort string renders as the 'high' default tier.

        Forward-compat: if Claude Code ships a 6th named tier before the daemon
        is updated, degrade to the daemon's existing default rather than crash
        or silently show zero bars.
        """
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
            "effort": {"level": "super-ultra"},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌\033[2;37m▌▌\033[0m" in result.context[0]

    # --- Effort bars: default "high" for Claude 4+ when not in settings ---
    # (daemon default, not Claude Code default — see Bug 00088-4)

    def test_claude4_defaults_to_high_bars_when_effort_absent(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Claude 4+ with no effortLevel in settings shows high bars (daemon default)."""
        hook_input = {
            "model": {"id": "claude-sonnet-4-6", "display_name": "Sonnet 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"alwaysThinkingEnabled": True}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        # High = all three orange bars, no dim
        assert "\033[38;5;208m▌▌▌" in result.context[0]

    def test_claude4_defaults_to_high_bars_when_settings_missing(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Claude 4+ with no settings file at all shows high bars (daemon default)."""
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌" in result.context[0]

    def test_haiku4_defaults_to_high_bars_when_effort_absent(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Haiku 4.x with no effortLevel also defaults to high bars."""
        hook_input = {
            "model": {"id": "claude-haiku-4-5-20251001", "display_name": "Haiku 4.5"},
            "context_window": {"used_percentage": 10.0},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "\033[38;5;208m▌▌▌" in result.context[0]

    # --- No bars for pre-4.x models ---

    def test_claude3_no_bars_when_effort_not_in_settings(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Claude 3.x models don't support effort - no bars shown."""
        hook_input = {
            "model": {"id": "claude-3-5-sonnet-20241022", "display_name": "Claude 3.5 Sonnet"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "▌" not in result.context[0]

    def test_no_model_id_no_bars(self, handler: ModelContextHandler, tmp_path: Path) -> None:
        """Missing model ID shows no effort bars (safe default)."""
        hook_input = {
            "model": {"display_name": "Claude"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "nonexistent.json"

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        assert "▌" not in result.context[0]

    # --- _model_supports_effort unit tests ---

    def test_model_supports_effort_sonnet46(self, handler: ModelContextHandler) -> None:
        """claude-sonnet-4-6 supports effort."""
        assert handler._model_supports_effort("claude-sonnet-4-6") is True

    def test_model_supports_effort_opus46(self, handler: ModelContextHandler) -> None:
        """claude-opus-4-6 supports effort."""
        assert handler._model_supports_effort("claude-opus-4-6") is True

    def test_model_supports_effort_haiku45(self, handler: ModelContextHandler) -> None:
        """claude-haiku-4-5-20251001 supports effort."""
        assert handler._model_supports_effort("claude-haiku-4-5-20251001") is True

    def test_model_supports_effort_claude3_false(self, handler: ModelContextHandler) -> None:
        """claude-3-5-sonnet-20241022 does not support effort."""
        assert handler._model_supports_effort("claude-3-5-sonnet-20241022") is False

    def test_model_supports_effort_empty_false(self, handler: ModelContextHandler) -> None:
        """Empty model ID does not support effort."""
        assert handler._model_supports_effort("") is False

    # --- Bug 00088-4: Default effort should be "high" (daemon optimal) ---

    def test_absent_effort_defaults_to_high_not_medium(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """Bug 00088-4: When effortLevel absent from settings, default to 'high'.

        The daemon's optimal_config_checker enforces high effort. Claude Code
        can overwrite ~/.claude/settings.json and remove effortLevel. When this
        happens, the status line should show 'high' (daemon default), not
        'medium' (Claude Code default), because daemon users expect high effort.

        Note: 'high' is the middle of five tiers (low/medium/high/xhigh/max), so
        it renders as 3 active bars + 2 dim bars, not "zero dim bars" — that
        assumption held back when high was the top tier, before xhigh/max existed.
        """
        hook_input = {
            "model": {"id": "claude-opus-4-6", "display_name": "Opus 4.6"},
            "context_window": {"used_percentage": 30.0},
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps({"model": "opus"}))

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler.handle(hook_input)

        # High effort = 3 of 5 bars active (orange), 2 dim bars trailing
        assert "\033[38;5;208m▌▌▌\033[2;37m▌▌" in result.context[0]

    def test_effort_suffix_docstring_matches_default(self, handler: ModelContextHandler) -> None:
        """_get_effort_suffix docstring must state the real default ('high'), not 'medium'.

        Doc-vs-code drift: the code defaults to _EFFORT_DEFAULT == 'high', so the
        docstring must not claim 'medium' for unset effort on Claude 4+.
        """
        from claude_code_hooks_daemon.handlers.status_line import model_context

        doc = handler._get_effort_suffix.__doc__
        assert doc is not None
        assert model_context._EFFORT_DEFAULT == "high"
        assert 'defaults to "high"' in doc
        assert 'defaults to "medium"' not in doc

    def test_read_effort_level_falls_back_to_default_on_oserror(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """_read_effort_level returns daemon default on OSError for Claude 4+."""
        settings_file = tmp_path / "settings.json"
        settings_file.write_text('{"effortLevel": "medium"}')

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            with patch("pathlib.Path.read_text", side_effect=OSError("permission denied")):
                result = handler._read_effort_level({}, "claude-sonnet-4-6")

        # Claude 4+ falls back to daemon default ("high"), not None
        assert result == "high"

    def test_read_effort_level_returns_none_on_oserror_for_old_models(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """_read_effort_level returns None on OSError for pre-4.x models."""
        settings_file = tmp_path / "settings.json"
        settings_file.write_text('{"effortLevel": "medium"}')

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            with patch("pathlib.Path.read_text", side_effect=OSError("permission denied")):
                result = handler._read_effort_level({}, "claude-3-5-sonnet-20241022")

        assert result is None

    def test_read_effort_level_falls_back_to_default_on_invalid_json(
        self, handler: ModelContextHandler, tmp_path: Path
    ) -> None:
        """_read_effort_level returns daemon default on invalid JSON for Claude 4+."""
        settings_file = tmp_path / "settings.json"
        settings_file.write_text("{invalid json{{")

        with patch.object(handler, "_get_settings_path", return_value=settings_file):
            result = handler._read_effort_level({}, "claude-sonnet-4-6")

        assert result == "high"

    # --- Context-window-size-based thresholds ---
    # Thresholds are absolute token counts keyed by context window size: each
    # tier's percentage option times the tier's window (1M: 150k/300k/400k/600k).

    @pytest.mark.parametrize(
        ("tokens", "colour"),
        [
            (149_999, "\033[42m"),
            (150_000, "\033[43m"),
            (299_999, "\033[43m"),
            (300_000, "\033[48;5;208m"),
            (399_999, "\033[48;5;208m"),
            (400_000, "\033[41m"),
            (599_999, "\033[41m"),
            (600_000, "\033[101m"),
        ],
    )
    def test_1000k_boundaries_in_tokens(
        self, handler: ModelContextHandler, tokens: int, colour: str
    ) -> None:
        assert colour in self._render(handler, self._payload(tokens))

    def test_200k_uses_standard_thresholds(self, handler: ModelContextHandler) -> None:
        """200k window: 70K tokens (35%) is yellow, not the 1M tier's green."""
        text = self._render(handler, self._payload(70_000, _SIZE_200K))
        assert "\033[43m" in text
        assert "70K" in text

    def test_200k_thresholds_configurable(self, handler: ModelContextHandler) -> None:
        """A percentage option keeps its meaning at the full window: 40% of 200k = 80k."""
        handler._200k_orange_pct = 40
        handler._200k_red_pct = 60

        assert "\033[48;5;208m" in self._render(handler, self._payload(90_000, _SIZE_200K))
        assert "\033[41m" in self._render(handler, self._payload(120_000, _SIZE_200K))

    def test_1000k_thresholds_configurable(self, handler: ModelContextHandler) -> None:
        """20% of 1M = 200k tokens."""
        handler._1000k_orange_pct = 20
        handler._1000k_red_pct = 35

        assert "\033[48;5;208m" in self._render(handler, self._payload(220_000))

    def test_missing_context_window_size_uses_200k(self, handler: ModelContextHandler) -> None:
        """Missing context_window_size falls back to the 200k tier's thresholds."""
        assert "\033[43m" in self._render(handler, self._payload(70_000, None))

    def test_future_2000k_falls_back_to_1000k(self, handler: ModelContextHandler) -> None:
        """A hypothetical 2M window uses the largest configured tier (1000k)."""
        assert "\033[48;5;208m" in self._render(handler, self._payload(350_000, 2_000_000))


def test_the_settings_path_honours_claude_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan 00468 G13: user settings live under ``$CLAUDE_CONFIG_DIR``."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    handler = ModelContextHandler()
    assert handler._get_settings_path() == tmp_path / "cfg" / "settings.json"
