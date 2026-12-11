"""The ``RelayDirectSpec`` every settings writer hands to ``canonical_hook_entry``.

Plan 00652 Task 2.3. ``canonical_hook_entry`` emits the relay-direct hook command
only for an event it is given a spec for, and only while
``EMIT_RELAY_DIRECT_COMMANDS`` is on. Every writer of hook commands into
``settings.json`` (settings merge, reconcile, registration repair) builds its
specs here, so flipping the flag changes all of them at once and none can be
forgotten.

Nothing host-specific enters a spec: the untracked dir is spelled relative to the
checkout root, from the same layout rule the forwarder guard uses
(``install_layout.get_untracked_dir``), and the per-event timeout is the number
the forwarder guard bakes (``forwarder_generator.client_timeout_ms``).
"""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from claude_code_hooks_daemon.config.models import PROJECT_CONFIG_FILE_NAMES, Config
from claude_code_hooks_daemon.constants.events import wired_event_metas
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.install.forwarder_generator import client_timeout_ms
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.hook_registration import RelayDirectSpec

logger = logging.getLogger(__name__)


def _project_config(project_root: Path) -> Config:
    """The project's config, or the defaults when it cannot be read.

    The writers run mid-install, where a broken config must not stop the
    settings file being written; the only config value used here is the
    transport timeout.
    """
    for name in PROJECT_CONFIG_FILE_NAMES:
        path = project_root / ".claude" / name
        if path.is_file():
            try:
                return Config.load(path)
            except (OSError, ValueError, yaml.YAMLError) as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=f"{path} could not be read for the relay-direct timeout; "
                    "the default transport timeout is used rather than fail a settings write",
                )
                break
    return Config()


def relay_direct_specs(project_root: Path) -> dict[str, RelayDirectSpec]:
    """One spec per relay-eligible forwarder for the install at ``project_root``.

    Keyed by the forwarder's ``bash_key``.
    """
    config = _project_config(project_root)
    untracked = get_untracked_dir(project_root).relative_to(project_root).as_posix()
    return {
        meta.bash_key: RelayDirectSpec(
            untracked_dir=untracked,
            timeout_ms=client_timeout_ms(config.daemon.transport, meta.bash_key),
        )
        for meta in wired_event_metas()
        if meta.relay_eligible
    }


def relay_direct_specs_for_settings(settings_path: Path) -> dict[str, RelayDirectSpec]:
    """The specs for the project owning ``<project>/.claude/settings.json``."""
    return relay_direct_specs(settings_path.parent.parent)
