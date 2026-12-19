"""Two settings documents that differ only in the form of the daemon's hook commands match."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.events import wired_event_metas
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.install.settings_equivalence import (
    SettingsUnreadableError,
    load_settings,
    main,
    settings_equivalent,
)
from claude_code_hooks_daemon.utils.hook_registration import (
    HOOK_EVENTS_IN_SETTINGS,
    RelayDirectSpec,
    build_hook_registration,
    relay_direct_hook_command,
)

_SPEC = RelayDirectSpec(untracked_dir=".claude/hooks-daemon/untracked", timeout_ms=30000)
_ELIGIBLE = {m.bash_key for m in wired_event_metas() if m.relay_eligible}


def _bash() -> dict[str, Any]:
    return {
        "hooks": {k: build_hook_registration(b) for k, b in HOOK_EVENTS_IN_SETTINGS.items()},
        "permissions": {"deny": ["Edit(//tmp/**)"]},
    }


def _relay(only: set[str] | None = None) -> dict[str, Any]:
    settings = _bash()
    for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
        if bash_key in _ELIGIBLE and (only is None or bash_key in only):
            settings["hooks"][json_key][0]["hooks"][0]["command"] = relay_direct_hook_command(
                bash_key, _SPEC
            )
    return settings


class TestSettingsEquivalent:
    def test_identical_documents_match(self) -> None:
        assert settings_equivalent(_bash(), _bash())

    def test_the_relay_form_for_every_event_matches_the_bash_form(self) -> None:
        assert settings_equivalent(_relay(), _bash())
        assert settings_equivalent(_bash(), _relay())

    def test_a_mix_of_the_two_forms_matches(self) -> None:
        assert settings_equivalent(_relay({"pre-tool-use", "session-start"}), _bash())

    def test_relay_forms_of_different_installs_match_each_other(self) -> None:
        other = _relay()
        other["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = relay_direct_hook_command(
            "pre-tool-use", RelayDirectSpec(untracked_dir="untracked", timeout_ms=45000)
        )
        assert settings_equivalent(other, _bash())

    def test_a_user_setting_difference_does_not_match(self) -> None:
        client = _relay()
        client["permissions"]["deny"].append("Bash(rm:*)")
        assert not settings_equivalent(client, _bash())

    def test_a_missing_event_does_not_match(self) -> None:
        client = _relay()
        del client["hooks"]["Notification"]
        assert not settings_equivalent(client, _bash())

    def test_a_foreign_command_does_not_match(self) -> None:
        client = _relay()
        client["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = "my-own-script"
        assert not settings_equivalent(client, _bash())

    def test_a_relay_command_for_another_event_does_not_match(self) -> None:
        client = _bash()
        client["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = relay_direct_hook_command(
            "post-tool-use", _SPEC
        )
        assert not settings_equivalent(client, _bash())

    def test_a_client_hook_beside_the_forwarder_does_not_match(self) -> None:
        client = _relay()
        client["hooks"]["PreToolUse"].append(
            {"hooks": [{"type": "command", "command": "my-client-hook"}]}
        )
        assert not settings_equivalent(client, _bash())

    def test_inputs_are_not_mutated(self) -> None:
        client = _relay()
        before = copy.deepcopy(client)
        settings_equivalent(client, _bash())
        assert client == before


class TestEntryPoint:
    def _files(self, tmp_path: Path, client: dict[str, Any]) -> tuple[Path, Path]:
        a, b = tmp_path / "client.json", tmp_path / "shipped.json"
        a.write_text(json.dumps(client), encoding="utf-8")
        b.write_text(json.dumps(_bash()), encoding="utf-8")
        return a, b

    def test_exit_zero_when_equivalent(self, tmp_path: Path) -> None:
        a, b = self._files(tmp_path, _relay())
        assert main([str(a), str(b)]) == 0

    def test_exit_one_when_different(self, tmp_path: Path) -> None:
        client = _relay()
        client["extra"] = 1
        a, b = self._files(tmp_path, client)
        assert main([str(a), str(b)]) == 1

    def test_an_unreadable_file_is_different_not_a_crash(self, tmp_path: Path) -> None:
        a, b = self._files(tmp_path, _relay())
        a.write_text("{ not json", encoding="utf-8")
        assert main([str(a), str(b)]) == 1

    def test_a_missing_file_is_different(self, tmp_path: Path) -> None:
        _, b = self._files(tmp_path, _relay())
        assert main([str(tmp_path / "absent.json"), str(b)]) == 1

    def test_an_unreadable_file_names_itself_and_the_reason_on_stderr(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        a, b = self._files(tmp_path, _relay())
        a.write_text("{ not json", encoding="utf-8")
        assert main([str(a), str(b)]) == 1
        assert str(a) in capsys.readouterr().err

    def test_a_non_object_document_is_named_on_stderr(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        a, b = self._files(tmp_path, _relay())
        a.write_text("[1, 2]", encoding="utf-8")
        assert main([str(a), str(b)]) == 1
        assert "not a JSON object" in capsys.readouterr().err

    def test_runs_as_a_module(self, tmp_path: Path) -> None:
        a, b = self._files(tmp_path, _relay())
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "claude_code_hooks_daemon.install.settings_equivalence",
                str(a),
                str(b),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=Timeout.REQUEST_LONG,
        )
        assert result.returncode == 0, result.stderr

    @pytest.mark.parametrize("argv", [[], ["only-one"]])
    def test_wrong_argument_count_is_a_usage_error(self, argv: list[str]) -> None:
        assert main(argv) == 2


class TestLoad:
    def test_returns_the_parsed_object(self, tmp_path: Path) -> None:
        path = tmp_path / "s.json"
        path.write_text('{"a": 1}', encoding="utf-8")
        assert load_settings(path) == {"a": 1}

    @pytest.mark.parametrize("content", [None, "{ not json", "[1]"])
    def test_raises_a_specific_error_when_unreadable(
        self, tmp_path: Path, content: str | None
    ) -> None:
        path = tmp_path / "s.json"
        if content is not None:
            path.write_text(content, encoding="utf-8")
        with pytest.raises(SettingsUnreadableError):
            load_settings(path)
