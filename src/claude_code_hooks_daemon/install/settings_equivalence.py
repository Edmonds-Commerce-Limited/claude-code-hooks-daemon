"""Whether two settings documents are the same once the hook command FORM is ignored.

Plan 00652 Task 2.3. ``scripts/install/settings_deploy.sh`` decides whether a
project's ``settings.json`` needs merging by comparing it with the shipped
template. The template carries the bash command form, while a project written
after ``EMIT_RELAY_DIRECT_COMMANDS`` is flipped carries the relay-direct form, so
a byte comparison would call every upgrade a difference. This compares the two
documents after rewriting each daemon-owned relay-direct command to the bash
command for the same forwarder, using the recognisers the settings merge and
validator already use. Anything else, including a command for another event, a
foreign command or any other key, still differs.

Run as ``python -m claude_code_hooks_daemon.install.settings_equivalence A B``:
exit 0 when equivalent, 1 when not (an unreadable file is "not"), 2 on usage.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.utils.hook_registration import (
    HOOK_COMMAND_TEMPLATE,
    HOOK_EVENTS_IN_SETTINGS,
    relay_direct_command_bash_key,
)

_USAGE_EXIT = 2
_ARGUMENT_COUNT = 2


def _canonical(settings: Mapping[str, Any]) -> dict[str, Any]:
    """A copy with each wired event's relay-direct command rewritten to the bash form."""
    result: dict[str, Any] = copy.deepcopy(dict(settings))
    hooks = result.get("hooks")
    if not isinstance(hooks, dict):
        return result
    for json_key, bash_key in HOOK_EVENTS_IN_SETTINGS.items():
        groups = hooks.get(json_key)
        if not isinstance(groups, list):
            continue
        for group in groups:
            inner_list = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(inner_list, list):
                continue
            for inner in inner_list:
                command = inner.get("command") if isinstance(inner, dict) else None
                # Only a relay command for THIS event's own forwarder is the
                # daemon's: one naming another event stays as it is and differs.
                if isinstance(command, str) and relay_direct_command_bash_key(command) == bash_key:
                    inner["command"] = HOOK_COMMAND_TEMPLATE.format(bash_key=bash_key)
    return result


def settings_equivalent(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """True when the documents are equal apart from the form of the daemon's hook commands."""
    return _canonical(left) == _canonical(right)


class SettingsUnreadableError(Exception):
    """A settings file is absent, unreadable, not JSON, or not a JSON object."""


def load_settings(path: Path) -> Mapping[str, Any]:
    """The parsed settings document at ``path``.

    Raises:
        SettingsUnreadableError: the file cannot be read, is not valid JSON, or
            is not a JSON object; the message names the file and the cause.
    """
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SettingsUnreadableError(f"{path} could not be read as JSON: {error}") from error
    if not isinstance(loaded, dict):
        raise SettingsUnreadableError(f"{path} is not a JSON object")
    return loaded


def main(argv: Sequence[str]) -> int:
    """Entry point: ``main([left, right])``; see the module docstring for the exit codes."""
    if len(argv) != _ARGUMENT_COUNT:
        print("usage: settings_equivalence LEFT.json RIGHT.json", file=sys.stderr)
        return _USAGE_EXIT
    try:
        left, right = load_settings(Path(argv[0])), load_settings(Path(argv[1]))
    except SettingsUnreadableError as error:
        print(f"settings_equivalence: {error}", file=sys.stderr)
        return 1
    return 0 if settings_equivalent(left, right) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
