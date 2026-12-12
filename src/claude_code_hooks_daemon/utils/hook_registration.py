"""Hook registration validation utility.

Shared logic for validating Claude Code hook registrations in settings.json.
Used by the SessionStart handler, install/upgrade validator, and health CLI.

Validates:
- All expected hook event types are registered
- No duplicate registrations across settings.json and settings.local.json
- Hook commands point to the correct daemon wrapper scripts
- settings.local.json contains NO hooks (policy: hooks are tracked in
  settings.json only)
- No legacy-style direct scripts that bypass the daemon — these should
  migrate to project-level handlers
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from claude_code_hooks_daemon.constants.events import EventID, wired_event_metas
from claude_code_hooks_daemon.constants.timeout import Timeout

# ---------------------------------------------------------------------------
# Single source of truth: expected hook events in settings.json
# ---------------------------------------------------------------------------
# Derived from EventID constants.  StatusLine uses a top-level "statusLine"
# key in settings.json rather than the "hooks" section, so it is excluded.

_STATUS_LINE_JSON_KEY = "StatusLine"

# Fragment that identifies a daemon-wrapper hook command.  Daemon-installed
# hooks always end with `/.claude/hooks/{bash_key}` — anything else is either
# a misconfiguration or a pre-daemon "legacy" inline script.
_DAEMON_WRAPPER_FRAGMENT = "/.claude/hooks/"


def _build_hook_events_map() -> dict[str, str]:
    """Build mapping of json_key -> bash_key for all WIRED hookable event types.

    Only ``wired=True`` events are included: catalogued-but-not-yet-wired events
    (Plan 00170 burn-down) have no forwarder or settings registration yet, so
    requiring them here would make ``hook_registration_checker`` flag a missing
    registration for a hook that deliberately does not exist yet. StatusLine is
    excluded because it registers under the top-level ``statusLine`` key rather
    than the ``hooks`` section.

    Returns:
        Dict mapping PascalCase json_key to kebab-case bash_key
    """
    return {
        meta.json_key: meta.bash_key
        for meta in wired_event_metas()
        if meta.json_key != _STATUS_LINE_JSON_KEY
    }


HOOK_EVENTS_IN_SETTINGS: dict[str, str] = _build_hook_events_map()


def expected_hook_events(*, omit_permission_surface: bool = False) -> dict[str, str]:
    """The json_key -> bash_key map of events settings.json must register.

    With ``daemon.omit_permission_surface`` on (Plan 00474) the PermissionRequest
    forwarder is deliberately absent, so it is not expected.
    """
    if not omit_permission_surface:
        return HOOK_EVENTS_IN_SETTINGS
    omitted = EventID.PERMISSION_REQUEST.json_key
    return {key: value for key, value in HOOK_EVENTS_IN_SETTINGS.items() if key != omitted}


# ---------------------------------------------------------------------------
# Validation functions
# ---------------------------------------------------------------------------


def validate_settings_hooks(
    settings: Mapping[str, object],
    *,
    omit_permission_surface: bool = False,
    on_failure_supported: bool = False,
) -> list[str]:
    """Check that settings dict contains all expected hook event registrations.

    Args:
        settings: Parsed contents of settings.json
        omit_permission_surface: The project opted out of the PermissionRequest
            forwarder (``daemon.omit_permission_surface``), so it is not required.
        on_failure_supported: The installed Claude Code is known to honour
            ``onFailure``. Only then is the decision hooks' failure policy
            checked; on an older or unknown version a missing field is correct.

    With ``on_failure_supported``, each decision-hook forwarder must carry
    ``"onFailure": "block"`` (see ``canonical_hook_entry``). A missing or
    different value is reported, never rewritten here; the settings merge
    rebuilds the forwarder from the canonical entry.

    Returns:
        List of issue descriptions (empty means all hooks are present and the
        decision hooks fail closed)
    """
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}

    issues: list[str] = []
    expected = expected_hook_events(omit_permission_surface=omit_permission_surface)
    for json_key in sorted(expected):
        if json_key not in hooks:
            issues.append(f"Missing hook registration for {json_key} in settings.json")
            continue
        bash_key = expected[json_key]
        if on_failure_supported and bash_key in _BASH_KEYS_FAILING_CLOSED:
            issues.extend(_on_failure_issues(json_key, bash_key, hooks[json_key]))
    return issues


def _daemon_forwarder_entries(event_hooks: object, bash_key: str) -> list[dict[str, Any]]:
    """Every inner-hook dict whose command runs this event's daemon forwarder.

    Identified the way ``validate_hook_commands`` identifies it, by the command
    ending in the forwarder path, so a client hook sharing the event array is
    never held to the daemon's failure policy. Every level is isinstance-guarded
    so a malformed settings.json is diagnosed rather than crashing.
    """
    if not isinstance(event_hooks, list):
        return []
    suffix = f"{_DAEMON_WRAPPER_FRAGMENT}{bash_key}"
    forwarders: list[dict[str, Any]] = []
    for hook_entry in event_hooks:
        inner_hooks = hook_entry.get("hooks") if isinstance(hook_entry, dict) else None
        if not isinstance(inner_hooks, list):
            continue
        for inner in inner_hooks:
            if not isinstance(inner, dict):
                continue
            command = inner.get(_HOOK_COMMAND_KEY)
            if isinstance(command, str) and command.endswith(suffix):
                forwarders.append(inner)
    return forwarders


def _on_failure_issues(json_key: str, bash_key: str, event_hooks: object) -> list[str]:
    """Report a decision-hook forwarder that does not fail closed.

    An event with no forwarder at all is ``validate_hook_commands``'s finding,
    not this one's, so it yields nothing here rather than a second report.
    """
    issues: list[str] = []
    for forwarder in _daemon_forwarder_entries(event_hooks, bash_key):
        if ON_FAILURE_KEY not in forwarder:
            issues.append(
                f"{json_key} daemon forwarder has no {ON_FAILURE_KEY!r} — expected "
                f"{ON_FAILURE_BLOCK!r}, so a forwarder crash or timeout lets the call "
                "through; the settings merge run by a daemon upgrade adds it"
            )
            continue
        value = forwarder[ON_FAILURE_KEY]
        if value != ON_FAILURE_BLOCK:
            issues.append(
                f"{json_key} daemon forwarder has {ON_FAILURE_KEY} {value!r}, expected "
                f"{ON_FAILURE_BLOCK!r} — a forwarder crash or timeout must refuse the "
                "call; the settings merge run by a daemon upgrade rebuilds it"
            )
    return issues


def detect_duplicate_hooks(
    settings: Mapping[str, object],
    local_settings: Mapping[str, object],
) -> list[str]:
    """Detect hook events registered in BOTH settings.json and settings.local.json.

    A hook present in both files causes Claude Code to run the hook command
    twice per event, which is almost always unintentional.

    Args:
        settings: Parsed contents of settings.json
        local_settings: Parsed contents of settings.local.json

    Returns:
        List of duplicate descriptions (empty means no duplicates)
    """
    main_hooks = settings.get("hooks", {})
    local_hooks = local_settings.get("hooks", {})

    if not isinstance(main_hooks, dict) or not isinstance(local_hooks, dict):
        return []

    issues: list[str] = []
    for event_key in sorted(local_hooks.keys()):
        if event_key in main_hooks:
            issues.append(
                f"Duplicate hook: {event_key} is registered in both "
                f"settings.json and settings.local.json — hook will fire twice"
            )
    return issues


def detect_local_hooks_misplacement(local_settings: Mapping[str, object]) -> list[str]:
    """Detect ANY hooks registered in settings.local.json.

    Policy: hooks configuration must live exclusively in settings.json.
    settings.local.json is for per-developer overrides (permissions, IDE
    settings) and is typically git-ignored, so any hooks there are:

    - Not tracked in version control → invisible to teammates and CI
    - Easily mistaken for tracked config → confusing to debug
    - Likely to cause silent duplicate firing if the same key also exists
      in settings.json

    Args:
        local_settings: Parsed contents of settings.local.json

    Returns:
        List of issue descriptions (empty means local settings contain no hooks)
    """
    local_hooks = local_settings.get("hooks", {})
    if not isinstance(local_hooks, dict):
        return []

    issues: list[str] = []
    for event_key in sorted(local_hooks.keys()):
        issues.append(
            f"Hook '{event_key}' is registered in settings.local.json — "
            "hooks must live in settings.json only (move the entry there and "
            "delete it from settings.local.json)"
        )
    return issues


def detect_legacy_hook_commands(settings: Mapping[str, object]) -> list[str]:
    """Detect hook commands that bypass the daemon's wrapper scripts.

    Daemon-installed hooks invoke `.../.claude/hooks/{bash_key}` — thin bash
    wrappers that forward events over the Unix socket to the daemon.  Any
    other command shape (inline Python, raw shell, absolute paths to bespoke
    scripts) bypasses the daemon entirely and represents a "legacy-style"
    setup from before the daemon was installed.

    The supported way to add project-specific behaviour is project-level
    handlers — see `init-project-handlers`.  A legacy script should either
    be removed (if redundant) or ported to a project handler so that it:

    - Benefits from the daemon's priority/dispatch ordering
    - Participates in the daemon's logging and error handling
    - Can be unit-tested alongside the rest of the handler suite

    Args:
        settings: Parsed contents of a settings file (main or local)

    Returns:
        List of issue descriptions (empty means all commands go through the
        daemon wrapper)
    """
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        return []

    issues: list[str] = []
    for event_key in sorted(hooks.keys()):
        event_hooks = hooks.get(event_key)
        if not isinstance(event_hooks, list):
            continue
        for hook_entry in event_hooks:
            if not isinstance(hook_entry, dict):
                continue
            inner_hooks = hook_entry.get("hooks", [])
            if not isinstance(inner_hooks, list):
                continue
            for command_entry in inner_hooks:
                if not isinstance(command_entry, dict):
                    continue
                command = command_entry.get("command", "")
                if not isinstance(command, str) or not command:
                    continue
                if _DAEMON_WRAPPER_FRAGMENT in command:
                    continue
                issues.append(
                    f"Hook '{event_key}' uses a legacy-style command "
                    f"that bypasses the hooks daemon: {command!r}. "
                    "Port it to a project-level handler via "
                    "`init-project-handlers` so it runs through the daemon."
                )
    return issues


def _collect_command_hook_commands(event_hooks: list[object]) -> list[str]:
    """Return the command string of every ``type: command`` hook for one event.

    Walks all entries and all inner hooks, because an event may legally carry
    several of each. A hook with no ``command`` key is a native
    ``prompt``/``agent`` hook and is deliberately skipped — it is not a daemon
    registration and must not be counted as one.

    Every level is isinstance-guarded (mirroring ``detect_legacy_hook_commands``)
    so a malformed settings.json is diagnosed rather than crashing the validator
    that exists to diagnose it.
    """
    commands: list[str] = []
    for hook_entry in event_hooks:
        if not isinstance(hook_entry, dict):
            continue
        inner_hooks = hook_entry.get("hooks", [])
        if not inner_hooks or not isinstance(inner_hooks, list):
            continue
        for command_entry in inner_hooks:
            if not isinstance(command_entry, dict):
                continue
            if _HOOK_COMMAND_KEY not in command_entry:
                continue  # a native prompt/agent hook, not a daemon registration
            command = command_entry.get(_HOOK_COMMAND_KEY)
            if not isinstance(command, str):
                continue
            commands.append(command)
    return commands


def validate_hook_commands(settings: dict[str, object]) -> list[str]:
    """Validate that hook commands point to the correct scripts.

    Checks that each hook event type has exactly one hook entry and that
    the command references the expected bash script name.

    Args:
        settings: Parsed contents of settings.json

    Returns:
        List of command issues (empty means all commands are correct)
    """
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        return []

    issues: list[str] = []
    for json_key, expected_bash_key in sorted(HOOK_EVENTS_IN_SETTINGS.items()):
        event_hooks = hooks.get(json_key)
        if not event_hooks or not isinstance(event_hooks, list):
            continue  # Missing hooks are caught by validate_settings_hooks

        # Collect every COMMAND hook across every entry. An event may legally
        # carry more than one entry and more than one inner hook: Claude Code
        # supports `prompt`/`agent` hooks that run in parallel with ours, and a
        # `matcher` applies per entry, so a scoped native hook is forced into an
        # entry of its own. Those carry no `command` key at all, which is what
        # distinguishes them here. Counting ENTRIES (or reading only
        # `inner_hooks[0]`) misread both arrangements as faults, while missing a
        # real double registration nested inside one entry — Plan 00266.
        commands = _collect_command_hook_commands(event_hooks)

        if len(commands) > 1:
            issues.append(
                f"{json_key} has {len(commands)} daemon command hooks "
                f"(expected 1) — likely duplicate registration"
            )
            continue

        if not commands:
            # Native hooks may sit ALONGSIDE the wrapper but must never replace
            # it: reconcile_settings_hooks is additive per EVENT, so once the
            # event key exists the self-heal will not restore a wrapper it no
            # longer sees, and every handler on that event goes silently dark.
            issues.append(
                f"{json_key} has no daemon command hook — a prompt/agent hook "
                f"must be added alongside the wrapper, never in place of it"
            )
            continue

        # Check that the command ends with the expected script name
        expected_suffix = f"/.claude/hooks/{expected_bash_key}"
        command = commands[0]
        if (
            relay_direct_command_bash_key(command) == expected_bash_key
            and expected_bash_key in _relay_eligible_bash_keys()
        ):
            # The relay-direct form: it names the wrapper as its fallback. Only an
            # event the relay can serve may carry it; on Stop, WorktreeCreate or
            # StatusLine it would skip the client-side translation the forwarder owns.
            continue
        if not command.endswith(expected_suffix):
            issues.append(
                f"{json_key} command does not end with {expected_suffix}: got {command!r}"
            )
        elif not command.startswith(BASH_INVOCATION_PREFIX):
            # Plan 00102 Phase 6. Ending with the right wrapper path was the
            # only thing checked here, and a BARE path satisfies that — so the
            # single most common way a registration breaks (a wrapper whose
            # exec bit was dropped, invoked directly) was invisible to the
            # validator whose job is to notice exactly that.
            #
            # Any `bash`-led invocation passes, not just the canonical string:
            # a deliberate `bash -x` for debugging still makes the exec bit
            # irrelevant, which is the property being asserted. Reporting it
            # would turn a working custom invocation into a false fault.
            issues.append(
                f"{json_key} command is not invoked through bash, so it depends "
                f"on the wrapper's executable bit: got {command!r}"
            )

    return issues


# ---------------------------------------------------------------------------
# SSoT-derived reconciliation (merge, not clobber)
# ---------------------------------------------------------------------------
# The reconciler ADDS every missing wired hook registration to a settings dict
# while preserving everything else. It is the single callable shared by the
# session-time self-heal (hook_registration_checker) and the install/upgrade
# merge (Plan 00176). The command shape mirrors install.py's post-Plan-00102
# ``bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/<bash_key>`` form so the exec bit on
# the forwarder is irrelevant. Command-SHAPE fixes for already-present events
# stay the responsibility of ``migrate_settings_to_bash_invocation`` — the
# reconciler only fills in MISSING events, never rewrites present ones.

_HOOK_COMMAND_TYPE = "command"
# The dict KEY that marks an inner hook as a shell-command registration. Shares
# its spelling with _HOOK_COMMAND_TYPE but is a different concept: native
# `prompt`/`agent` hooks have a `type` and no `command` key at all, and that
# absence is how they are told apart from a daemon registration.
_HOOK_COMMAND_KEY = "command"
# Public because it is the SSoT for the command SHAPE, and three places must
# render byte-identical strings: this reconciler, install.py's emitter (pinned
# by a drift test) and the Tier 2 migrator, which has to REBUILD a command
# rather than merely prefix one — a relative legacy path must come out
# anchored, not as `bash .claude/hooks/x` (Plan 00102 Phase 6).
HOOK_COMMAND_TEMPLATE = 'bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/{bash_key}'
# The `bash ` lead-in, shared with the migrator's already-migrated check.
BASH_INVOCATION_PREFIX = "bash "

# ---------------------------------------------------------------------------
# Relay-direct command form (Plan 00652 Task 2.3, H3)
# ---------------------------------------------------------------------------
# Calls the relay without the bash forwarder in front, and falls back to the
# forwarder when the relay cannot run (exit 13: an older binary that does not
# know `--event`; 14: the relay could not connect and, in `--event` mode, does
# not exec the forwarder itself; 126 and 127: the binary never ran). Stdin is
# still unread in all four cases, so the forwarder is a complete substitute, and
# it runs once: the relay never execs it in `--event` mode, so a forwarder's own
# 126 or 127 cannot reach the case. Only 13, 126 and 127 set
# HOOKS_DAEMON_RELAY_UNUSED (the marker means "the relay binary cannot run", and
# the daemon warns on it); on 14 the binary ran and only the connect failed,
# typically because the daemon is down, so the marker would be false. Design:
# DESIGN-relay-direct.md on branch plan/plugin-system-design, under
# CLAUDE/Plan/00658-plugin-system-design/.
#
# TWO-RELEASE ROLLOUT. Release N (this one) RECOGNISES both forms in the
# settings merge, the validator, the migrator and the permission-surface strip,
# and EMITS only the bash form. Release N+1 flips EMIT_RELAY_DIRECT_COMMANDS.
# A rollback from N+1 to N then rewrites the commands back to bash; a rollback
# to anything older than N would leave the event judged twice.
EMIT_RELAY_DIRECT_COMMANDS: bool = False

#: ``@name@`` marks a substitution. Not ``str.format``: the command is full of
#: shell braces.
RELAY_DIRECT_COMMAND_TEMPLATE = (
    'R="${HOOKS_DAEMON_RELAY_BINARY:-$CLAUDE_PROJECT_DIR/@untracked@/bin/hooks-relay}"; '
    '"$R" --event @bash_key@ --untracked @untracked@ '
    '--fallback "$CLAUDE_PROJECT_DIR/.claude/hooks/@bash_key@" --timeout-ms @timeout_ms@; '
    'rc=$?; case $rc in 14) exec bash "$CLAUDE_PROJECT_DIR/.claude/hooks/@bash_key@" --no-relay;; '
    '13|126|127) HOOKS_DAEMON_RELAY_UNUSED="$R" '
    'exec bash "$CLAUDE_PROJECT_DIR/.claude/hooks/@bash_key@" --no-relay;; esac; exit $rc'
)

_RELAY_DIRECT_FIELD_PATTERNS: dict[str, str] = {
    "bash_key": "[a-z][a-z0-9-]*",
    "untracked": "[A-Za-z0-9_.][A-Za-z0-9_./-]*",
    "timeout_ms": "[0-9]+",
}
_UNTRACKED_DIR_PATTERN = re.compile(_RELAY_DIRECT_FIELD_PATTERNS["untracked"])


def _compile_relay_direct_pattern() -> re.Pattern[str]:
    """The template as a regex: the first use of a field captures, later uses must repeat it."""
    seen: set[str] = set()

    def field_pattern(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in seen:
            return f"(?P={name})"
        seen.add(name)
        return f"(?P<{name}>{_RELAY_DIRECT_FIELD_PATTERNS[name]})"

    return re.compile(re.sub(r"@(\w+)@", field_pattern, re.escape(RELAY_DIRECT_COMMAND_TEMPLATE)))


_RELAY_DIRECT_PATTERN = _compile_relay_direct_pattern()
_BASH_COMMAND_PATTERN = re.compile(
    re.sub(r"\\\{bash_key\\\}", "(?P<bash_key>[a-z][a-z0-9-]*)", re.escape(HOOK_COMMAND_TEMPLATE))
)


@dataclass(frozen=True)
class RelayDirectSpec:
    """The install-dependent parts of a relay-direct command.

    Attributes:
        untracked_dir: The daemon untracked dir below the checkout root,
            spelled relative (``untracked`` or ``.claude/hooks-daemon/untracked``),
            so a tracked settings file carries no machine-specific path.
        timeout_ms: The per-event client wait, as the forwarder guard bakes it.
    """

    untracked_dir: str
    timeout_ms: int

    def __post_init__(self) -> None:
        parts = self.untracked_dir.split("/")
        if (
            _UNTRACKED_DIR_PATTERN.fullmatch(self.untracked_dir) is None
            or ".." in parts
            or "" in parts
        ):
            raise ValueError(
                f"untracked dir must be a plain relative path below the checkout, "
                f"got {self.untracked_dir!r}"
            )
        if self.timeout_ms <= 0:
            raise ValueError(f"timeout must be positive milliseconds, got {self.timeout_ms}")


def _relay_eligible_bash_keys() -> frozenset[str]:
    return frozenset(m.bash_key for m in wired_event_metas() if m.relay_eligible)


def relay_direct_hook_command(bash_key: str, spec: RelayDirectSpec) -> str:
    """The relay-direct hook command for one relay-eligible forwarder.

    Raises:
        ValueError: ``bash_key`` is not a wired, relay-eligible event; the relay
            is a byte pump and cannot serve Stop, WorktreeCreate or StatusLine.
    """
    if bash_key not in _relay_eligible_bash_keys():
        raise ValueError(f"{bash_key!r} is not relay-eligible; it keeps the bash command")
    return (
        RELAY_DIRECT_COMMAND_TEMPLATE.replace("@bash_key@", bash_key)
        .replace("@untracked@", spec.untracked_dir)
        .replace("@timeout_ms@", str(spec.timeout_ms))
    )


def relay_direct_command_bash_key(command: str) -> str | None:
    """The forwarder a relay-direct command is for, or None if it is not exactly that shape."""
    match = _RELAY_DIRECT_PATTERN.fullmatch(command)
    return match.group("bash_key") if match is not None else None


def daemon_hook_command_bash_key(command: str) -> str | None:
    """The forwarder a daemon-owned hook command is for, in EITHER current form."""
    match = _BASH_COMMAND_PATTERN.fullmatch(command)
    if match is not None:
        return match.group("bash_key")
    return relay_direct_command_bash_key(command)


_DEFAULT_HOOK_TIMEOUT_SECONDS = Timeout.REGISTERED_HOOK_TIMEOUT
# PreToolUse / PostToolUse carry an explicit per-invocation timeout; all other
# forwarders use Claude Code's default. Kept in lockstep with install.py's
# ``_HOOKS_WITH_TIMEOUT`` via the shared EventID bash_keys.
_BASH_KEYS_WITH_TIMEOUT = frozenset({EventID.PRE_TOOL_USE.bash_key, EventID.POST_TOOL_USE.bash_key})
# Claude Code's per-hook failure policy: with "block", a hook that cannot start,
# times out, exits with an unexpected code or prints invalid JSON blocks the
# action instead of letting it through (vendored hooks.md, "Block the action
# when a hook fails"; v2.1.295+).
ON_FAILURE_KEY = "onFailure"
ON_FAILURE_BLOCK = "block"
# The first Claude Code that honours `onFailure` on command hooks: vendored
# remote-docs/code.claude.com/docs/en/hooks.md L487 ("Requires Claude Code
# v2.1.295 or later") and L973. Settings validation rejects invalid fields
# (changelog v1.0.82), so an older client may refuse the WHOLE file and lose
# every hook; the field is therefore emitted only for a version known to be at
# least this one.
MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE = "2.1.295"
# The first Claude Code that accepts a k/M suffix (`200k`, `1M`) on
# CLAUDE_CODE_AUTO_COMPACT_WINDOW: vendored remote-docs/code.claude.com/docs/en/
# env-vars.md ("Suffixed values such as 200k require v2.1.304 or later").
MIN_CLAUDE_CODE_VERSION_FOR_COMPACT_WINDOW_SUFFIX = "2.1.304"
# The two DECISION hooks fail closed: a guard daemon whose forwarder crashes
# must refuse the call, not wave it through. Every other event keeps Claude
# Code's default, because a failed advisory hook should not stop the session
# (Plan 00650 Task 2.1).
_BASH_KEYS_FAILING_CLOSED = frozenset(
    {EventID.PRE_TOOL_USE.bash_key, EventID.PERMISSION_REQUEST.bash_key}
)
_SEMVER_PARTS = 3


def _semver(version: str | None) -> tuple[int, ...] | None:
    """``major.minor.patch`` as a tuple, or None when it is not exactly that."""
    if not version:
        return None
    parts = version.split(".")
    if len(parts) != _SEMVER_PARTS or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return tuple(int(part) for part in parts)


def claude_code_at_least(claude_code_version: str | None, minimum_version: str) -> bool | None:
    """Three-way answer: True (at least ``minimum_version``), False (known older), None (unknown)."""
    installed = _semver(claude_code_version)
    minimum = _semver(minimum_version)
    if installed is None or minimum is None:
        return None
    return installed >= minimum


def on_failure_support(claude_code_version: str | None) -> bool | None:
    """Three-way answer: True (honours onFailure), False (known older), None (unknown).

    The settings merge needs the third answer. With the version unknown it must
    neither add the field nor strip one already there: stripping on a machine
    where ``claude`` is merely off PATH (CI, a bare terminal) would turn a
    fail-closed install back to fail-open with nothing said.
    """
    return claude_code_at_least(claude_code_version, MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE)


@dataclass(frozen=True)
class ReconcileResult:
    """Outcome of a settings.json hook reconciliation pass.

    Attributes:
        changed: True iff one or more missing registrations were added.
        events_added: Sorted json_keys of the events that were added (empty
            when ``changed`` is False).
    """

    changed: bool
    events_added: list[str] = field(default_factory=list)


def canonical_hook_entry(
    bash_key: str,
    *,
    on_failure_supported: bool = False,
    relay_direct: RelayDirectSpec | None = None,
) -> dict[str, Any]:
    """The one INNER-hook dict every source must emit for a forwarder.

    Public because the settings merge (Plan 00176) REBUILDS a stale entry rather
    than merely detecting it, and a rebuilt entry has to be indistinguishable
    from a freshly installed one by construction rather than by review.

    Args:
        bash_key: The forwarder's kebab-case name.
        on_failure_supported: The installed Claude Code is known to honour
            ``onFailure`` (see :func:`on_failure_support`). Only then do the
            decision hooks carry ``"onFailure": "block"``; the default is the
            version-blind entry every version accepts.
        relay_direct: The install's relay-direct parameters. Used only while
            :data:`EMIT_RELAY_DIRECT_COMMANDS` is on and the event is
            relay-eligible; otherwise the bash command is emitted.
    """
    emit_relay = (
        EMIT_RELAY_DIRECT_COMMANDS
        and relay_direct is not None
        and bash_key in _relay_eligible_bash_keys()
    )
    command: dict[str, Any] = {
        "type": _HOOK_COMMAND_TYPE,
        "command": (
            relay_direct_hook_command(bash_key, relay_direct)
            if emit_relay and relay_direct is not None
            else HOOK_COMMAND_TEMPLATE.format(bash_key=bash_key)
        ),
    }
    if bash_key in _BASH_KEYS_WITH_TIMEOUT:
        command["timeout"] = _DEFAULT_HOOK_TIMEOUT_SECONDS
    if on_failure_supported and bash_key in _BASH_KEYS_FAILING_CLOSED:
        command[ON_FAILURE_KEY] = ON_FAILURE_BLOCK
    return command


def build_hook_registration(
    bash_key: str,
    *,
    on_failure_supported: bool = False,
    relay_direct: Mapping[str, RelayDirectSpec] | None = None,
) -> list[dict[str, Any]]:
    """Build the settings.json ``hooks[event]`` value for a single forwarder.

    ``relay_direct`` maps a forwarder's ``bash_key`` to the install's spec for
    it (see :func:`canonical_hook_entry`); the writers pass the same mapping.
    """
    entry = canonical_hook_entry(
        bash_key,
        on_failure_supported=on_failure_supported,
        relay_direct=relay_direct.get(bash_key) if relay_direct is not None else None,
    )
    return [{"hooks": [entry]}]


def reconcile_settings_hooks(
    settings: dict[str, Any],
    *,
    omit_permission_surface: bool = False,
    relay_direct: Mapping[str, RelayDirectSpec] | None = None,
) -> tuple[dict[str, Any], ReconcileResult]:
    """Return a new settings dict with every missing wired hook registered.

    Pure function — the input ``settings`` is never mutated. The full wired
    hook set is derived from the SSoT (``HOOK_EVENTS_IN_SETTINGS`` /
    ``wired_event_metas()``); StatusLine is excluded (top-level key). Present
    events — including any client-added custom entries — are left untouched, and
    all non-``hooks`` top-level keys (``permissions``/``env``/``statusLine``/…)
    are preserved. A malformed (non-dict) ``hooks`` value is replaced with a
    fresh, fully-wired block rather than crashing.

    Args:
        settings: Parsed contents of a settings.json (may be empty/partial).
        omit_permission_surface: The project opted out of the PermissionRequest
            forwarder, so it is not re-added.
        relay_direct: The install's per-forwarder relay-direct specs; used for
            the registrations added here, only while
            :data:`EMIT_RELAY_DIRECT_COMMANDS` is on.

    Returns:
        ``(new_settings, ReconcileResult)`` where ``new_settings`` is a shallow
        copy with missing registrations added.
    """
    new_settings = dict(settings)

    existing_hooks = new_settings.get("hooks")
    new_hooks: dict[str, Any] = dict(existing_hooks) if isinstance(existing_hooks, dict) else {}

    expected = expected_hook_events(omit_permission_surface=omit_permission_surface)
    events_added: list[str] = []
    for json_key in sorted(expected):
        if json_key in new_hooks:
            continue
        new_hooks[json_key] = build_hook_registration(expected[json_key], relay_direct=relay_direct)
        events_added.append(json_key)

    new_settings["hooks"] = new_hooks
    return new_settings, ReconcileResult(changed=bool(events_added), events_added=events_added)
