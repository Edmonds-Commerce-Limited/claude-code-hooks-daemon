"""Every writer of hook commands passes the install's RelayDirectSpec (Plan 00652 Task 2.3).

Release N+1 flips ``EMIT_RELAY_DIRECT_COMMANDS``. These tests patch the flag ON
and pin that each caller then writes the relay-direct form for both install
layouts, and that with the flag OFF the written file is unchanged.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants.events import wired_event_metas
from claude_code_hooks_daemon.daemon.cli import cmd_reconcile_settings, cmd_settings_merge
from claude_code_hooks_daemon.install.settings_merge import (
    _validate_daemon_forwarders,
    merge_settings,
)
from claude_code_hooks_daemon.utils import hook_registration
from claude_code_hooks_daemon.utils.hook_registration import (
    HOOK_COMMAND_TEMPLATE,
    HOOK_EVENTS_IN_SETTINGS,
    build_hook_registration,
    daemon_hook_command_bash_key,
    reconcile_settings_hooks,
    relay_direct_command_bash_key,
    validate_settings_hooks,
)
from claude_code_hooks_daemon.utils.permission_surface import strip_permission_surface
from claude_code_hooks_daemon.utils.settings_repair import repair_settings_registrations

_ELIGIBLE = {m.bash_key for m in wired_event_metas() if m.relay_eligible}
_LAYOUTS = {"client": ".claude/hooks-daemon/untracked", "self": "untracked"}


def _project(tmp_path: Path, layout: str) -> Path:
    """A project root; a self-install carries the daemon source tree at its root."""
    root = tmp_path / "proj"
    (root / ".claude").mkdir(parents=True)
    if layout == "self":
        (root / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
    return root


def _commands(settings: dict[str, Any]) -> dict[str, str]:
    """``json_key -> command`` of the one daemon hook each wired event carries."""
    return {
        json_key: groups[0]["hooks"][0]["command"] for json_key, groups in settings["hooks"].items()
    }


def _assert_relay_form(settings: dict[str, Any], untracked: str) -> None:
    commands = _commands(settings)
    assert set(commands) == set(HOOK_EVENTS_IN_SETTINGS)
    for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
        command = commands[json_key]
        if bash_key in _ELIGIBLE:
            assert relay_direct_command_bash_key(command) == bash_key
            assert f"--event {bash_key} --untracked {untracked} " in command
        else:
            assert command == HOOK_COMMAND_TEMPLATE.format(bash_key=bash_key)


@pytest.fixture
def flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)


class TestTransportSettingsTheRelayCommandCannotHonour:
    """Flag ON: a project with the relay off or a custom relay binary keeps the bash form."""

    @pytest.mark.parametrize(
        "transport_yaml",
        ["    relay_enabled: false\n", "    relay_binary: /opt/relay/hooks-relay\n"],
    )
    def test_repair_and_merge_keep_the_bash_form(
        self, tmp_path: Path, transport_yaml: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, "client")
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            f"version: '1.0'\ndaemon:\n  transport:\n{transport_yaml}", encoding="utf-8"
        )
        path = root / ".claude" / "settings.json"
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        assert repair_settings_registrations(path).repaired is True
        for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
            written = json.loads(path.read_text(encoding="utf-8"))["hooks"][json_key]
            assert written[0]["hooks"][0]["command"] == HOOK_COMMAND_TEMPLATE.format(
                bash_key=bash_key
            )

        new_default = _shipped(tmp_path / "new-default.json")
        path.write_text(new_default.read_text(encoding="utf-8"), encoding="utf-8")
        assert cmd_settings_merge(_merge_args(path, new_default)) == 0
        assert json.loads(path.read_text(encoding="utf-8")) == json.loads(
            new_default.read_text(encoding="utf-8")
        )


class TestAnAlreadyCompleteFileLoadsNoConfig:
    def test_repair_no_op_builds_no_specs_with_the_flag_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _project(tmp_path, "client")
        path = root / ".claude" / "settings.json"
        complete, _ = reconcile_settings_hooks({})
        path.write_text(json.dumps(complete), encoding="utf-8")

        def refuse(path: Path) -> Config:
            raise AssertionError("config loaded on the no-op path")

        monkeypatch.setattr(Config, "load", staticmethod(refuse))
        assert repair_settings_registrations(path).repaired is False


@pytest.mark.parametrize("layout", sorted(_LAYOUTS))
class TestRepair:
    def test_flag_on_writes_the_relay_form(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        assert repair_settings_registrations(path).repaired is True
        _assert_relay_form(json.loads(path.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_off_is_unchanged(self, tmp_path: Path, layout: str) -> None:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        repair_settings_registrations(path)
        expected, _ = reconcile_settings_hooks({"hooks": {}})
        assert path.read_text(encoding="utf-8") == json.dumps(expected, indent=2) + "\n"


@pytest.mark.parametrize("layout", sorted(_LAYOUTS))
class TestReconcileSettingsCli:
    def test_flag_on_new_file_gets_the_relay_form(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        assert cmd_reconcile_settings(argparse.Namespace(path=path, check=False)) == 0
        _assert_relay_form(json.loads(path.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_on_existing_file_gets_the_relay_form_for_missing_events(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        assert cmd_reconcile_settings(argparse.Namespace(path=path, check=False)) == 0
        _assert_relay_form(json.loads(path.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_off_is_unchanged(self, tmp_path: Path, layout: str) -> None:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        assert cmd_reconcile_settings(argparse.Namespace(path=path, check=False)) == 0
        expected, _ = reconcile_settings_hooks({})
        assert path.read_text(encoding="utf-8") == json.dumps(expected, indent=2) + "\n"


def _shipped(path: Path) -> Path:
    shipped = {
        "hooks": {
            json_key: build_hook_registration(bash_key)
            for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items()
        }
    }
    path.write_text(json.dumps(shipped), encoding="utf-8")
    return path


def _merge_args(client: Path, new_default: Path) -> argparse.Namespace:
    return argparse.Namespace(
        client=str(client),
        new_default=str(new_default),
        old_default="",
        installed_version_reader=lambda: None,
    )


@pytest.mark.parametrize("layout", sorted(_LAYOUTS))
class TestSettingsMergeCli:
    def test_flag_on_fresh_install_writes_the_relay_form(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        client = root / ".claude" / "settings.json"
        new_default = _shipped(tmp_path / "new-default.json")
        assert cmd_settings_merge(_merge_args(client, new_default)) == 0
        _assert_relay_form(json.loads(client.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_on_upgrade_rewrites_bash_commands_to_the_relay_form(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        client = root / ".claude" / "settings.json"
        new_default = _shipped(tmp_path / "new-default.json")
        client.write_text(new_default.read_text(encoding="utf-8"), encoding="utf-8")
        assert cmd_settings_merge(_merge_args(client, new_default)) == 0
        _assert_relay_form(json.loads(client.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_on_missing_event_is_added_in_the_relay_form(
        self, tmp_path: Path, layout: str, flag_on: None
    ) -> None:
        root = _project(tmp_path, layout)
        client = root / ".claude" / "settings.json"
        new_default = _shipped(tmp_path / "new-default.json")
        client.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        assert cmd_settings_merge(_merge_args(client, new_default)) == 0
        _assert_relay_form(json.loads(client.read_text(encoding="utf-8")), _LAYOUTS[layout])

    def test_flag_off_fresh_install_is_the_shipped_file_byte_for_byte(
        self, tmp_path: Path, layout: str
    ) -> None:
        root = _project(tmp_path, layout)
        client = root / ".claude" / "settings.json"
        new_default = _shipped(tmp_path / "new-default.json")
        assert cmd_settings_merge(_merge_args(client, new_default)) == 0
        assert json.loads(client.read_text(encoding="utf-8")) == json.loads(
            new_default.read_text(encoding="utf-8")
        )

    def test_flag_off_upgrade_leaves_a_current_file_untouched(
        self, tmp_path: Path, layout: str
    ) -> None:
        root = _project(tmp_path, layout)
        client = root / ".claude" / "settings.json"
        new_default = _shipped(tmp_path / "new-default.json")
        client.write_text(new_default.read_text(encoding="utf-8"), encoding="utf-8")
        before = client.read_bytes()
        assert cmd_settings_merge(_merge_args(client, new_default)) == 0
        assert client.read_bytes() == before


@pytest.mark.parametrize("layout", sorted(_LAYOUTS))
class TestAnN1FileIsAcceptedByTheNDaemon:
    """The N daemon is this code with the flag OFF and no spec: it must accept the file."""

    def _n1_settings(self, tmp_path: Path, layout: str) -> dict[str, Any]:
        root = _project(tmp_path, layout)
        path = root / ".claude" / "settings.json"
        path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        repair_settings_registrations(path)
        loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return loaded

    def test_validator_and_forwarder_discriminator_accept_it(
        self, tmp_path: Path, layout: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with monkeypatch.context() as ctx:
            ctx.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
            settings = self._n1_settings(tmp_path, layout)
        _assert_relay_form(settings, _LAYOUTS[layout])
        assert validate_settings_hooks(settings) == []
        assert _validate_daemon_forwarders(settings) == []
        for groups in settings["hooks"].values():
            command = groups[0]["hooks"][0]["command"]
            assert daemon_hook_command_bash_key(command) is not None

    def test_the_n_merge_refreshes_it_in_place_without_duplicating(
        self, tmp_path: Path, layout: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with monkeypatch.context() as ctx:
            ctx.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
            settings = self._n1_settings(tmp_path, layout)
        merged, _ = merge_settings(settings, {"hooks": {}}, None)
        assert _validate_daemon_forwarders(merged) == []
        for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
            assert [h["command"] for g in merged["hooks"][json_key] for h in g["hooks"]] == [
                HOOK_COMMAND_TEMPLATE.format(bash_key=bash_key)
            ]

    def test_permission_surface_strip_recognises_the_relay_form(
        self, tmp_path: Path, layout: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with monkeypatch.context() as ctx:
            ctx.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
            settings = self._n1_settings(tmp_path, layout)
        stripped, _ = strip_permission_surface(settings)
        assert "PermissionRequest" not in stripped.get("hooks", {})
        assert "PreToolUse" in stripped["hooks"]
