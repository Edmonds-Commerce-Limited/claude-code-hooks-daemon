"""Issue #896: relocation of retired handler keys without a config merge.

A merge with the example config as both baselines brings back every block the
user left out (default-on handlers turned off, comments lost). The paths with
no baseline therefore run the relocation alone, which must leave a config that
has nothing to move byte-identical.
"""

from __future__ import annotations

import re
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


def test_a_changed_config_keeps_its_original_beside_it(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_WITH_RELOCATABLE, encoding="utf-8")

    relocate_handler_keys_in_file(config)

    backups = [p for p in tmp_path.iterdir() if p != config]
    assert len(backups) == 1
    assert re.fullmatch(r"hooks-daemon\.yaml\.backup-\d{8}-\d{6}(-\d+)?", backups[0].name)
    assert backups[0].read_text(encoding="utf-8") == _WITH_RELOCATABLE


def test_a_second_relocation_does_not_overwrite_the_first_copy(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_WITH_RELOCATABLE, encoding="utf-8")
    relocate_handler_keys_in_file(config)
    again = yaml.safe_load(config.read_text(encoding="utf-8"))
    again["handlers"]["stop"] = {"dismissive_language_detector": {"enabled": True}}
    second_original = "# a second commented original\n" + yaml.safe_dump(again, sort_keys=False)
    config.write_text(second_original, encoding="utf-8")

    relocate_handler_keys_in_file(config)

    contents = sorted(p.read_text(encoding="utf-8") for p in tmp_path.iterdir() if p != config)
    assert len(contents) == 2
    assert _WITH_RELOCATABLE in contents
    assert second_original in contents
    assert "# my own comment" in _WITH_RELOCATABLE


def test_a_config_with_nothing_to_move_leaves_no_new_file(tmp_path: Path) -> None:
    config = tmp_path / "hooks-daemon.yaml"
    config.write_text(_MINIMAL, encoding="utf-8")

    relocate_handler_keys_in_file(config)

    assert list(tmp_path.iterdir()) == [config]
