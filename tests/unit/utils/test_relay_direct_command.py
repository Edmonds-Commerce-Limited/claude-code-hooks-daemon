"""Release N of Plan 00652 Task 2.3: the relay-direct hook command is RECOGNISED, not yet emitted.

The settings merge, the registration validator, the legacy migrator and the
permission-surface strip must all accept BOTH hook command forms. If any one
misses the relay form it reads it as a client hook, keeps it, and adds a bash
entry beside it, so the event is judged twice.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.install.settings_merge import merge_settings
from claude_code_hooks_daemon.utils import hook_registration
from claude_code_hooks_daemon.utils.hook_command_migration import (
    legacy_command_bash_key,
    migrate_settings_to_bash_invocation,
)
from claude_code_hooks_daemon.utils.hook_registration import (
    HOOK_COMMAND_TEMPLATE,
    RELAY_DIRECT_COMMAND_TEMPLATE,
    RelayDirectSpec,
    build_hook_registration,
    canonical_hook_entry,
    daemon_hook_command_bash_key,
    detect_legacy_hook_commands,
    relay_direct_command_bash_key,
    relay_direct_hook_command,
    validate_hook_commands,
)

_SPEC = RelayDirectSpec(untracked_dir=".claude/hooks-daemon/untracked", timeout_ms=30000)
_SELF_SPEC = RelayDirectSpec(untracked_dir="untracked", timeout_ms=45000)
_KEY = "pre-tool-use"


class TestBuilder:
    def test_command_names_the_binary_event_untracked_fallback_and_timeout(self) -> None:
        command = relay_direct_hook_command(_KEY, _SPEC)
        assert '"$R" --event pre-tool-use --untracked .claude/hooks-daemon/untracked' in command
        assert '--fallback "$CLAUDE_PROJECT_DIR/.claude/hooks/pre-tool-use"' in command
        assert "--timeout-ms 30000" in command

    def test_default_binary_is_the_deployed_path_with_env_override(self) -> None:
        command = relay_direct_hook_command(_KEY, _SPEC)
        assert (
            'R="${HOOKS_DAEMON_RELAY_BINARY:-$CLAUDE_PROJECT_DIR/'
            '.claude/hooks-daemon/untracked/bin/hooks-relay}"'
        ) in command

    def test_falls_back_to_bash_on_13_14_126_127_with_the_unused_marker(self) -> None:
        command = relay_direct_hook_command(_KEY, _SPEC)
        assert "case $rc in 14) exec bash" in command
        assert '13|126|127) HOOKS_DAEMON_RELAY_UNUSED="$R" exec bash' in command
        assert command.count("HOOKS_DAEMON_RELAY_UNUSED") == 1
        assert '"$CLAUDE_PROJECT_DIR/.claude/hooks/pre-tool-use" --no-relay' in command
        assert command.endswith("exit $rc")

    def test_names_no_machine_specific_path(self) -> None:
        command = relay_direct_hook_command(_KEY, _SELF_SPEC)
        assert "/workspace" not in command and "/home" not in command

    @pytest.mark.parametrize(
        "bash_key", ["stop", "subagent-stop", "worktree-create", "status-line"]
    )
    def test_ineligible_events_have_no_relay_command(self, bash_key: str) -> None:
        with pytest.raises(ValueError, match="not relay-eligible"):
            relay_direct_hook_command(bash_key, _SPEC)

    def test_unknown_key_is_refused(self) -> None:
        with pytest.raises(ValueError, match="not relay-eligible"):
            relay_direct_hook_command("no-such-event", _SPEC)

    @pytest.mark.parametrize("untracked", ["/abs/untracked", "../x", "", "a b", 'a"b'])
    def test_untracked_dir_must_be_a_plain_relative_path(self, untracked: str) -> None:
        with pytest.raises(ValueError, match="untracked"):
            RelayDirectSpec(untracked_dir=untracked, timeout_ms=1000)

    def test_timeout_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="timeout"):
            RelayDirectSpec(untracked_dir="untracked", timeout_ms=0)


class TestRecognition:
    @pytest.mark.parametrize("spec", [_SPEC, _SELF_SPEC])
    def test_relay_form_round_trips_to_its_key(self, spec: RelayDirectSpec) -> None:
        command = relay_direct_hook_command(_KEY, spec)
        assert relay_direct_command_bash_key(command) == _KEY
        assert daemon_hook_command_bash_key(command) == _KEY

    def test_bash_form_is_recognised_too(self) -> None:
        command = HOOK_COMMAND_TEMPLATE.format(bash_key=_KEY)
        assert daemon_hook_command_bash_key(command) == _KEY
        assert relay_direct_command_bash_key(command) is None

    def test_a_relay_command_naming_two_different_keys_is_not_ours(self) -> None:
        command = relay_direct_hook_command(_KEY, _SPEC).replace(
            "--event pre-tool-use", "--event post-tool-use"
        )
        assert daemon_hook_command_bash_key(command) is None

    def test_a_chained_client_command_is_not_ours(self) -> None:
        command = relay_direct_hook_command(_KEY, _SPEC) + "; my-client-script"
        assert daemon_hook_command_bash_key(command) is None

    def test_a_client_script_is_not_ours(self) -> None:
        assert daemon_hook_command_bash_key('"$CLAUDE_PROJECT_DIR"/.claude/hooks/my-scan') is None

    def test_relay_form_is_not_a_legacy_command(self) -> None:
        assert legacy_command_bash_key(relay_direct_hook_command(_KEY, _SPEC)) is None


class TestLegacyCommandCheck:
    """`detect_legacy_hook_commands` must accept the relay form on purpose.

    It passes today because the form's fallback path holds the wrapper fragment;
    these tests fail if a change to the check or the builder breaks that.
    """

    @pytest.mark.parametrize("spec", [_SPEC, _SELF_SPEC])
    def test_relay_form_is_not_reported_as_legacy(self, spec: RelayDirectSpec) -> None:
        settings = {"hooks": {"PreToolUse": [_hook_entry(relay_direct_hook_command(_KEY, spec))]}}
        assert detect_legacy_hook_commands(settings) == []

    def test_a_client_script_is_still_reported(self) -> None:
        settings = {"hooks": {"PreToolUse": [_hook_entry("python3 my-scan.py")]}}
        assert len(detect_legacy_hook_commands(settings)) == 1


def _hook_entry(command: str) -> dict[str, Any]:
    return {"matcher": "*", "hooks": [{"type": "command", "command": command}]}


class TestEmissionIsOffInThisRelease:
    def test_the_flag_is_off(self) -> None:
        assert hook_registration.EMIT_RELAY_DIRECT_COMMANDS is False

    def test_entry_stays_bash_even_when_a_spec_is_supplied(self) -> None:
        entry = canonical_hook_entry(_KEY, relay_direct=_SPEC)
        assert entry["command"] == HOOK_COMMAND_TEMPLATE.format(bash_key=_KEY)

    def test_entry_is_relay_form_only_with_the_flag_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
        entry = canonical_hook_entry(_KEY, relay_direct=_SPEC)
        assert entry["command"] == relay_direct_hook_command(_KEY, _SPEC)

    def test_flag_on_leaves_an_ineligible_event_on_bash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
        entry = canonical_hook_entry("stop", relay_direct=_SPEC)
        assert entry["command"] == HOOK_COMMAND_TEMPLATE.format(bash_key="stop")

    def test_no_spec_means_bash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(hook_registration, "EMIT_RELAY_DIRECT_COMMANDS", True)
        entry = canonical_hook_entry(_KEY)
        assert entry["command"] == HOOK_COMMAND_TEMPLATE.format(bash_key=_KEY)


def _settings_with_relay_form() -> dict[str, Any]:
    from claude_code_hooks_daemon.utils.hook_registration import expected_hook_events

    hooks: dict[str, Any] = {}
    for json_key, bash_key in expected_hook_events().items():
        entry = build_hook_registration(bash_key)
        if bash_key == _KEY:
            entry[0]["hooks"][0]["command"] = relay_direct_hook_command(bash_key, _SPEC)
        hooks[json_key] = entry
    return {"hooks": hooks}


class TestValidator:
    def test_relay_form_passes_validation(self) -> None:
        assert validate_hook_commands(_settings_with_relay_form()) == []

    def test_relay_form_for_the_wrong_event_is_reported(self) -> None:
        settings = _settings_with_relay_form()
        settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = relay_direct_hook_command(
            "post-tool-use", _SPEC
        )
        issues = validate_hook_commands(settings)
        assert any("PreToolUse" in issue for issue in issues)

    @pytest.mark.parametrize(
        ("json_key", "bash_key"),
        [("Stop", "stop"), ("WorktreeCreate", "worktree-create")],
    )
    def test_relay_form_on_an_ineligible_event_is_reported(
        self, json_key: str, bash_key: str
    ) -> None:
        """The relay is a byte pump and cannot serve these; the shape alone is not enough."""
        settings = _settings_with_relay_form()
        command = RELAY_DIRECT_COMMAND_TEMPLATE.replace("@bash_key@", bash_key)
        command = command.replace("@untracked@", _SPEC.untracked_dir)
        command = command.replace("@timeout_ms@", str(_SPEC.timeout_ms))
        assert relay_direct_command_bash_key(command) == bash_key  # the shape matches
        settings["hooks"][json_key][0]["hooks"][0]["command"] = command
        issues = validate_hook_commands(settings)
        assert any(json_key in issue for issue in issues), issues

    def test_relay_form_plus_bash_form_is_a_duplicate(self) -> None:
        settings = _settings_with_relay_form()
        settings["hooks"]["PreToolUse"][0]["hooks"].append(
            {"type": "command", "command": HOOK_COMMAND_TEMPLATE.format(bash_key=_KEY)}
        )
        assert any("2 daemon command hooks" in i for i in validate_hook_commands(settings))


class TestSettingsMerge:
    def test_relay_form_is_refreshed_in_place_not_duplicated(self) -> None:
        client = _settings_with_relay_form()
        merged, _report = merge_settings(copy.deepcopy(client), {"hooks": {}}, None)
        entries = merged["hooks"]["PreToolUse"]
        commands = [h["command"] for g in entries for h in g["hooks"]]
        assert commands == [HOOK_COMMAND_TEMPLATE.format(bash_key=_KEY)]

    def test_a_client_hook_beside_the_relay_form_is_kept(self) -> None:
        client = _settings_with_relay_form()
        client["hooks"]["PreToolUse"].append(
            {"hooks": [{"type": "command", "command": "my-client-hook"}]}
        )
        merged, _ = merge_settings(client, {"hooks": {}}, None)
        commands = [h["command"] for g in merged["hooks"]["PreToolUse"] for h in g["hooks"]]
        assert "my-client-hook" in commands
        assert sum(1 for c in commands if c != "my-client-hook") == 1


class TestMigrator:
    def test_relay_form_is_left_untouched(self, tmp_path: Path) -> None:
        settings = _settings_with_relay_form()
        path = tmp_path / "settings.json"
        path.write_text(json.dumps(settings), encoding="utf-8")
        result = migrate_settings_to_bash_invocation(path)
        assert result.migrated is False
        assert json.loads(path.read_text(encoding="utf-8")) == settings
