"""Presence-only compaction advisories of CcySupervisorIntegrityHandler (issue #543).

Two advisories, never a block, asserting no numeric ceiling:
1. neither the autoCompactWindow setting nor CLAUDE_CODE_AUTO_COMPACT_WINDOW is set;
2. a ccy (container) session whose project has no armed .claude/ccy/ supervisor.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.session_start.ccy_supervisor_integrity import (
    CcySupervisorIntegrityHandler,
)

_MODULE = "claude_code_hooks_daemon.handlers.session_start.ccy_supervisor_integrity"
_ENV_VAR = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
_CCY_ENV = "CCY_HOST_HOSTNAME"
_ARMED_ENV = 'export CCY_CLAUDE_WRAPPER="$HOME/x/claude-supervise --arm --"\n'


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(_ENV_VAR, raising=False)
    monkeypatch.delenv(_CCY_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")


def _run(project_root: Path, source: str | None = "startup") -> list[str]:
    handler = CcySupervisorIntegrityHandler()
    hook_input: dict[str, object] = {"hook_event_name": "SessionStart"}
    if source is not None:
        hook_input["source"] = source
    with patch.object(handler, "_get_project_root", return_value=project_root):
        result = handler.handle(hook_input)
    assert result.decision == Decision.ALLOW
    return list(result.context)


def _settings(root: Path, name: str, data: object) -> None:
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / name).write_text(json.dumps(data))


class TestAutoCompactWindowPresence:
    def test_warns_when_nothing_set(self, tmp_path: Path) -> None:
        text = "\n".join(_run(tmp_path))
        assert "autoCompactWindow" in text
        assert _ENV_VAR in text
        assert "settings.json" in text

    def test_silent_when_env_var_set(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_ENV_VAR, "500000")
        assert _run(tmp_path) == []

    def test_empty_env_var_counts_as_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_ENV_VAR, "")
        assert "autoCompactWindow" in "\n".join(_run(tmp_path))

    @pytest.mark.parametrize("name", ["settings.json", "settings.local.json"])
    def test_silent_when_setting_present(self, tmp_path: Path, name: str) -> None:
        _settings(tmp_path, name, {"autoCompactWindow": 500000})
        assert _run(tmp_path) == []

    def test_silent_when_env_section_sets_variable(self, tmp_path: Path) -> None:
        _settings(tmp_path, "settings.json", {"env": {_ENV_VAR: "500000"}})
        assert _run(tmp_path) == []

    def test_warns_when_settings_lack_key(self, tmp_path: Path) -> None:
        _settings(tmp_path, "settings.json", {})
        assert "autoCompactWindow" in "\n".join(_run(tmp_path))

    @pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
    def test_unreadable_settings_do_not_raise(self, tmp_path: Path, content: str) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text(content)
        assert "autoCompactWindow" in "\n".join(_run(tmp_path))

    def test_asserts_no_numeric_ceiling(self, tmp_path: Path) -> None:
        text = "\n".join(_run(tmp_path))
        assert not any(ch.isdigit() for ch in text)


class TestCcyContainerSupervisorPresence:
    @pytest.fixture(autouse=True)
    def _window_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_ENV_VAR, "1")

    def test_silent_when_ccy_not_detected(self, tmp_path: Path) -> None:
        assert _run(tmp_path) == []

    def test_warns_in_container_without_ccy_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "host1")
        text = "\n".join(_run(tmp_path))
        assert "no .claude/ccy/" in text
        assert "deploy_supervisor: true" in text
        assert "commit" in text

    def test_warns_in_container_when_not_armed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "host1")
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text("# CCY_CLAUDE_WRAPPER disarmed\n")
        text = "\n".join(_run(tmp_path))
        assert "not armed" in text
        assert "deploy_supervisor: true" in text

    def test_armed_setup_gets_no_presence_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "host1")
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text(_ARMED_ENV)
        text = "\n".join(_run(tmp_path))
        assert "no .claude/ccy/" not in text
        assert "not armed" not in text

    def test_blank_ccy_marker_is_not_ccy(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "  ")
        assert _run(tmp_path) == []


def _user_settings(tmp_path: Path, data: object) -> None:
    home = tmp_path / "home" / ".claude"
    home.mkdir(parents=True)
    (home / "settings.json").write_text(json.dumps(data))


class TestUserLevelSettings:
    def test_silent_when_user_settings_set_window(self, tmp_path: Path) -> None:
        _user_settings(tmp_path, {"autoCompactWindow": 1})
        assert _run(tmp_path / "proj") == []

    def test_silent_when_user_env_section_sets_variable(self, tmp_path: Path) -> None:
        _user_settings(tmp_path, {"env": {_ENV_VAR: "1"}})
        assert _run(tmp_path / "proj") == []

    def test_warns_when_user_settings_lack_key(self, tmp_path: Path) -> None:
        _user_settings(tmp_path, {})
        text = "\n".join(_run(tmp_path / "proj"))
        assert "autoCompactWindow" in text
        assert "~/.claude/settings.json" in text

    def test_unresolvable_home_does_not_raise(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom() -> Path:
            raise RuntimeError("no home")

        monkeypatch.setattr(Path, "home", boom)
        assert "autoCompactWindow" in "\n".join(_run(tmp_path / "proj"))


class TestStartupSourceOnly:
    @pytest.mark.parametrize("source", ["compact", "clear", "resume"])
    def test_silent_on_non_startup_sources(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "host1")
        assert _run(tmp_path, source=source) == []

    def test_fires_on_startup(self, tmp_path: Path) -> None:
        assert "autoCompactWindow" in "\n".join(_run(tmp_path, source="startup"))

    def test_fires_when_source_absent(self, tmp_path: Path) -> None:
        assert "autoCompactWindow" in "\n".join(_run(tmp_path, source=None))

    def test_existing_problems_still_reported_on_compact(self, tmp_path: Path) -> None:
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text(_ARMED_ENV)
        text = "\n".join(_run(tmp_path, source="compact"))
        assert "MISCONFIGURED" in text
        assert "AUTO-COMPACT WINDOW NOT SET" not in text


class TestPresenceCombinedWithProblems:
    def test_presence_lines_precede_problems(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(_CCY_ENV, "host1")
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text(_ARMED_ENV)
        text = "\n".join(_run(tmp_path))
        assert text.index("AUTO-COMPACT WINDOW NOT SET") < text.index("MISCONFIGURED")
