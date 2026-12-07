"""The seams that read the usage world: clock, project config, usage snapshot.

Shared by the usage pause (``utils.usage_pause_gate``), the spawn cutoff
(``utils.usage_spawn_cutoff``) and the status line. It holds no session-mode state:
nothing here reads the usage-pause record or the session-modes registry, so a
handler that only needs a usage READING imports this module and not the pause one.
That keeps a tool-call guard such as ``long_running_command_guard`` off the
mode-reader inventory (``tests/unit/handlers/test_session_mode_readers.py``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.data_layer import latest_usage
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot
from claude_code_hooks_daemon.utils.config_cache import default_config, load_config_cached

logger = logging.getLogger(__name__)


def load_project_config() -> Config:
    """The project's daemon config; defaults (so no ceiling) when it cannot be loaded."""
    try:
        return load_config_cached(ProjectContext.project_root() / ".claude" / "hooks-daemon.yaml")
    except (RuntimeError, ValidationError, OSError, ValueError) as exc:
        logger.debug("usage_environment: cannot load config, so no ceiling: %s", exc)
        return default_config()


def default_usage_loader(now: float) -> UsageSnapshot | None:
    """The daemon's latest usage snapshot (in memory; the file only before any Status event)."""
    return latest_usage(now=now)


@dataclass
class UsageEnvironment:
    """The seams a usage reader reads the world through; tests substitute fakes."""

    clock: Callable[[], float] = time.time
    config_loader: Callable[[], Config] = load_project_config
    usage_loader: Callable[[float], UsageSnapshot | None] = default_usage_loader
