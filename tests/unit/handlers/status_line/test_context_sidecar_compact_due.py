"""The context sidecar records a pre-limit compaction as due (Plan 00479 Tasks 9.2 and 9.6)."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.status_line.context_sidecar import (
    _SIDECAR_SUBDIR,
    ContextSidecarHandler,
)

NOW = 1_000_000.0
RESETS_AT = int(NOW) + 3600
SESSION = "sess-due"
TEN_MINUTES = 600


def _payload(
    *,
    used_pct: float = 50.0,
    window_size: int = 200_000,
    five_hour_pct: float | None = None,
    rate_limits: Any = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": {"id": "claude-opus-4-8"},
        "context_window": {
            "used_percentage": used_pct,
            "context_window_size": window_size,
            "total_input_tokens": int(used_pct * window_size / 100),
        },
        "session_id": SESSION,
    }
    if five_hour_pct is not None:
        payload["rate_limits"] = {
            "five_hour": {"used_percentage": five_hour_pct, "resets_at": RESETS_AT}
        }
    if rate_limits is not None:
        payload["rate_limits"] = rate_limits
    return payload


class TestCompactBeforeLimitField:
    @pytest.fixture(autouse=True)
    def project(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.status_line.context_sidecar."
            "ProjectContext.daemon_untracked_dir",
            classmethod(lambda cls: tmp_path),
        )
        self._clock = {"now": NOW}
        clock = self._clock
        monkeypatch.setattr(ContextSidecarHandler, "_now", lambda self: clock["now"])
        self._dir = tmp_path
        yield

    @pytest.fixture
    def handler(self) -> ContextSidecarHandler:
        handler = ContextSidecarHandler()
        handler._config_loader = Config
        return handler

    def _written(self) -> dict[str, Any]:
        path = self._dir / _SIDECAR_SUBDIR / f"{SESSION}.json"
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data

    def test_due_record_is_written_when_a_window_crosses_the_threshold(
        self, handler: ContextSidecarHandler
    ) -> None:
        handler.handle(_payload(used_pct=60.0, five_hour_pct=98.0))
        assert self._written()["compact_before_limit"] == {
            "window": "five_hour",
            "used_percent": 98.0,
            "resets_at": RESETS_AT,
            "trigger": "threshold",
        }

    def test_two_renders_with_a_fast_climb_record_a_projected_trigger(
        self, handler: ContextSidecarHandler
    ) -> None:
        handler.handle(_payload(used_pct=60.0, five_hour_pct=80.0))
        assert self._written()["compact_before_limit"] is None
        self._clock["now"] = NOW + TEN_MINUTES
        # 10 points in 10 minutes leaves 10 minutes, under the 20 minute default.
        handler.handle(_payload(used_pct=60.0, five_hour_pct=90.0))
        assert self._written()["compact_before_limit"] == {
            "window": "five_hour",
            "used_percent": 90.0,
            "resets_at": RESETS_AT,
            "trigger": "projected",
            "minutes_to_limit": 10.0,
        }

    def test_a_fresh_handler_projects_from_the_usage_history(
        self, handler: ContextSidecarHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        weekly = RESETS_AT + 7 * 86_400
        history = self._dir / "seed-history" / "usage-history.jsonl"
        history.parent.mkdir()
        history.write_text(
            "".join(
                json.dumps(
                    {
                        "observed_at": NOW - age,
                        "weekly_resets_at": weekly,
                        "five_hour": {"used_percentage": used, "resets_at": RESETS_AT},
                    }
                )
                + "\n"
                for age, used in ((TEN_MINUTES, 80.0), (120, 88.0))
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.status_line.context_sidecar."
            "resolve_usage_history_file",
            lambda: history,
        )
        handler.handle(
            _payload(
                used_pct=60.0,
                rate_limits={
                    "five_hour": {"used_percentage": 90.0, "resets_at": RESETS_AT},
                    "seven_day": {"used_percentage": 10.0, "resets_at": weekly},
                },
            )
        )
        assert self._written()["compact_before_limit"] == {
            "window": "five_hour",
            "used_percent": 90.0,
            "resets_at": RESETS_AT,
            "trigger": "projected",
            "minutes_to_limit": 10.0,
        }

    def test_a_slow_climb_is_not_projected(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_payload(used_pct=60.0, five_hour_pct=85.0))
        self._clock["now"] = NOW + TEN_MINUTES
        handler.handle(_payload(used_pct=60.0, five_hour_pct=85.5))
        assert self._written()["compact_before_limit"] is None

    def test_a_fast_climb_is_ignored_when_projection_is_disabled(
        self, handler: ContextSidecarHandler
    ) -> None:
        handler._config_loader = lambda: Config.model_validate(
            {"usage_compaction": {"projected_minutes": 0}}
        )
        handler.handle(_payload(used_pct=60.0, five_hour_pct=80.0))
        self._clock["now"] = NOW + TEN_MINUTES
        handler.handle(_payload(used_pct=60.0, five_hour_pct=90.0))
        assert self._written()["compact_before_limit"] is None

    def test_null_without_usage(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_payload(used_pct=60.0))
        assert self._written()["compact_before_limit"] is None

    def test_null_below_the_threshold(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_payload(used_pct=60.0, five_hour_pct=50.0))
        assert self._written()["compact_before_limit"] is None

    def test_null_when_the_context_is_below_the_floor(self, handler: ContextSidecarHandler) -> None:
        # 40% of 200k = 80k tokens, below the 100k floor.
        handler.handle(_payload(used_pct=40.0, five_hour_pct=99.0))
        assert self._written()["compact_before_limit"] is None

    def test_null_when_the_payload_usage_is_malformed(self, handler: ContextSidecarHandler) -> None:
        handler.handle(_payload(used_pct=60.0, rate_limits="junk"))
        assert self._written()["compact_before_limit"] is None

    def test_null_when_disabled(self, handler: ContextSidecarHandler) -> None:
        handler._config_loader = lambda: Config.model_validate(
            {"usage_compaction": {"enabled": False}}
        )
        handler.handle(_payload(used_pct=60.0, five_hour_pct=99.0))
        assert self._written()["compact_before_limit"] is None

    def test_pause_path_owns_it_when_a_host_ceiling_is_at_the_threshold(
        self, handler: ContextSidecarHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOOKS_DAEMON_HOSTNAME", "box")
        handler._config_loader = lambda: Config.model_validate(
            {"hosts": {"box": {"usage_ceiling": {"max_used_percent": 90}}}}
        )
        handler.handle(_payload(used_pct=60.0, five_hour_pct=98.0))
        assert self._written()["compact_before_limit"] is None

    def test_a_ceiling_above_the_threshold_does_not_stop_it(
        self, handler: ContextSidecarHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOOKS_DAEMON_HOSTNAME", "box")
        handler._config_loader = lambda: Config.model_validate(
            {"hosts": {"box": {"usage_ceiling": {"max_used_percent": 99}}}}
        )
        handler.handle(_payload(used_pct=60.0, five_hour_pct=98.0))
        assert self._written()["compact_before_limit"] is not None

    def test_a_failing_config_loader_still_writes_the_sidecar(
        self, handler: ContextSidecarHandler
    ) -> None:
        def failing_loader() -> Config:
            raise TypeError("loader broke")

        handler._config_loader = failing_loader
        handler.handle(_payload(used_pct=95.0, five_hour_pct=98.0))
        written = self._written()
        assert written["compact_before_limit"] is None
        assert written["red"] is True

    def test_real_config_loader_reads_the_project_file(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        project = tmp_path / "project"
        (project / ".claude").mkdir(parents=True)
        (project / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '1.0'\nusage_compaction:\n  five_hour: 98.5\n", encoding="utf-8"
        )
        monkeypatch.setattr(ProjectContext, "project_root", classmethod(lambda cls: project))
        handler = ContextSidecarHandler()
        handler.handle(_payload(used_pct=60.0, five_hour_pct=98.0))
        assert self._written()["compact_before_limit"] is None
        handler.handle(_payload(used_pct=60.0, five_hour_pct=99.0))
        assert self._written()["compact_before_limit"]["used_percent"] == 99.0
