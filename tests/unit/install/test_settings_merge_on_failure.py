"""The settings merge reconciles ``onFailure`` on existing installs (Plan 00650 Task 2.2).

The decision hooks (PreToolUse, PermissionRequest) are registered with
``"onFailure": "block"`` so a forwarder crash refuses the call instead of
letting it through. An install made before that change has the entry without
the field; the merge must upgrade it. The merge's ownership rule (MERGE-SPEC,
Plan 00176) makes the daemon forwarder daemon-owned and REBUILT from
``canonical_hook_entry``, so a different value is overwritten and reported in
``hooks_refreshed`` exactly as any other stale canonical field is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants.events import EventID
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


class TestAnOldInstallIsUpgraded:
    def test_both_decision_hooks_gain_on_failure_block(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install())
        for json_key in _FAIL_CLOSED:
            assert _forwarder(merged, json_key)[ON_FAILURE_KEY] == "block", json_key

    def test_the_upgrade_is_reported_as_a_refresh_of_exactly_those_events(self) -> None:
        _, report = merge_settings(_old_install(), _old_install())
        assert set(report.hooks_refreshed) == _FAIL_CLOSED
        assert report.changed is True

    def test_every_other_event_is_left_byte_identical(self) -> None:
        old = _old_install()
        merged, _ = merge_settings(old, old)
        for json_key in HOOK_EVENTS_IN_SETTINGS:
            if json_key in _FAIL_CLOSED:
                continue
            assert merged["hooks"][json_key] == old["hooks"][json_key], json_key

    def test_the_merged_document_validates(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install())
        assert validate_settings_hooks(merged) == []

    def test_a_merged_document_merges_again_with_no_change(self) -> None:
        merged, _ = merge_settings(_old_install(), _old_install())
        _, report = merge_settings(merged, merged)
        assert report.changed is False


class TestADifferentValueFollowsTheOwnershipRule:
    def test_continue_is_rebuilt_to_block_and_reported(self) -> None:
        client = _old_install()
        _forwarder(client, "PreToolUse")[ON_FAILURE_KEY] = "continue"
        merged, report = merge_settings(client, client)
        assert _forwarder(merged, "PreToolUse") == canonical_hook_entry(
            EventID.PRE_TOOL_USE.bash_key
        )
        assert "PreToolUse" in report.hooks_refreshed

    def test_a_client_hook_sharing_the_event_keeps_its_own_shape(self) -> None:
        client = _old_install()
        own = {"type": "command", "command": "./ci/extra-gate.sh"}
        client["hooks"]["PreToolUse"].append({"hooks": [own]})
        merged, _ = merge_settings(client, client)
        assert merged["hooks"]["PreToolUse"][1] == {"hooks": [own]}


class TestOnDisk:
    def test_run_settings_merge_writes_the_upgraded_file(self, tmp_path: Path) -> None:
        client_path = tmp_path / "settings.json"
        default_path = tmp_path / "default.json"
        client_path.write_text(json.dumps(_old_install()), encoding="utf-8")
        default_path.write_text(json.dumps(_old_install()), encoding="utf-8")
        outcome = run_settings_merge(client_path, default_path)
        assert outcome.status is MergeStatus.MERGED
        written = json.loads(client_path.read_text(encoding="utf-8"))
        assert _forwarder(written, "PermissionRequest")[ON_FAILURE_KEY] == "block"
