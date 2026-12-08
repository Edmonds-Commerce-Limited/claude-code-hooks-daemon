"""A template deployed verbatim still passes through the version-gated merge.

Plan 00650 Task 2.2. ``deploy_settings_json`` used to copy the version-blind
template into a project with no settings file, and to return early when the
project's file already matched it. Neither reached the gated ``settings-merge``,
so a project on a Claude Code that honours ``onFailure`` never got the field.
The probe is the real one (``claude --version``), faked here with a stub binary
on ``PATH``; the working directory is a temp dir so the probe's cache is too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.hook_registration import (
    _BASH_KEYS_FAILING_CLOSED,
    HOOK_EVENTS_IN_SETTINGS,
    ON_FAILURE_KEY,
    build_hook_registration,
)

LIB = Path(__file__).resolve().parents[2] / "scripts" / "install" / "settings_deploy.sh"


def _template() -> dict[str, Any]:
    return {
        "hooks": {
            json_key: build_hook_registration(bash_key)
            for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items()
        }
    }


def _deploy(tmp_path: Path, claude_version: str, *, existing: bool) -> dict[str, Any]:
    """Run the shell deploy against a stub ``claude`` and return the deployed file."""
    work = tmp_path / "work"
    fake_bin = tmp_path / "bin"
    work.mkdir()
    fake_bin.mkdir()
    stub = fake_bin / "claude"
    stub.write_text(f"#!/bin/sh\necho '{claude_version}'\n", encoding="utf-8")
    stub.chmod(0o755)

    source = tmp_path / "settings.template.json"
    source.write_text(json.dumps(_template(), indent=2) + "\n", encoding="utf-8")
    target = tmp_path / "client" / ".claude" / "settings.json"
    target.parent.mkdir(parents=True)
    if existing:
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")

    script = textwrap.dedent(f"""
        set -u
        print_success() {{ :; }}
        print_warning() {{ echo "WARNING: $*"; }}
        print_error()   {{ echo "ERROR: $*"; }}
        print_verbose() {{ :; }}
        OUTPUT_SH_LOADED=1
        source "{LIB}"
        deploy_settings_json "{source}" "{target}" "" "{sys.executable}" ""
    """)
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=work,
        env={**os.environ, "PATH": f"{fake_bin}:/usr/bin:/bin"},
        timeout=Timeout.VALIDATION_CHECK,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _closed_events(settings: dict[str, Any]) -> list[str]:
    return sorted(
        json_key
        for json_key, entries in settings["hooks"].items()
        for entry in entries
        for inner in entry["hooks"]
        if inner.get(ON_FAILURE_KEY) == "block"
    )


def _expected_events() -> list[str]:
    return sorted(
        json_key
        for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items()
        if bash_key in _BASH_KEYS_FAILING_CLOSED
    )


@pytest.mark.parametrize("existing", [False, True], ids=["first-install", "identical-file"])
class TestGatedOnTheInstalledClaudeCode:
    def test_a_supporting_version_gains_on_failure(self, tmp_path: Path, existing: bool) -> None:
        deployed = _deploy(tmp_path, "2.1.337 (Claude Code)", existing=existing)
        assert _closed_events(deployed) == _expected_events()

    def test_a_known_older_version_gains_nothing(self, tmp_path: Path, existing: bool) -> None:
        deployed = _deploy(tmp_path, "2.1.100 (Claude Code)", existing=existing)
        assert _closed_events(deployed) == []

    def test_an_unknown_version_gains_nothing(self, tmp_path: Path, existing: bool) -> None:
        deployed = _deploy(tmp_path, "not a version", existing=existing)
        assert _closed_events(deployed) == []
