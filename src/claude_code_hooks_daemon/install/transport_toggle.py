"""Atomic, verified, auto-reverting transport toggle (Plan 00294).

Toggling ``daemon.transport.relay_enabled`` was a three-step manual dance
(config edit, forwarder regeneration, daemon restart) and every mis-sequenced
step during the Plan 00290 dogfood smeared a broken window across live
sessions. :func:`run_toggle` performs the whole sequence as ONE operation —
config flip -> forwarder regeneration -> daemon restart -> real-context
verification (:mod:`transport_verify`) — and AUTO-REVERTS the previous state
end-to-end on any verification failure, re-verifying the revert with the same
probes. A toggle can never strand a session on a broken transport.

The config flip is a TARGETED LINE EDIT of the ``relay_enabled:`` value, not
a YAML load/dump round-trip: the project config carries load-bearing comment
blocks (this repo's own EMERGENCY-suspension note among them) that a
serialising writer would destroy. The edit requires exactly one
``relay_enabled:`` line in the file and preserves every other byte,
including a trailing comment on the value line itself.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re

# SECURITY: subprocess runs only [sys.executable, -m, <this package's CLI>,
# ...] with a fixed argument list, no shell, no user input.
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.daemon.paths import get_untracked_dir
from claude_code_hooks_daemon.install.forwarder_generator import (
    load_transport_config,
    regenerate_deployed_hooks,
)
from claude_code_hooks_daemon.install.relay_deploy import (
    deploy_relay_if_configured,
    relay_binary_defect,
    resolve_relay_binary_path,
)
from claude_code_hooks_daemon.install.transport_verify import (
    ProbeResult,
    resolve_events_dir,
    run_probes,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.relay_host import relay_supported_by_host
from claude_code_hooks_daemon.version import __version__

logger = logging.getLogger(__name__)

#: The last toggle's verification result, persisted alongside the daemon's
#: other state in its untracked dir so ``transport status`` can report it.
STATE_FILENAME = "transport-toggle-state.json"
#: Written before a toggle changes anything and removed only once the project is
#: in a verified state (verified success or verified revert). Its presence means
#: a toggle was killed or left unverified and the project may be half-changed.
PENDING_FILENAME = "transport-toggle-pending.json"

#: Daemon restart budget, seconds — stop + start + verification inside
#: ``cmd_restart`` all fit comfortably; a hang must not strand the toggle.
_RESTART_TIMEOUT_SECONDS = 120

_RELAY_ENABLED_LINE = re.compile(
    r"^(?P<prefix>\s*relay_enabled\s*:\s*)(?P<value>true|false)(?P<suffix>\s*(?:#.*)?)$",
    re.MULTILINE,
)


class TransportToggleError(Exception):
    """A toggle precondition failed (missing/ambiguous config)."""


@dataclass(frozen=True)
class ToggleOutcome:
    """The result of one ``transport on``/``transport off`` invocation."""

    action: str
    changed: bool
    #: True/False = verification ran and passed/failed; None = no-op toggle,
    #: nothing to verify.
    verified: bool | None
    failures: list[str] = field(default_factory=list)
    reverted: bool = False
    revert_verified: bool | None = None
    #: The config already held the requested value, but the DEPLOYED forwarders
    #: disagreed with it and were brought back into line. Distinct from
    #: ``changed``, which means the config itself moved — a reconcile leaves it
    #: untouched.
    reconciled: bool = False
    #: The route (``build``/``download``) that wrote the relay binary during
    #: this toggle, or None when no binary was written. A provisioned binary
    #: is a change in its own right, independent of ``changed``/``reconciled``.
    provisioned_route: str | None = None
    #: Where that binary was written; set together with ``provisioned_route``.
    provisioned_binary: str | None = None
    #: The tracked config gained an explicit ``relay_enabled`` line, whatever else happened.
    seeded: bool = False

    @property
    def succeeded(self) -> bool:
        return self.verified is None or self.verified

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "changed": self.changed,
            "verified": self.verified,
            "failures": list(self.failures),
            "reverted": self.reverted,
            "revert_verified": self.revert_verified,
            "reconciled": self.reconciled,
            "provisioned_route": self.provisioned_route,
            "provisioned_binary": self.provisioned_binary,
        }


@dataclass(frozen=True)
class RelayProvision:
    """What :func:`ensure_relay_binary` found or did.

    All fields None: the binary was already present and executable. ``failure``
    set: it is absent and could not be provisioned. ``route``/``binary`` set:
    it was absent and has just been written by that route, at that path.
    """

    failure: str | None = None
    route: str | None = None
    binary: str | None = None


def _config_path(project_root: Path) -> Path:
    return project_root / ".claude" / "hooks-daemon.yaml"


def _match_relay_enabled(config_path: Path) -> re.Match[str]:
    if not config_path.is_file():
        raise TransportToggleError(f"config file not found: {config_path}")
    content = config_path.read_text()
    matches = list(_RELAY_ENABLED_LINE.finditer(content))
    if len(matches) != 1:
        raise TransportToggleError(
            f"expected exactly one 'relay_enabled:' line in {config_path}, "
            f"found {len(matches)} — refusing a targeted edit it cannot make safely"
        )
    return matches[0]


def read_relay_enabled(config_path: Path) -> bool:
    """Read the ``relay_enabled`` value via the same targeted-line contract
    the flip uses, so read and write can never disagree on which line rules."""
    return _match_relay_enabled(config_path).group("value") == "true"


def set_relay_enabled(config_path: Path, enabled: bool) -> bool:
    """Flip the ``relay_enabled:`` value in place, preserving every other byte.

    Returns:
        True when the file changed; False when it already held ``enabled``.
    """
    match = _match_relay_enabled(config_path)
    new_value = "true" if enabled else "false"
    if match.group("value") == new_value:
        return False
    content = config_path.read_text()
    replaced = (
        content[: match.start()]
        + match.group("prefix")
        + new_value
        + match.group("suffix")
        + content[match.end() :]
    )
    config_path.write_text(replaced)
    return True


_TRANSPORT_BLOCK_LINE = re.compile(r"^(?P<indent>[ \t]*)transport:[ \t]*(?:#.*)?$", re.MULTILINE)
_DAEMON_SECTION_LINE = re.compile(r"^daemon:[ \t]*(?:#.*)?$", re.MULTILINE)


def _seed_value() -> str:
    """The YAML boolean seeded for a missing key: the host's shipped default."""
    return "true" if relay_supported_by_host() else "false"


def _seed_yaml() -> str:
    """The exact YAML an operator must add by hand when seeding cannot place it."""
    return f"daemon:\n  transport:\n    relay_enabled: {_seed_value()}\n"


def _insert_after_line(content: str, line_match_end: int, insertion: str) -> str:
    """Insert ``insertion`` on its own line directly below the matched line."""
    newline_at = content.find("\n", line_match_end)
    if newline_at == -1:
        return content + "\n" + insertion
    return content[: newline_at + 1] + insertion + content[newline_at + 1 :]


def seed_relay_enabled_line(config_path: Path) -> bool:
    """Seed a missing ``relay_enabled:`` line (defect D3, canary run 4).

    A fresh client config carries no ``daemon.transport`` block at all, so
    the targeted flip used to refuse with "found 0" — safe but unhelpful for
    the documented client-side toggle. This inserts the key with the shipped
    default for this host (``true`` where a relay binary can run, else
    ``false``), comment-preservingly: under an existing
    ``transport:`` line when there is exactly one, else as a new
    ``transport:`` block directly under a top-level ``daemon:`` section.
    Anything more ambiguous refuses with the exact YAML to add by hand.

    Returns:
        True when the file was modified; False when the key already exists.
    """
    if not config_path.is_file():
        raise TransportToggleError(f"config file not found: {config_path}")
    content = config_path.read_text()
    if _RELAY_ENABLED_LINE.search(content):
        return False
    transport_matches = list(_TRANSPORT_BLOCK_LINE.finditer(content))
    if len(transport_matches) == 1:
        match = transport_matches[0]
        child_indent = match.group("indent") + "  "
        seeded = _insert_after_line(
            content, match.end(), f"{child_indent}relay_enabled: {_seed_value()}\n"
        )
    elif not transport_matches:
        daemon_match = _DAEMON_SECTION_LINE.search(content)
        if daemon_match is None:
            raise TransportToggleError(
                f"{config_path} has no daemon.transport.relay_enabled key and no "
                f"daemon: section to seed it under — add this to the config "
                f"first:\n{_seed_yaml()}"
            )
        seeded = _insert_after_line(
            content, daemon_match.end(), f"  transport:\n    relay_enabled: {_seed_value()}\n"
        )
    else:
        raise TransportToggleError(
            f"{config_path} contains {len(transport_matches)} 'transport:' lines — "
            f"cannot seed relay_enabled unambiguously; add this under "
            f"daemon.transport yourself:\n{_seed_yaml()}"
        )
    config_path.write_text(seeded)
    logger.info("seeded daemon.transport.relay_enabled: %s into %s", _seed_value(), config_path)
    return True


def state_file_path(project_root: Path) -> Path:
    return get_untracked_dir(project_root) / STATE_FILENAME


def read_last_toggle_state(project_root: Path) -> dict[str, Any] | None:
    """The persisted result of the last real toggle, or None."""
    path = state_file_path(project_root)
    if not path.is_file():
        return None
    try:
        loaded: object = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        # A corrupt/unreadable state file must not break `transport status`;
        # surface it and report the honest answer: no trustworthy record.
        log_and_continue(
            logger,
            exc,
            reason="a corrupt or unreadable toggle state file must not break `transport status`; it reports 'no trustworthy record' (None) and the WARNING names the file",
        )
        loaded = None
    return loaded if isinstance(loaded, dict) else None


def pending_marker_path(project_root: Path) -> Path:
    return get_untracked_dir(project_root) / PENDING_FILENAME


def read_pending_toggle(project_root: Path) -> dict[str, Any] | None:
    """The marker of a toggle that never reached a verified state, or None."""
    path = pending_marker_path(project_root)
    if not path.is_file():
        return None
    try:
        loaded: object = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable pending-toggle marker must not break `transport status`; it still reports that a toggle was left unfinished",
        )
        return {"action": "?", "timestamp": "?"}
    return loaded if isinstance(loaded, dict) else {"action": "?", "timestamp": "?"}


def pending_toggle_warning(pending: dict[str, Any]) -> str:
    """One-line description of an unfinished toggle, shared by status and SessionStart."""
    action = pending.get("action", "?")
    return (
        f"transport {action} started {pending.get('timestamp', '?')} never reached a "
        "verified state; config and hook scripts may be half-changed — rerun "
        f"`transport {action}` to converge and clear this"
    )


def _mark_toggle_pending(project_root: Path, action: str) -> None:
    path = pending_marker_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"action": action, "timestamp": datetime.datetime.now(datetime.UTC).isoformat()}
    path.write_text(json.dumps(record, indent=2) + "\n")


def _clear_toggle_pending(project_root: Path) -> None:
    pending_marker_path(project_root).unlink(missing_ok=True)


def _write_toggle_state(project_root: Path, outcome: ToggleOutcome) -> None:
    path = state_file_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = outcome.as_dict()
    record["timestamp"] = datetime.datetime.now(datetime.UTC).isoformat()
    path.write_text(json.dumps(record, indent=2) + "\n")


def _default_restart_fn(project_root: Path) -> Callable[[], int]:
    def restart() -> int:
        # SECURITY: fixed argv — this interpreter, this package's CLI, a
        # resolved project root. No shell, no user input.
        # Output goes to DEVNULL, never a pipe: the daemonised child inherits
        # this process's stdio, so a captured pipe would make run() wait for
        # the DAEMON's exit, not the CLI's (the daemon-smoke suite's own
        # hard-learned note). Only the exit code is consumed.
        try:
            result = subprocess.run(  # nosec B603 - fixed argv (this interpreter, this package's CLI, project root), no shell
                [
                    sys.executable,
                    "-m",
                    "claude_code_hooks_daemon.daemon.cli",
                    "--project-root",
                    str(project_root),
                    "restart",
                ],
                cwd=project_root,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_RESTART_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # A hung restart raises rather than returning a code — surface it
            # as a synthetic non-zero exit so the caller's return-value-driven
            # revert path still fires (a raised exception here must never
            # bypass the revert).
            logger.warning(
                "daemon restart timed out after %s seconds for %s",
                _RESTART_TIMEOUT_SECONDS,
                project_root,
            )
            return -1
        return result.returncode

    return restart


def _failure_lines(probes: list[ProbeResult]) -> list[str]:
    return [f"{probe.name}: {probe.detail}" for probe in probes if not probe.passed]


def ensure_relay_binary(project_root: Path) -> RelayProvision:
    """When enabling: make sure the relay binary actually exists (defect D2).

    ``relay_source`` was previously honoured only by the installer's Step 7b,
    so a client whose untracked/bin had no ``hooks-relay`` got guards that
    always fell through to legacy while the forwarder probes still passed —
    a "green" enable with no relay engaged. ``transport on`` is an explicit
    operator request for the relay rung, so an absent binary must either be
    provisioned (via the SAME routine the installer uses, per the configured
    ``relay_source``) or fail the toggle loudly.

    Returns:
        A :class:`RelayProvision`: empty when the binary was already present
        and executable, carrying a failure line when it could not be
        provisioned, and carrying the route and path when it was provisioned
        now — the toggle reports that as a change (Plan 00474 N525).
    """
    transport = load_transport_config(project_root)
    binary = resolve_relay_binary_path(project_root, transport)
    # Plan 00529: the same check the relay guard applies, so a file that is
    # present but cannot run is replaced rather than kept.
    defect = relay_binary_defect(binary)
    if defect is None:
        return RelayProvision()
    if transport.relay_source is None:
        return RelayProvision(
            failure=(
                f"relay-binary: {binary} is {defect} and daemon.transport.relay_source "
                "is null — set relay_source: build|download (or put a working relay "
                "binary at that path) before enabling the relay rung"
            )
        )
    # Self-install: the daemon checkout IS the project root; client install:
    # .claude/hooks-daemon/. Both are exactly the untracked dir's parent.
    daemon_dir = get_untracked_dir(project_root).parent
    result = deploy_relay_if_configured(
        daemon_dir, project_root, transport, version_tag=f"v{__version__}"
    )
    if not result.deployed:
        details = "; ".join(result.messages) or "no reason reported"
        return RelayProvision(
            failure=f"relay-binary: provisioning via relay_source={transport.relay_source} failed: {details}"
        )
    logger.info("relay binary provisioned via %s route at %s", result.route, binary)
    return RelayProvision(route=result.route, binary=str(binary))


def _converge_deployed_state(
    project_root: Path,
    hooks_dir: Path,
    *,
    action: str,
    enable: bool,
    restart: Callable[[], int],
    verify: Callable[[bool], list[ProbeResult]],
    provision: Callable[[], RelayProvision],
) -> ToggleOutcome:
    """The config already holds the requested value — establish that state
    rather than assuming it (Plan 00383).

    This used to return immediately on a config match, which made the report a
    claim about the config rather than about the transport: a project whose
    ``relay_enabled: false`` sat beside forwarders still carrying the relay hot
    path was told the relay was disabled, exit 0, while every hook still routed
    through it. Config and deployment diverge without anyone doing anything
    strange — an interrupted toggle, a hand-edited config, a checkout that
    moves one and not the other, an upgrade that redeploys forwarders.

    ``regenerate_deployed_hooks`` is both the detector and the repair: it
    writes a file only when the generated content differs, and returns the
    names it rewrote. So a converged project pays nothing here — no write, no
    restart, no probes — and that is what keeps this safe to do on every
    toggle rather than behind a flag.

    A relay binary provisioned here is a change even when no forwarder was
    rewritten (Plan 00474 N525): the guards already named the binary, so the
    relay rung engages from the next hook on. No restart is needed for that,
    but the rung is verified rather than assumed, and the outcome carries the
    route so the report can never call the repair "nothing to do".
    """
    provisioned = RelayProvision()
    if enable:
        # The regenerated hot path NAMES the relay binary, so provisioning has
        # to clear before anything is written: otherwise a reconcile deploys a
        # forwarder pointing at a binary that is not there, which is the exact
        # "green enable with no relay engaged" failure that made provisioning
        # a precondition of the flip path in the first place. Disabling never
        # references the binary, so it needs no such gate.
        provisioned = provision()
        if provisioned.failure is not None:
            outcome = ToggleOutcome(
                action=action, changed=False, verified=False, failures=[provisioned.failure]
            )
            _write_toggle_state(project_root, outcome)
            return outcome

    try:
        rewritten = regenerate_deployed_hooks(project_root, hooks_dir)
    except Exception as exc:
        logger.warning("transport %s could not read the deployed forwarders: %s", action, exc)
        outcome = ToggleOutcome(
            action=action,
            changed=False,
            verified=False,
            failures=[f"{type(exc).__name__}: {exc}"],
            provisioned_route=provisioned.route,
            provisioned_binary=provisioned.binary,
        )
        _write_toggle_state(project_root, outcome)
        return outcome

    if not rewritten and provisioned.route is None:
        # Config and deployment agree: any marker left by an interrupted or
        # unverified toggle describes a state that no longer exists.
        _clear_toggle_pending(project_root)
        return ToggleOutcome(action=action, changed=False, verified=None)

    failures: list[str] = []
    try:
        # Rewritten forwarders need the daemon restarted before they are
        # probed; a provisioned binary alone does not.
        restart_rc = restart() if rewritten else 0
        if restart_rc != 0:
            failures.append(f"daemon-restart: exit code {restart_rc}")
        else:
            failures.extend(_failure_lines(verify(enable)))
    except Exception as exc:
        logger.warning("transport %s reconcile raised before verification: %s", action, exc)
        failures.append(f"{type(exc).__name__}: {exc}")

    # Deliberately NO auto-revert. The flip path reverts to the config state it
    # moved away from; here the config never moved, so the only state to
    # restore is the drift just repaired — reverting would reinstate the very
    # defect this path exists to fix. A failure is reported and the repaired
    # forwarders are left in place.
    outcome = ToggleOutcome(
        action=action,
        changed=False,
        verified=not failures,
        failures=failures,
        reconciled=bool(rewritten),
        provisioned_route=provisioned.route,
        provisioned_binary=provisioned.binary,
    )
    _write_toggle_state(project_root, outcome)
    if not failures:
        _clear_toggle_pending(project_root)
    return outcome


def run_toggle(
    project_root: Path,
    *,
    enable: bool,
    restart_fn: Callable[[], int] | None = None,
    verify_fn: Callable[[bool], list[ProbeResult]] | None = None,
    provision_fn: Callable[[], RelayProvision] | None = None,
) -> ToggleOutcome:
    """Toggle the relay transport, verified, with auto-revert on failure.

    Args:
        project_root: The project whose transport is being toggled.
        enable: Target ``relay_enabled`` value.
        restart_fn: Daemon restart, returning its exit code. Injectable for
            tests; defaults to this package's own ``restart`` CLI as a
            subprocess against ``project_root``.
        verify_fn: Verification pass for an expected relay state, returning
            probe results. Defaults to :func:`transport_verify.run_probes`.
        provision_fn: Relay-binary provisioning check run only when ENABLING,
            returning a :class:`RelayProvision`. Defaults to
            :func:`ensure_relay_binary`.

    Returns:
        The outcome; ``succeeded`` is False whenever verification failed —
        even when the auto-revert restored and re-verified the prior state.
    """
    # Defect D3: a fresh client config has no relay_enabled: line at all —
    # seed the documented default instead of refusing.
    seeded = seed_relay_enabled_line(_config_path(project_root))
    outcome = _toggle(
        project_root,
        enable=enable,
        restart_fn=restart_fn,
        verify_fn=verify_fn,
        provision_fn=provision_fn,
    )
    return replace(outcome, seeded=seeded)


def _toggle(
    project_root: Path,
    *,
    enable: bool,
    restart_fn: Callable[[], int] | None,
    verify_fn: Callable[[bool], list[ProbeResult]] | None,
    provision_fn: Callable[[], RelayProvision] | None,
) -> ToggleOutcome:
    """:func:`run_toggle` on a config that holds the ``relay_enabled`` line."""
    config_path = _config_path(project_root)
    hooks_dir = project_root / ".claude" / "hooks"
    action = "on" if enable else "off"
    restart = restart_fn if restart_fn is not None else _default_restart_fn(project_root)
    verify = (
        verify_fn
        if verify_fn is not None
        else lambda expect_relay: run_probes(project_root, hooks_dir, expect_relay=expect_relay)
    )

    provision = (
        provision_fn if provision_fn is not None else lambda: ensure_relay_binary(project_root)
    )

    current = read_relay_enabled(config_path)
    if current == enable:
        return _converge_deployed_state(
            project_root,
            hooks_dir,
            action=action,
            enable=enable,
            restart=restart,
            verify=verify,
            provision=provision,
        )

    provisioned = RelayProvision()
    if enable:
        # Defect D2: provisioning runs BEFORE anything is flipped, so a
        # build/download failure leaves the project completely untouched —
        # there is nothing to revert, and the failure is still reported
        # loudly with exit-code semantics identical to a probe failure.
        provisioned = provision()
        if provisioned.failure is not None:
            outcome = ToggleOutcome(
                action=action,
                changed=False,
                verified=False,
                failures=[provisioned.failure],
            )
            _write_toggle_state(project_root, outcome)
            return outcome

    failures: list[str] = []
    _mark_toggle_pending(project_root, action)
    try:
        set_relay_enabled(config_path, enable)
        regenerate_deployed_hooks(project_root, hooks_dir)
        restart_rc = restart()
        if restart_rc != 0:
            failures.append(f"daemon-restart: exit code {restart_rc}")
        else:
            failures.extend(_failure_lines(verify(enable)))
    except Exception as exc:
        # An exception here (a hung restart's subprocess.TimeoutExpired, an
        # unreadable-file OSError from regenerate, ...) must fall through to
        # the SAME revert path as a return-value failure — never propagate
        # and skip the revert. Reported explicitly, never swallowed.
        logger.warning("transport %s raised before verification completed: %s", action, exc)
        failures.append(f"{type(exc).__name__}: {exc}")

    if not failures:
        outcome = ToggleOutcome(
            action=action,
            changed=True,
            verified=True,
            provisioned_route=provisioned.route,
            provisioned_binary=provisioned.binary,
        )
        _write_toggle_state(project_root, outcome)
        _clear_toggle_pending(project_root)
        return outcome

    if not enable:
        # Relay-off is the safe, fallback-tolerant state (a missing relay falls
        # back to the bash path), and it needs no live daemon to be correct.
        # Reverting a failed off to ON would strand the project on the very
        # transport that could not start, so the off stays applied and the
        # failure is reported loudly. The pending marker stays: the result
        # was never verified.
        logger.warning("transport off could not be verified; relay stays off: %s", failures)
        outcome = ToggleOutcome(
            action=action,
            changed=True,
            verified=False,
            failures=failures,
        )
        _write_toggle_state(project_root, outcome)
        return outcome

    # AUTO-REVERT: restore the previous state end-to-end and re-verify it
    # with the same probes — a toggle must never strand a session on a
    # broken transport. Also exception-safe, for the same reason as above.
    revert_verified: bool | None
    try:
        set_relay_enabled(config_path, current)
        regenerate_deployed_hooks(project_root, hooks_dir)
        revert_restart_rc = restart()
        if revert_restart_rc != 0:
            revert_verified = False
            failures.append(f"revert daemon-restart: exit code {revert_restart_rc}")
        else:
            revert_failures = _failure_lines(verify(current))
            revert_verified = not revert_failures
            failures.extend(f"revert {line}" for line in revert_failures)
    except Exception as exc:
        logger.warning("transport %s revert raised an exception: %s", action, exc)
        revert_verified = False
        failures.append(f"revert {type(exc).__name__}: {exc}")

    outcome = ToggleOutcome(
        action=action,
        changed=True,
        verified=False,
        failures=failures,
        reverted=True,
        revert_verified=revert_verified,
        provisioned_route=provisioned.route,
        provisioned_binary=provisioned.binary,
    )
    _write_toggle_state(project_root, outcome)
    if revert_verified:
        _clear_toggle_pending(project_root)
    return outcome


def _relay_binary_facts(project_root: Path, relay_binary_override: str | None) -> dict[str, Any]:
    binary = (
        Path(relay_binary_override)
        if relay_binary_override
        else get_untracked_dir(project_root) / "bin" / "hooks-relay"
    )
    present = binary.is_file()
    sha256 = ""
    if present:
        try:
            sha256 = hashlib.sha256(binary.read_bytes()).hexdigest()
        except OSError as exc:
            # Status must still render when the binary is unreadable; say so
            # rather than silently reporting "no digest".
            log_and_continue(
                logger,
                exc,
                reason=f"an unreadable relay binary {binary} is reported with an empty digest; the transport status must still render and says it is present",
            )
            sha256 = ""
    return {
        "path": str(binary),
        "present": present,
        "executable": present and os.access(binary, os.X_OK),
        "sha256": sha256,
    }


def status_snapshot(project_root: Path) -> dict[str, Any]:
    """The facts ``transport status`` reports, as one JSON-able snapshot."""
    from claude_code_hooks_daemon.install.forwarder_generator import load_transport_config

    transport = load_transport_config(project_root)
    binary_facts = _relay_binary_facts(project_root, transport.relay_binary)

    if transport.relay_enabled and binary_facts["executable"]:
        rung = "relay"
    elif transport.nc_enabled:
        rung = "nc"
    else:
        rung = "bash+python3"

    events_dir = resolve_events_dir(project_root)
    listener_count = 0
    if events_dir.is_dir():
        listener_count = sum(1 for path in events_dir.glob("*.sock") if path.is_socket())

    return {
        "relay_enabled": transport.relay_enabled,
        "nc_enabled": transport.nc_enabled,
        "rung": rung,
        "events_dir": str(events_dir),
        "listener_count": listener_count,
        "relay_binary": binary_facts,
        "last_toggle": read_last_toggle_state(project_root),
        "pending_toggle": read_pending_toggle(project_root),
    }


def render_status(snapshot: dict[str, Any]) -> str:
    """Human-readable ``transport status`` table."""
    binary = snapshot["relay_binary"]
    digest = binary["sha256"][:12] if binary["sha256"] else "n/a"
    last = snapshot["last_toggle"]
    if last is None:
        last_line = "never toggled via this command"
    else:
        verdict = "verified" if last.get("verified") else "FAILED"
        reverted = " (auto-reverted)" if last.get("reverted") else ""
        last_line = (
            f"{last.get('timestamp', '?')} transport {last.get('action', '?')}: {verdict}{reverted}"
        )
    rows = [
        ("relay_enabled", str(snapshot["relay_enabled"])),
        ("nc_enabled", str(snapshot["nc_enabled"])),
        ("Active rung", str(snapshot["rung"])),
        ("Per-event listeners", str(snapshot["listener_count"])),
        ("Events dir", str(snapshot["events_dir"])),
        ("Relay binary", binary["path"]),
        ("Relay binary present", str(binary["present"])),
        ("Relay binary executable", str(binary["executable"])),
        ("Relay binary sha256", digest),
        ("Last toggle", last_line),
    ]
    pending = snapshot.get("pending_toggle")
    if pending is not None:
        rows.append(("WARNING", pending_toggle_warning(pending)))
    width = max(len(label) for label, _ in rows)
    return "\n".join(f"{label:<{width}} : {value}" for label, value in rows)
