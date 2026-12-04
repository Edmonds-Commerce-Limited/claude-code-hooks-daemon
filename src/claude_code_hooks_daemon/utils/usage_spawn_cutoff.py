"""Whether a session's new spawns are cut off near the usage limit (Plan 00479 Task 7.1).

Reads the world the usage pause reads (``utils.usage_environment.UsageEnvironment``:
the clock, the project config and the in-memory usage snapshot) and hands it to the
pure decision in ``core.usage_spawn_cutoff``. The one "is the cutoff active" answer,
shared by the PreToolUse handler that denies spawns, the status-line marker, and
``long_running_command_guard`` (which stops sending commands to the background while
the cutoff refuses them), so all three agree.

Not cut off, whatever the reading:

- the ``usage_spawn_cutoff`` handler switched off (its own ``enabled``, or excluded
  by the event's tag filters), read the way the registry decides it: nothing denies,
  so nothing may claim otherwise;

- a stale reading: a window not seen within ``EARLY_READING_MAX_AGE_SECONDS``, the
  freshness rule the early resume tick uses (Task 8.1), and a window past its reset;
- the owner's override (``usage-pause clear``) for the session, including a marker
  that cannot be read: the owner ruled running to the limit is allowed, so nothing
  holds past it;
- synthetic traffic, an empty session id, no project context;
- any failure while evaluating, which is logged and allows (fails open).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField
from claude_code_hooks_daemon.core.usage_spawn_cutoff import (
    SpawnCutoff,
    resolve_spawn_cutoff_config,
    spawn_cutoff_due,
)
from claude_code_hooks_daemon.daemon.synthetic_traffic import is_synthetic_event
from claude_code_hooks_daemon.handlers.registry import (
    build_handler_config_mapping,
    handler_is_enabled,
)
from claude_code_hooks_daemon.utils.cron_hosts import effective_hostname
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
from claude_code_hooks_daemon.utils.usage_pause import read_usage_override
from claude_code_hooks_daemon.utils.usage_pause_gate import (
    EARLY_READING_MAX_AGE_SECONDS,
    session_ceiling,
    untracked_dir,
)

logger = logging.getLogger(__name__)

#: The ``usage_spawn_cutoff`` handler's tags, here so the tag gate below reads the
#: same tags the handler is registered with.
SPAWN_CUTOFF_HANDLER_TAGS: Final[tuple[str, ...]] = (HandlerTag.BLOCKING, HandlerTag.WORKFLOW)

#: The config key of the ``hooks-daemon.yaml`` event block the handler sits under.
_PRE_TOOL_USE_KEY: Final[str] = "pre_tool_use"


def spawn_cutoff_handler_enabled(config: Config) -> bool:
    """Whether the registry would run the ``usage_spawn_cutoff`` handler under ``config``."""
    return handler_is_enabled(
        build_handler_config_mapping(config).get(_PRE_TOOL_USE_KEY),
        HandlerID.USAGE_SPAWN_CUTOFF.config_key,
        SPAWN_CUTOFF_HANDLER_TAGS,
        default_enabled=True,
    )


def active_spawn_cutoff(hook_input: Mapping[str, Any], env: UsageEnvironment) -> SpawnCutoff | None:
    """The tripped window when this session's new spawns are cut off, else None.

    Total: any exception (an unreadable snapshot included) is logged at warning and
    read as "not cut off".
    """
    cutoff: SpawnCutoff | None = None
    try:
        cutoff = _active(hook_input, env)
    except Exception as exc:
        # Deliberately broad: this runs on every main-thread spawn, and the handler
        # chain would turn an exception into a deny of the call.
        log_and_continue(
            logger,
            exc,
            reason="the usage spawn cutoff fails open (None): an evaluation that raises, an unreadable usage snapshot included, must never deny a spawn",
        )
    return cutoff


def _active(hook_input: Mapping[str, Any], env: UsageEnvironment) -> SpawnCutoff | None:
    session_id = str(hook_input.get(HookInputField.SESSION_ID) or "")
    if not session_id or is_synthetic_event(hook_input):
        return None
    now = env.clock()
    config = env.config_loader()
    snapshot = env.usage_loader(now)
    cutoff = spawn_cutoff_due(
        snapshot,
        resolve_spawn_cutoff_config(config, effective_hostname(hook_input)),
        session_ceiling(config, hook_input),
        now=now,
        max_reading_age_seconds=EARLY_READING_MAX_AGE_SECONDS,
    )
    if cutoff is None:
        return None
    if not spawn_cutoff_handler_enabled(config):
        logger.debug("usage spawn cutoff: the usage_spawn_cutoff handler is off; allowing")
        return None
    directory = untracked_dir()
    if directory is None:
        logger.debug("usage spawn cutoff: no project context, so no override check; allowing")
        return None
    if read_usage_override(directory, session_id, now=now) is not None:
        logger.debug("usage spawn cutoff: the owner's override clears it for %s", session_id)
        return None
    return cutoff
