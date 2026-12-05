"""SessionStart handler tests never start a real scratch-inventory refresh child."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.session_start import scratch_sweep


@pytest.fixture(autouse=True)
def _no_inventory_refresh_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """The refresh is a child process (Plan 00648 Task 2.5); a handler test only reads."""

    def not_started(_root: Path) -> None:
        return None

    monkeypatch.setattr(scratch_sweep, "_start_refresh", not_started)
