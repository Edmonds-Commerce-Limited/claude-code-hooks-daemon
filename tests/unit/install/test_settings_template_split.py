"""The client template and this repository's live settings are separate files.

Plan 00650 Task 2.2. ``onFailure: "block"`` may only reach a Claude Code known
to honour it (>= 2.1.295). A tracked file that is both the verbatim client
template and this repository's live settings cannot satisfy both: carrying the
field ships it to every client, omitting it leaves this repository fail-open in
Code Mode. So the shipped template (``.claude/settings.template.json``) stays
version-blind and the live ``.claude/settings.json`` is what the version-gated
settings merge produces from it.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.install.settings_merge import merge_settings
from claude_code_hooks_daemon.utils.hook_registration import (
    _BASH_KEYS_FAILING_CLOSED,
    ON_FAILURE_KEY,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = REPO_ROOT / ".claude" / "settings.template.json"
LIVE = REPO_ROOT / ".claude" / "settings.json"
SCRIPTS = REPO_ROOT / "scripts"


def _load(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _forwarders(settings: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every (command-basename, inner hook dict) under ``hooks``."""
    found: list[tuple[str, dict[str, Any]]] = []
    for entries in settings["hooks"].values():
        for entry in entries:
            for inner in entry["hooks"]:
                found.append((inner["command"].rsplit("/", 1)[-1], inner))
    return found


def test_template_is_version_blind() -> None:
    """No client ever receives onFailure from the shipped file."""
    assert TEMPLATE.is_file()
    carrying = [name for name, inner in _forwarders(_load(TEMPLATE)) if ON_FAILURE_KEY in inner]
    assert carrying == []


def test_live_settings_fail_closed_for_decision_hooks_only() -> None:
    live = _forwarders(_load(LIVE))
    closed = sorted(name for name, inner in live if inner.get(ON_FAILURE_KEY) == "block")
    assert closed == sorted(_BASH_KEYS_FAILING_CLOSED)
    assert all(
        inner.get(ON_FAILURE_KEY) in (None, "block") for _, inner in live
    ), "onFailure carries only the block policy"


def test_live_settings_are_template_plus_on_failure() -> None:
    """Dropping onFailure from the live file gives back the template exactly."""
    live = copy.deepcopy(_load(LIVE))
    for _, inner in _forwarders(live):
        inner.pop(ON_FAILURE_KEY, None)
    assert live == _load(TEMPLATE)


def test_live_settings_are_what_the_gated_merge_produces() -> None:
    """Merging the template into the live file on a supporting Claude Code is a no-op."""
    live = _load(LIVE)
    merged, _ = merge_settings(
        client=copy.deepcopy(live),
        new_default=_load(TEMPLATE),
        old_default=_load(TEMPLATE),
        on_failure_supported=True,
    )
    assert merged == live


_SOURCE = re.compile(r'^SETTINGS_JSON_SOURCE="\$DAEMON_DIR/(?P<path>[^"]+)"$', re.M)


@pytest.mark.parametrize("script", ["install_version.sh", "upgrade_version.sh"])
def test_shell_installers_ship_the_template(script: str) -> None:
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert _SOURCE.findall(text) == [".claude/settings.template.json"]


def test_upgrade_baseline_prefers_template_and_falls_back_for_older_checkouts() -> None:
    """A checkout from before the split has only settings.json as its shipped default."""
    text = (SCRIPTS / "upgrade.sh").read_text(encoding="utf-8")
    assert "$DAEMON_DIR/.claude/settings.template.json" in text
    assert "$DAEMON_DIR/.claude/settings.json" in text
    assert text.index("settings.template.json") < text.index(
        'OLD_DEFAULT_SETTINGS_SOURCE="$DAEMON_DIR/.claude/settings.json"'
    )


def test_self_install_bootstrap_applies_the_gated_merge() -> None:
    """This repository gets its onFailure through the same gated path clients do."""
    text = (SCRIPTS / "bootstrap-self-install.sh").read_text(encoding="utf-8")
    assert "settings-merge" in text
    assert "--new-default .claude/settings.template.json" in text


def test_bootstrap_warns_on_an_escalated_merge_and_aborts_on_other_failures() -> None:
    """Exit 3 means nothing was written and a human should look; it must not stop the restart."""
    text = (SCRIPTS / "bootstrap-self-install.sh").read_text(encoding="utf-8")
    assert "merge_status=$?" in text
    assert '"$merge_status" -eq 3' in text
    assert 'exit "$merge_status"' in text
