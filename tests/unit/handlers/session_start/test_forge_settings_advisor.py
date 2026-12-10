"""Tests for ForgeSettingsAdvisorHandler (issue #629): flag forge settings that linearise history."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.session_start.forge_settings_advisor import (
    ForgeSettingsAdvisorHandler,
)
from claude_code_hooks_daemon.utils.forge_settings import GhRunner

_NEW = {"hook_event_name": "SessionStart", "source": "startup"}


def _gh(repo: dict[str, object]) -> GhRunner:
    protection = {
        "required_linear_history": {"enabled": False},
        "allow_force_pushes": {"enabled": False},
    }

    def run(args: Sequence[str]) -> tuple[int, str, str]:
        endpoint = args[-1]
        if endpoint.endswith("/protection"):
            return 0, json.dumps(protection), ""
        if "/rules/" in endpoint:
            return 0, "[]", ""
        return 0, json.dumps(repo), ""

    return run


@pytest.fixture
def handler(tmp_path: Path) -> ForgeSettingsAdvisorHandler:
    advisor = ForgeSettingsAdvisorHandler()
    advisor.cache_path = tmp_path / "forge.json"
    return advisor


class TestForgeSettingsAdvisor:
    def test_matches_new_sessions_only(
        self, handler: ForgeSettingsAdvisorHandler, tmp_path: Path
    ) -> None:
        transcript = tmp_path / "transcript.jsonl"
        transcript.write_text('{"type": "user"}\n' * 200, encoding="utf-8")
        assert handler.matches(_NEW) is True
        assert handler.matches({**_NEW, "transcript_path": str(transcript)}) is False

    def test_flags_squash_merging(self, handler: ForgeSettingsAdvisorHandler) -> None:
        handler.run_gh = _gh({"default_branch": "main", "allow_squash_merge": True})
        result = handler.handle(_NEW)
        assert result.decision == Decision.ALLOW
        text = "\n".join(result.context)
        assert "allow_squash_merge" in text
        assert "owner" in text

    def test_silent_when_settings_are_clean(self, handler: ForgeSettingsAdvisorHandler) -> None:
        handler.run_gh = _gh({"default_branch": "main"})
        assert handler.handle(_NEW).context == []

    def test_fails_open_when_gh_is_unavailable(
        self, handler: ForgeSettingsAdvisorHandler, caplog: pytest.LogCaptureFixture
    ) -> None:
        def missing(_args: Sequence[str]) -> tuple[int, str, str]:
            return 127, "", "gh: command not found"

        handler.run_gh = missing
        with caplog.at_level("INFO"):
            result = handler.handle(_NEW)
        assert result.decision == Decision.ALLOW
        assert result.context == []
        assert "command not found" in caplog.text

    def test_has_an_acceptance_test(self, handler: ForgeSettingsAdvisorHandler) -> None:
        assert handler.get_acceptance_tests()
