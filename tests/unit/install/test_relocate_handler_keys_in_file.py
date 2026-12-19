"""Issue #896: relocation of retired handler keys without a config merge.

A merge with the example config as both baselines brings back every block the
user left out (default-on handlers turned off, comments lost). The paths with
no baseline therefore run the relocation alone, which must leave a config that
has nothing to move byte-identical.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

from claude_code_hooks_daemon.install.handler_key_audit import relocate_handler_keys_in_file

_MINIMAL = """\
# my own comment
version: "2.0"
daemon:
  log_level: INFO  # trailing comment
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: true
"""

_WITH_RELOCATABLE = _MINIMAL + (
    "  stop:\n    hedging_language_detector:\n      enabled: true\n      priority: 42\n"
)


def test_a_config_with_nothing_to_move_is_left_byte_identical(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_MINIMAL, encoding="utf-8")

    records = relocate_handler_keys_in_file(config)

    assert records == []
    assert config.read_text(encoding="utf-8") == _MINIMAL


def test_only_the_relocatable_key_moves(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_WITH_RELOCATABLE, encoding="utf-8")
    before = yaml.safe_load(_WITH_RELOCATABLE)

    records = relocate_handler_keys_in_file(config)

    after = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert [r.source_path for r in records] == ["handlers.stop.hedging_language_detector"]
    assert "hedging_language_detector" not in after["handlers"].get("stop", {})
    moved = after["pseudo_events"]["nitpick"]["handlers"]["hedging_language"]
    assert moved == {"enabled": True, "priority": 42}
    assert after["handlers"]["pre_tool_use"] == before["handlers"]["pre_tool_use"]
    assert after["daemon"] == before["daemon"]
    assert set(after) == set(before) | {"pseudo_events"}


def test_the_module_entry_point_relocates_and_reports(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_WITH_RELOCATABLE, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "claude_code_hooks_daemon.install.handler_key_audit", str(config)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "handlers.stop.hedging_language_detector" in result.stdout
    assert "hedging_language_detector" not in yaml.safe_load(config.read_text())["handlers"].get(
        "stop", {}
    )
