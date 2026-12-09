"""The generated config leaves git_upstream_checker's mode unset (Plan 00654 Task 3.2).

An unset mode follows ``branches.mode`` (``warn``, or ``auto-pull`` in single-branch
mode), so writing ``mode: warn`` into every generated config would pin the
feature-branch default on a single-branch repository.
"""

from __future__ import annotations

import yaml

from claude_code_hooks_daemon.daemon.init_config import ConfigTemplate


def test_generated_upstream_checker_sets_no_mode() -> None:
    config = yaml.safe_load(ConfigTemplate.generate_full())
    block = config["handlers"]["session_start"]["git_upstream_checker"]
    assert block["enabled"] is True
    assert "mode" not in block.get("options", {})
    assert block["options"]["auto_fetch"] is True
