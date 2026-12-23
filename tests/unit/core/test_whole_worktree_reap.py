"""Unit tests of the whole-worktree reap's own seams; the behaviour is in tests/unit/daemon/
test_cli_worktree_reap_whole*.py, which drive it through ``cmd_worktree_reap``."""

from __future__ import annotations

import os
from pathlib import Path

from claude_code_hooks_daemon.core.whole_worktree_reap import (
    DEFAULT_WALK_BUDGET_SECONDS,
    LOCK_NAME,
    real_device,
)


def test_real_device_is_the_lstat_device(tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to("/nonexistent/target")

    assert real_device(link) == os.lstat(link).st_dev


def test_the_lock_lives_under_a_fixed_name() -> None:
    assert LOCK_NAME == "hooks-daemon-reap.lock"


def test_the_walk_has_a_finite_default_budget() -> None:
    assert 0 < DEFAULT_WALK_BUDGET_SECONDS < 600
