"""The settings merge reconciles ``onFailure`` on existing installs (Plan 00650 Task 2.2).

The decision hooks (PreToolUse, PermissionRequest) are registered with
``"onFailure": "block"`` so a forwarder crash refuses the call instead of
letting it through, but ONLY when the installed Claude Code is known to honour
the field: an older one may reject an unknown field and with it the whole
settings file. The merge's ownership rule (MERGE-SPEC, Plan 00176) makes the
daemon forwarder daemon-owned and REBUILT from ``canonical_hook_entry``. A known
version decides the field and any change is reported in ``hooks_refreshed``; a
removal because the version is known to be older is also listed in
``on_failure_removed``. An unknown version keeps whatever value is there and
never adds one.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.events import EventID
from claude_code_hooks_daemon.daemon.cli import cmd_settings_merge
from claude_code_hooks_daemon.install.settings_merge import (
    MergeStatus,
    merge_settings,
    run_settings_merge,
)
from claude_code_hooks_daemon.utils.hook_command_migration import canonical_hook_command
from claude_code_hooks_daemon.utils.hook_registration import (
    HOOK_EVENTS_IN_SETTINGS,
    ON_FAILURE_KEY,
    canonical_hook_entry,
    validate_settings_hooks,
)

_FAIL_CLOSED = {EventID.PRE_TOOL_USE.json_key, EventID.PERMISSION_REQUEST.json_key}


def _old_install() -> dict[str, Any]:
    """A settings.json as every install before this change wrote it."""
    hooks: dict[str, Any] = {}
    for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
        inner: dict[str, Any] = {"type": "command", "command": canonical_hook_command(bash_key)}
        if json_key in {"PreToolUse", "PostToolUse"}:
            inner["timeout"] = 60
        hooks[json_key] = [{"hooks": [inner]}]
    return {"hooks": hooks}


def _forwarder(settings: dict[str, Any], json_key: str) -> dict[str, Any]:
    inner: dict[str, Any] = settings["hooks"][json_key][0]["hooks"][0]
    return inner


class TestAnOldInstallOnASupportedVersion:
    def test_both_decision_hooks_gain_on_failure_block(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install(), on_failure_supported=True)
        for json_key in _FAIL_CLOSED:
            assert _forwarder(merged, json_key)[ON_FAILURE_KEY] == "block", json_key

    def test_the_upgrade_is_reported_as_a_refresh_of_exactly_those_events(self) -> None:
        _, report = merge_settings(_old_install(), _old_install(), on_failure_supported=True)
        assert set(report.hooks_refreshed) == _FAIL_CLOSED
        assert report.changed is True

    def test_every_other_event_is_left_byte_identical(self) -> None:
        old = _old_install()
        merged, _ = merge_settings(old, old, on_failure_supported=True)
        for json_key in HOOK_EVENTS_IN_SETTINGS:
            if json_key in _FAIL_CLOSED:
                continue
            assert merged["hooks"][json_key] == old["hooks"][json_key], json_key

    def test_the_merged_document_validates(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install(), on_failure_supported=True)
        assert validate_settings_hooks(merged, on_failure_supported=True) == []

    def test_a_merged_document_merges_again_with_no_change(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install(), on_failure_supported=True)
        _, report = merge_settings(merged, merged, on_failure_supported=True)
        assert report.changed is False

    def test_continue_is_rebuilt_to_block_and_reported(self) -> None:
        client = _old_install()
        _forwarder(client, "PreToolUse")[ON_FAILURE_KEY] = "continue"
        merged, report = merge_settings(client, client, on_failure_supported=True)
        assert _forwarder(merged, "PreToolUse") == canonical_hook_entry(
            EventID.PRE_TOOL_USE.bash_key, on_failure_supported=True
        )
        assert "PreToolUse" in report.hooks_refreshed

    def test_a_stray_field_on_a_non_decision_hook_is_not_reported_as_a_version_removal(
        self,
    ) -> None:
        client = _old_install()
        _forwarder(client, "PostToolUse")[ON_FAILURE_KEY] = "block"
        merged, report = merge_settings(client, client, on_failure_supported=True)
        assert ON_FAILURE_KEY not in _forwarder(merged, "PostToolUse")
        assert "PostToolUse" in report.hooks_refreshed
        assert report.on_failure_removed == ()

    def test_a_client_hook_sharing_the_event_keeps_its_own_shape(self) -> None:
        client = _old_install()
        own = {"type": "command", "command": "./ci/extra-gate.sh"}
        client["hooks"]["PreToolUse"].append({"hooks": [own]})
        merged, _ = merge_settings(client, client, on_failure_supported=True)
        assert merged["hooks"]["PreToolUse"][1] == {"hooks": [own]}


def _blocking_install() -> dict[str, Any]:
    """An install a supported-version merge already gave the field."""
    merged, _ = merge_settings(_old_install(), _old_install(), on_failure_supported=True)
    return merged


class TestAnUnknownVersion:
    """No version read (CI, `claude` not on PATH): never add, never strip."""

    def test_an_old_install_is_left_exactly_as_it_was(self) -> None:
        old = _old_install()
        merged, report = merge_settings(old, old, on_failure_supported=None)
        assert merged == old
        assert report.changed is False

    def test_an_existing_block_is_kept(self) -> None:
        current = _blocking_install()
        merged, report = merge_settings(current, current, on_failure_supported=None)
        for json_key in _FAIL_CLOSED:
            assert _forwarder(merged, json_key)[ON_FAILURE_KEY] == "block", json_key
        assert report.changed is False
        assert report.on_failure_removed == ()

    def test_a_value_other_than_block_is_kept_too(self) -> None:
        current = _blocking_install()
        _forwarder(current, "PreToolUse")[ON_FAILURE_KEY] = "continue"
        merged, report = merge_settings(current, current, on_failure_supported=None)
        assert _forwarder(merged, "PreToolUse")[ON_FAILURE_KEY] == "continue"
        assert report.changed is False
        assert report.on_failure_removed == ()

    def test_unknown_is_the_default(self) -> None:
        current = _blocking_install()
        merged, _ = merge_settings(current, current)
        assert _forwarder(merged, "PreToolUse")[ON_FAILURE_KEY] == "block"

    def test_the_merged_document_validates_without_the_field(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install(), on_failure_supported=None)
        assert validate_settings_hooks(merged) == []


class TestAKnownOldVersion:
    def test_an_existing_block_is_removed_and_reported(self) -> None:
        current = _blocking_install()
        merged, report = merge_settings(current, current, on_failure_supported=False)
        for json_key in _FAIL_CLOSED:
            assert ON_FAILURE_KEY not in _forwarder(merged, json_key), json_key
        assert set(report.on_failure_removed) == _FAIL_CLOSED
        assert report.changed is True

    def test_an_install_without_it_reports_nothing_removed(self) -> None:
        _, report = merge_settings(_old_install(), _old_install(), on_failure_supported=False)
        assert report.on_failure_removed == ()
        assert report.changed is False


class TestOnDisk:
    def _paths(self, tmp_path: Path) -> tuple[Path, Path]:
        client_path = tmp_path / "settings.json"
        default_path = tmp_path / "default.json"
        client_path.write_text(json.dumps(_old_install()), encoding="utf-8")
        default_path.write_text(json.dumps(_old_install()), encoding="utf-8")
        return client_path, default_path

    def test_run_settings_merge_writes_the_upgraded_file(self, tmp_path: Path) -> None:
        client_path, default_path = self._paths(tmp_path)
        outcome = run_settings_merge(client_path, default_path, on_failure_supported=True)
        assert outcome.status is MergeStatus.MERGED
        written = json.loads(client_path.read_text(encoding="utf-8"))
        assert _forwarder(written, "PermissionRequest")[ON_FAILURE_KEY] == "block"

    @pytest.mark.parametrize(
        ("version", "expect_field"),
        [("2.1.337", True), ("2.1.294", False), (None, False)],
    )
    def test_the_cli_gates_on_the_installed_claude_code_version(
        self, tmp_path: Path, version: str | None, expect_field: bool
    ) -> None:
        client_path, default_path = self._paths(tmp_path)
        self._run_cli(client_path, default_path, version)
        written = json.loads(client_path.read_text(encoding="utf-8"))
        for json_key in _FAIL_CLOSED:
            assert (ON_FAILURE_KEY in _forwarder(written, json_key)) is expect_field

    @pytest.mark.parametrize(
        ("version", "expect_field"),
        [("2.1.337", True), ("2.1.294", False), (None, True)],
    )
    def test_the_cli_keeps_or_removes_an_existing_block(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        version: str | None,
        expect_field: bool,
    ) -> None:
        client_path, default_path = self._paths(tmp_path)
        client_path.write_text(json.dumps(_blocking_install()), encoding="utf-8")
        self._run_cli(client_path, default_path, version)
        written = json.loads(client_path.read_text(encoding="utf-8"))
        for json_key in _FAIL_CLOSED:
            assert (ON_FAILURE_KEY in _forwarder(written, json_key)) is expect_field
        out = capsys.readouterr().out
        assert ("onFailure removed" in out) is (not expect_field)

    def test_an_unreadable_project_config_falls_back_to_defaults(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        from claude_code_hooks_daemon.config.models import Config
        from claude_code_hooks_daemon.daemon.cli import _settings_merge_project_config

        claude_dir = tmp_path / ".claude"
        claude_dir.mkdir()
        (claude_dir / "hooks-daemon.yaml").write_text("handlers: [unclosed\n", encoding="utf-8")
        with caplog.at_level("WARNING"):
            config = _settings_merge_project_config(claude_dir / "settings.json")
        assert config == Config()
        assert caplog.records

    def _run_cli(self, client_path: Path, default_path: Path, version: str | None) -> None:
        args = argparse.Namespace(
            client=str(client_path),
            new_default=str(default_path),
            old_default=None,
            installed_version_reader=lambda: version,
        )
        assert cmd_settings_merge(args) == 0
