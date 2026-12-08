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
_ARMED_ENV = 'export CCY_CLAUDE_WRAPPER="$HOME/x/claude-supervise --arm --"\n'


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENV_VAR, raising=False)
    monkeypatch.setattr(f"{_MODULE}.in_container", lambda: False)


def _run(project_root: Path) -> list[str]:
    handler = CcySupervisorIntegrityHandler()
    with patch.object(handler, "_get_project_root", return_value=project_root):
        result = handler.handle({"hook_event_name": "SessionStart"})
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

    def test_silent_outside_container(self, tmp_path: Path) -> None:
        assert _run(tmp_path) == []

    def test_warns_in_container_without_ccy_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(f"{_MODULE}.in_container", lambda: True)
        text = "\n".join(_run(tmp_path))
        assert "no .claude/ccy/" in text
        assert "deploy_supervisor: true" in text
        assert "commit" in text

    def test_warns_in_container_when_not_armed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(f"{_MODULE}.in_container", lambda: True)
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text("# CCY_CLAUDE_WRAPPER disarmed\n")
        text = "\n".join(_run(tmp_path))
        assert "not armed" in text
        assert "deploy_supervisor: true" in text

    def test_armed_setup_gets_no_presence_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(f"{_MODULE}.in_container", lambda: True)
        ccy = tmp_path / ".claude" / "ccy"
        ccy.mkdir(parents=True)
        (ccy / "ccy.env").write_text(_ARMED_ENV)
        text = "\n".join(_run(tmp_path))
        assert "no .claude/ccy/" not in text
        assert "not armed" not in text
