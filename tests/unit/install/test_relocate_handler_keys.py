"""The ``relocate_handler_keys`` entry module the upgrade script runs (Issue #896)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

from claude_code_hooks_daemon.install.relocate_handler_keys import main

_MODULE = "claude_code_hooks_daemon.install.relocate_handler_keys"
_CONFIG = (
    'version: "2.0"\nhandlers:\n  stop:\n    hedging_language_detector:\n      enabled: true\n'
)


def test_running_the_module_relocates_and_prints_no_runpy_warning(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_CONFIG, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", _MODULE, str(config)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "RuntimeWarning" not in result.stderr
    assert "handlers.stop.hedging_language_detector" in result.stdout
    after = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert "hedging_language_detector" not in after["handlers"].get("stop", {})


def test_main_reports_usage_for_the_wrong_argument_count() -> None:
    assert main([]) == 2
