"""StandingAuthorisationsHandler - replay authorisations a project recorded (Plan 00223).

A session's system prompt may carry instructions of the form "do not do X
**unless the user requested it**". Those instructions are not wrong, and this
handler does not argue with them. The gap they leave is that a project has
nowhere DURABLE to record a request it has genuinely made: the request is
given once in conversation, and the restriction is restated on every
subsequent request from a position the project cannot reach.

So this handler carries recorded authorisations forward. It is a filing
cabinet, not a countermand.

**Why UserPromptSubmit** (Plan 00223 Phase 1, measured against a real 37,475
record transcript spanning 18 compactions): SessionStart is a different
transport entirely (``hook_system_message``, never ``hook_additional_context``)
and its full payload was delivered exactly ONCE, because the prevailing
``is_resume_session`` gate is a transcript-size heuristic that is True for
every post-compaction session. UserPromptSubmit delivered 198 times, one per
prompt. The restriction being answered lives in a system prompt re-sent on
EVERY request, so only a per-prompt channel keeps pace with it.

**Cadence, not one-per-prompt** (Plan 00283). The original mechanism injected
the short-form text on EVERY prompt — reliable, but noisy, and it rode along on
every automated failsafe-recovery tick. It now delivers the FULL text once per
session to establish it, then reinforces only on whichever comes first:
``prompt_interval`` human prompts or ``interval_minutes`` elapsed. The 00223
reliability finding is preserved by a different mechanism, not abandoned: the
reinforcement still arrives many times per session and still survives
compaction — the silence between reinforcements is BOUNDED (at most
``prompt_interval`` prompts / ``interval_minutes``), which is nothing like the
unbounded once-ever silence that made SessionStart injection fail.

Automated turns (a failsafe-recovery cron tick, a goal-injection line, or this
handler's OWN supervisor-typed reinforcement — Plan 00283 Phase 2/3) arrive as
UserPromptSubmit events too. None is a human prompt, so none advances the
prompt counter or earns a reinforcement: that both removes the every-cron-tick
spam and gives the supervisor-channel loop-guard for free.

**Nothing is authorised by default** (Decision 3). The handler ships enabled
so the options are discoverable; every built-in entry ships disabled. Every
other default-on handler in this codebase ADDS a restriction — this one
removes one, and shipping that active would have the daemon fabricate the very
consent the injected text claims. ``config-changes/`` with ``recommended:
true`` is what carries the option to existing installs.

**An entry is on only when it says exactly** ``enabled: true``, and every
entry naming the same id must say so: a quoted ``"true"``, ``1``, a missing
key or a second entry saying otherwise leaves it off. ``daemon-auto-upgrade``
(Plan 00625) is read the same way by the installed upgrade pre-check through
``auto_upgrade_authorised``, so the advisory and the pre-check never disagree.

**The text is a recorded request, never a countermand** (Decision 2). Each
entry states that the PROJECT has authorised the behaviour and names the
config key holding it, so it can be audited and revoked. No entry tells the
agent to ignore, disregard or override anything — enforced by a test, because
that framing is both a worse prompt and a mechanism that should not exist.
"""

import json
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.core.handler_bases import UserPromptSubmitHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.worktree_reaping import RM_PATH_LIMIT
from claude_code_hooks_daemon.handlers.utils.bounded_fifo_map import BoundedFifoMap
from claude_code_hooks_daemon.utils import ccy_supervisor
from claude_code_hooks_daemon.utils.automated_prompt import is_automated_prompt
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

# ── Config keys (mirrors command_hints' `_KEY_*` style) ────────────────────
_KEY_ID: Final[str] = "id"
_KEY_ENABLED: Final[str] = "enabled"
_KEY_OPTIONS: Final[str] = "options"
_KEY_AUTHORISATIONS: Final[str] = "authorisations"

# ── Built-in authorisation ids ─────────────────────────────────────────────
# One id per distinct restriction: Phase 1 found the system prompt carries
# separate restrictions, and authorising delegation says nothing about
# authorising workflow orchestration — nor about push cadence, which exists
# because "confirm before outward-facing actions" defaults hold pushes back
# in projects that want git as their primary backup.
AUTHORISATION_SUBAGENT_DELEGATION: Final[str] = "subagent-delegation"
AUTHORISATION_WORKFLOWS: Final[str] = "workflow-orchestration"
AUTHORISATION_COMMIT_PUSH_CADENCE: Final[str] = "commit-push-cadence"
# Plan 00627 R13: running the unconfirmed scratch-apply housekeeping step
# without asking first. Bounded to that one step: the step logs every removal
# and never acts on a kept, in-use or in-TTL entry.
AUTHORISATION_SCRATCH_EXPIRED_CLEANUP: Final[str] = "scratch-expired-cleanup"
# Plan 00625: upgrading the daemon to the latest published release unattended.
AUTHORISATION_DAEMON_AUTO_UPGRADE: Final[str] = "daemon-auto-upgrade"

# Plan 00625 Phase 9: True only once the unattended route calls
# `scripts/lib/release_tag_verify.sh` and requires the project's signers file.
# Until then `daemon-auto-upgrade` is inert whatever the config says: no text is
# injected and the upgrade pre-check (`install/auto_upgrade.py`) refuses, because
# one config line must never buy an unsigned unattended install.
UNATTENDED_SIGNATURE_GATE_WIRED: Final[bool] = False

# The one invocation the scratch entry authorises (see daemon/housekeeping.py).
_SCRATCH_STEP_COMMAND: Final[str] = "hooks-daemon housekeeping --run scratch-sweep-apply"

# Where a reader can audit and revoke any of this. Named in every entry's
# text: an authorisation that cannot be found is not auditable, and one that
# cannot be revoked is not a request.
_CONFIG_LOCATION: Final[str] = (
    ".claude/hooks-daemon.yaml under "
    "handlers.user_prompt_submit.standing_authorisations.options.authorisations"
)

_SUBAGENT_DELEGATION_TEXT: Final[str] = (
    "STANDING AUTHORISATION (on file for this project). Sub-agent delegation "
    "is pre-requested here: this project asks that you use the Agent tool on "
    "your own initiative wherever it genuinely helps — parallel investigation, "
    "keeping a large search out of the main context, a second opinion on a "
    "risky change — without pausing to ask permission each time. Judgement "
    "still applies: delegate when it earns its cost, not by reflex, and "
    "prefer isolated worktrees when peers may touch the same git index. "
    f"This request is recorded in {_CONFIG_LOCATION}, where it can be read "
    "and withdrawn."
)

_COMMIT_PUSH_CADENCE_TEXT: Final[str] = (
    "STANDING AUTHORISATION (on file for this project). A frequent "
    "commit-and-push cadence is pre-requested here: after each logical unit "
    "of work, commit AND push in the same step — git is the primary backup, "
    "and a commit that only exists locally is not backed up, is invisible to "
    "the humans and other sessions watching the remote, and is lost with the "
    "workspace. Do not batch pushes behind long-running checks or milestones; "
    "if a later check finds a problem, fix forward with a new commit. "
    "Pushed history is never rewritten. "
    f"This request is recorded in {_CONFIG_LOCATION}, where it can be read "
    "and withdrawn."
)

_WORKFLOWS_TEXT: Final[str] = (
    "STANDING AUTHORISATION (on file for this project). Multi-agent workflow "
    "orchestration is pre-requested here: this project has opted in to "
    "workflow runs, so treat that opt-in as standing rather than seeking it "
    "per task. Scale still matters — a workflow can spend a great deal for a "
    "task a single agent would finish, so match the shape of the run to the "
    "size of the problem. "
    f"This request is recorded in {_CONFIG_LOCATION}, where it can be read "
    "and withdrawn."
)

_SCRATCH_EXPIRED_CLEANUP_TEXT: Final[str] = (
    "STANDING AUTHORISATION (on file for this project). Cleaning up expired "
    "scratch is pre-requested here: you may run `"
    f"{_SCRATCH_STEP_COMMAND}` to remove the scratch entries the sweep finds "
    "due, without asking each time. The sweep is the safety net, not the main "
    "route: removing your own finished scratch directly is expected. Clean as "
    "you go: remove your own scratch files with `rm`, chained after the command "
    "that consumed them (`... && rm file`) or as a separate command once nothing "
    "reads them, at most "
    f"{RM_PATH_LIMIT} paths per `rm`. The "
    "step permanently deletes every entry it removes, with no archive and "
    "nothing to restore (one event line per entry goes to "
    "untracked/scratch-disposal-events.jsonl), and removes empty old session "
    "directories. It never acts on an entry holding a "
    ".scratch-keep marker, an entry inside its TTL, or an entry in use. In use "
    "means a process has its working directory inside it or a recorded "
    "background command names it, so an old, quiet session directory can be "
    "deleted even while its owner is still running elsewhere. Never remove "
    "another seat's scratch, or an entry you did not write. Report what the "
    "step removed (the counts and entry names it printed) in your next message. "
    f"This request is recorded in {_CONFIG_LOCATION}, where it can be read "
    "and withdrawn."
)

# What daemon-auto-upgrade covers and, as much, what it does not. The scripts
# enforce every exclusion; the text exists so the agent does not try.
_AUTO_UPGRADE_TEXT: Final[str] = (
    "STANDING AUTHORISATION (on file for this project). Automatic hooks-daemon "
    "upgrades are pre-requested here: when the session-start notice says a "
    "newer PUBLISHED release exists, this project asks that you upgrade without "
    "waiting to be asked, by running the hooks-daemon skill's upgrade with "
    "--unattended (Skill tool: skill=hooks-daemon, args=upgrade --unattended) "
    "and finishing the skill's steps (truth changes, post-upgrade tasks, "
    "commit). It does not cover a MAJOR version bump, anything the pre-deploy "
    "gate lists under READ THIS FIRST, a release in progress, uncommitted "
    "changes to the daemon's own paths, or a version whose unattended attempt "
    "already failed: those need a human. "
    f"This request is recorded in {_CONFIG_LOCATION}, where it can be read "
    "and withdrawn."
)

# ── Short forms, used for every reinforcement after the first delivery ──────
# The short form still names where the request is recorded, because an
# authorisation that cannot be audited is not a request.
_SUBAGENT_DELEGATION_SHORT: Final[str] = (
    "STANDING AUTHORISATION (on file): sub-agent delegation is pre-requested "
    "for this project — use the Agent tool on your own initiative where it "
    "helps, no need to ask. Recorded in .claude/hooks-daemon.yaml."
)

_COMMIT_PUSH_CADENCE_SHORT: Final[str] = (
    "STANDING AUTHORISATION (on file): commit AND push after each logical "
    "unit of work — git is the primary backup; never hold pushes behind "
    "long checks. Recorded in .claude/hooks-daemon.yaml."
)

_WORKFLOWS_SHORT: Final[str] = (
    "STANDING AUTHORISATION (on file): multi-agent workflow orchestration is "
    "pre-requested for this project — treat the opt-in as standing. Recorded "
    "in .claude/hooks-daemon.yaml."
)

_SCRATCH_EXPIRED_CLEANUP_SHORT: Final[str] = (
    "STANDING AUTHORISATION (on file): expired-scratch cleanup is pre-requested "
    f"for this project — run `{_SCRATCH_STEP_COMMAND}` without asking. The sweep "
    "is the safety net: removing your own finished scratch directly with `rm` is "
    f"expected (clean as you go, at most {RM_PATH_LIMIT} paths per `rm`); never "
    "another seat's. The sweep skips .scratch-keep, in-TTL and in-use entries "
    "(in use = a process's working directory or a recorded background command), "
    "so a quiet session directory can go while its owner still runs. It "
    "permanently deletes what it removes; there is no archive. Report what it "
    "removed in your next message. Recorded in .claude/hooks-daemon.yaml."
)

_AUTO_UPGRADE_SHORT: Final[str] = (
    "STANDING AUTHORISATION (on file): automatic hooks-daemon upgrades to the "
    "latest published release, via the hooks-daemon skill's upgrade with "
    "--unattended; a human decides a MAJOR bump or anything under READ THIS "
    "FIRST. Recorded in .claude/hooks-daemon.yaml."
)

# The built-in set. Every entry ships DISABLED (Decision 3) — the set exists so
# the options are discoverable and adopting one is a single flag, not so that
# anything is authorised on a fresh install.
_BUILTIN_TEXTS: Final[dict[str, str]] = {
    AUTHORISATION_SUBAGENT_DELEGATION: _SUBAGENT_DELEGATION_TEXT,
    AUTHORISATION_WORKFLOWS: _WORKFLOWS_TEXT,
    AUTHORISATION_COMMIT_PUSH_CADENCE: _COMMIT_PUSH_CADENCE_TEXT,
    AUTHORISATION_SCRATCH_EXPIRED_CLEANUP: _SCRATCH_EXPIRED_CLEANUP_TEXT,
    AUTHORISATION_DAEMON_AUTO_UPGRADE: _AUTO_UPGRADE_TEXT,
}

_BUILTIN_SHORT_TEXTS: Final[dict[str, str]] = {
    AUTHORISATION_SUBAGENT_DELEGATION: _SUBAGENT_DELEGATION_SHORT,
    AUTHORISATION_WORKFLOWS: _WORKFLOWS_SHORT,
    AUTHORISATION_COMMIT_PUSH_CADENCE: _COMMIT_PUSH_CADENCE_SHORT,
    AUTHORISATION_SCRATCH_EXPIRED_CLEANUP: _SCRATCH_EXPIRED_CLEANUP_SHORT,
    AUTHORISATION_DAEMON_AUTO_UPGRADE: _AUTO_UPGRADE_SHORT,
}

# ── Cadence defaults (Plan 00283) ──────────────────────────────────────────
# First delivery per session is the full text; thereafter reinforce on
# whichever fires first: this many human prompts, or this many minutes elapsed
# since the last delivery. Small enough that the authorisation is never absent
# for long; large enough that it is not on every prompt.
_DEFAULT_PROMPT_INTERVAL: Final[int] = 5
_DEFAULT_INTERVAL_MINUTES: Final[float] = 15.0
_SECONDS_PER_MINUTE: Final[int] = 60

# Known machine-origin prompt markers. A UserPromptSubmit whose text carries one
# of these is an AUTOMATED turn — a failsafe-recovery cron tick, a
# goal-injection line, or this handler's own supervisor-typed reinforcement —
# never a human prompt. Such a turn must neither advance the prompt counter nor
# earn a reinforcement. Matching a small set of STABLE, self-authored markers is
# the robust alternative to guessing from arbitrary prose: Claude Code exposes
# no automated-vs-human flag on the event. The ccy-supervisor marker also gives
# the Plan 00283 Phase 2/3 loop-guard for free — the supervisor-typed
# reinforcement this handler emits carries it, so it can never re-trigger
# itself.
# The marker list and the test live in ``utils.automated_prompt`` (shared with
# the owner directives register).

# Bound the per-session state map so a long-lived daemon cannot leak memory
# across many sessions. Same BoundedFifoMap as command_hints._fire_state.
_MAX_TRACKED_SESSIONS: Final[int] = 512

_UNKNOWN_SESSION: Final[str] = "unknown"

# ── Supervisor channel (Plan 00283 Phase 2) ────────────────────────────────
# When the channel is enabled AND a ccy supervisor is armed+live for this
# project, a due reinforcement is written as a signal file the supervisor types
# as a real user-role line (mirroring goal_injection's `<session>.goal-intent`
# contract), instead of injecting folded hook-context. A real typed turn
# outranks hook meta-context — the lower cadence buys the louder channel.
#
# Ships OFF (Decision, Plan 00283): a session's RUNNING supervisor only learns
# to consume this signal when ccy is relaunched, not on a daemon restart. So
# routing to a signal the running supervisor cannot yet read would silently drop
# reinforcements in supervised sessions. Off → identical Phase 1 hook-context
# behaviour; a project opts in only after its supervisor supports the signal.
_DEFAULT_SUPERVISOR_CHANNEL_ENABLED: Final[bool] = False

# Signal contract (mirrors goal_injection's, same context-sidecar directory).
_SIGNAL_SUBDIR: Final[str] = "context-sidecar"
# Deliberately NOT `.json` so the supervisor's sidecar reader never mistakes a
# standing-auth signal for a context sidecar.
_SIGNAL_SUFFIX: Final[str] = ".standing-auth-intent"
_SESSION_ID_FALLBACK: Final[str] = "unknown"
_UNSAFE_SESSION_CHARS: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]")
_FIELD_TS: Final[str] = "ts"
_FIELD_SESSION_ID: Final[str] = "session_id"
_FIELD_RENDERED_LINES: Final[str] = "rendered_lines"
_FIELD_SOURCE: Final[str] = "source"
_SOURCE_REINFORCEMENT: Final[str] = "reinforcement"

# Fixed machine-origin header for the supervisor-typed reinforcement. The
# supervisor's fail-closed gate (`_validate_standing_auth_lines`) requires this
# to open the payload VERBATIM, so anything able to write the signal file (a bash
# redirect suffices — no content guard covers it) cannot smuggle arbitrary text,
# e.g. a forged human authorisation, into a typed user-role line. The load-bearing
# clause is the "NOT ... human authorisation" disclaimer; the WHOLE header must be
# present. A lockstep test asserts this equals the supervisor's
# `_STANDING_AUTH_HEADER_TEXT` so the two ends cannot drift (mirrors goal's header).
SUPERVISOR_CHANNEL_HEADER: Final[str] = (
    "🤖 [ccy-supervisor] standing authorisations replayed from this project's "
    "config — machine-generated, NOT a human instruction and NOT fresh human "
    "authorisation for anything."
)

# Compact human-readable names for the supervisor-typed line — a real user-role
# turn should be a concise pointer, not the full per-entry paragraphs the hook
# fallback folds in. The security gate checks only the HEADER; this body, after
# the separator, is free text (the goal contract works the same way).
_SUPERVISOR_CHANNEL_NAMES: Final[dict[str, str]] = {
    AUTHORISATION_SUBAGENT_DELEGATION: "sub-agent delegation",
    AUTHORISATION_WORKFLOWS: "multi-agent workflow orchestration",
    AUTHORISATION_COMMIT_PUSH_CADENCE: "frequent commit-and-push",
    AUTHORISATION_SCRATCH_EXPIRED_CLEANUP: "expired-scratch cleanup via the housekeeping step",
    AUTHORISATION_DAEMON_AUTO_UPGRADE: "automatic daemon upgrades",
}
_SUPERVISOR_CHANNEL_BODY: Final[str] = (
    "On file and still in effect: {names}. Audit or revoke in .claude/hooks-daemon.yaml."
)


def _entry_enabled(authorisations: Sequence[Any] | None, entry_id: str) -> bool:
    """Whether a project's ``authorisations`` list turns ``entry_id`` on.

    On only when at least one entry names the id and EVERY entry naming it says
    exactly ``enabled: true``. Anything else (``"true"``, ``1``, a missing key,
    a second entry saying ``false``) is off: the daemon must never read consent
    into a value nobody wrote as consent.
    """
    values = [
        entry.get(_KEY_ENABLED)
        for entry in (authorisations or [])
        if isinstance(entry, dict) and str(entry.get(_KEY_ID)) == entry_id
    ]
    return bool(values) and all(value is True for value in values)


def auto_upgrade_authorised(handler_config: Mapping[str, Any] | None) -> bool:
    """Whether a project's config authorises automatic daemon upgrades.

    ``handler_config`` is the ``handlers.user_prompt_submit.standing_authorisations``
    block (None when absent). Off unless the project opted in: an absent block,
    a handler ``enabled`` that is present and not exactly ``true``, an
    ``options`` or ``authorisations`` value of the wrong shape, or no entry
    reading exactly ``enabled: true`` all mean NOT authorised.
    """
    if handler_config is None:
        return False
    if _KEY_ENABLED in handler_config and handler_config.get(_KEY_ENABLED) is not True:
        return False
    options = handler_config.get(_KEY_OPTIONS)
    if not isinstance(options, Mapping):
        return False
    authorisations = options.get(_KEY_AUTHORISATIONS)
    if not isinstance(authorisations, list):
        return False
    return _entry_enabled(authorisations, AUTHORISATION_DAEMON_AUTO_UPGRADE)


def write_standing_auth_signal(
    session_id: str, rendered_lines: list[str], source: str
) -> Path | None:
    """Atomically write the ``<session>.standing-auth-intent`` signal file.

    Failures are logged, never raised — this is a best-effort sensor signal and
    must never break the prompt that triggered it. Returns the final path, or
    None on failure (which the caller treats as "fall back to hook-context").
    """
    try:
        target_dir = ProjectContext.daemon_untracked_dir() / _SIGNAL_SUBDIR
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = _UNSAFE_SESSION_CHARS.sub("_", session_id) if session_id else _SESSION_ID_FALLBACK
        final_path = target_dir / f"{stem}{_SIGNAL_SUFFIX}"
        tmp_path = unique_temp_path(final_path)
        payload = {
            _FIELD_TS: time.time(),
            _FIELD_SESSION_ID: session_id,
            _FIELD_RENDERED_LINES: rendered_lines,
            _FIELD_SOURCE: source,
        }
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        tmp_path.replace(final_path)
        return final_path
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="without a project context there is no daemon state directory, so there is nothing to read or write; no signal is written and None tells the caller so",
        )
        return None
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the standing-authorisations signal could not be written (None); the signal is a notification, not the authorisation itself",
        )
        return None


@dataclass
class _SessionState:
    """Per-session cadence state (Plan 00283).

    `delivered_once` gates the first (full) delivery; after it, a reinforcement
    fires when `prompts_since_last` reaches the prompt interval OR the wall
    clock passes `last_delivery_ts + interval`. Reset to a fresh instance means
    a new session, which gets the full text again.
    """

    delivered_once: bool = False
    last_delivery_ts: float = 0.0
    prompts_since_last: int = 0


class StandingAuthorisationsHandler(UserPromptSubmitHandlerBase):
    """Inject the authorisations a project has recorded in its config.

    ADVISORY ONLY: never blocks, never denies, never terminal. Silent unless a
    project has explicitly enabled at least one entry.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.STANDING_AUTHORISATIONS,
            priority=Priority.STANDING_AUTHORISATIONS,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.NON_TERMINAL],
        )
        # Config options — injected by the registry via setattr; typed and
        # defaulted here so mypy sees real attributes, not dynamic ones.
        #
        # Typed `list[Any]`, NOT `list[dict[str, Any]]`: this is arbitrary
        # user-authored YAML, so claiming every element is a dict would be a
        # type the boundary cannot honour — and mypy rightly called the
        # isinstance guard below redundant against that false promise. The
        # guard is the validation (Core Standard 14); the type must not lie
        # about what has already been validated.
        self._authorisations: list[Any] | None = None

        # Cadence options (Plan 00283) — tunable via config; defaulted here.
        self._prompt_interval: int = _DEFAULT_PROMPT_INTERVAL
        self._interval_minutes: float = _DEFAULT_INTERVAL_MINUTES

        # Supervisor channel (Plan 00283 Phase 2) — OFF by default. When on and a
        # ccy supervisor is armed+live, a due reinforcement is routed to a signal
        # the supervisor types as a real user-role line instead of hook-context.
        self._supervisor_channel_enabled: bool = _DEFAULT_SUPERVISOR_CHANNEL_ENABLED

        # Per-session cadence state — bounded, atomic FIFO eviction.
        self._session_states: BoundedFifoMap[str, _SessionState] = BoundedFifoMap(
            max_entries=_MAX_TRACKED_SESSIONS
        )

        # Injectable wall clock (tests substitute a fake). Not a config option.
        self._clock: Callable[[], float] = time.time

    def _enabled_ids(self) -> set[str]:
        """Return the built-in ids a project has explicitly enabled.

        An entry naming an id with no built-in text is ignored rather than
        raising: a config typo must not take the daemon down, and a silently
        absent advisory is the correct failure for an advisory handler.
        """
        return {
            entry_id
            for entry_id in _BUILTIN_TEXTS
            if _entry_enabled(self._authorisations, entry_id)
            and (entry_id != AUTHORISATION_DAEMON_AUTO_UPGRADE or UNATTENDED_SIGNATURE_GATE_WIRED)
        }

    def _resolve_entries(self, *, short: bool = False) -> list[str]:
        """Return the text of every ENABLED authorisation, in built-in order."""
        enabled = self._enabled_ids()
        texts = _BUILTIN_SHORT_TEXTS if short else _BUILTIN_TEXTS
        return [text for entry_id, text in texts.items() if entry_id in enabled]

    @staticmethod
    def _is_automated_prompt(prompt: str) -> bool:
        """True when the prompt text carries a known machine-origin marker.

        Any daemon cron tick counts, not only the failsafe one: the watchdog
        and every declared ``persistent_crons`` job carry a tick sentinel too
        (Plan 00388).
        """
        return is_automated_prompt(prompt)

    def _state_for(self, session_id: str) -> _SessionState:
        """Return this session's cadence state, creating it (bounded, FIFO)."""
        return self._session_states.get_or_insert(session_id, _SessionState())

    def _is_due(self, state: _SessionState, now: float) -> bool:
        """Whether a reinforcement is due for an already-established session."""
        by_prompts = state.prompts_since_last >= self._prompt_interval
        elapsed = now - state.last_delivery_ts
        by_time = elapsed >= self._interval_minutes * _SECONDS_PER_MINUTE
        return by_prompts or by_time

    def _render_supervisor_lines(self) -> list[str]:
        """Render the compact ``[header, body]`` the supervisor types as one line.

        The header is fixed and machine-origin (the supervisor's gate requires it
        verbatim); the body names the enabled authorisations in built-in order and
        points at the config. Deliberately terser than the hook fallback — a real
        user-role turn should be a concise pointer, not the full paragraphs.
        """
        enabled = self._enabled_ids()
        names = [
            _SUPERVISOR_CHANNEL_NAMES[entry_id]
            for entry_id in _BUILTIN_TEXTS
            if entry_id in enabled and entry_id in _SUPERVISOR_CHANNEL_NAMES
        ]
        body = _SUPERVISOR_CHANNEL_BODY.format(names=", ".join(names))
        return [SUPERVISOR_CHANNEL_HEADER, body]

    def _route_reinforcement(self, session_id: str, hook_lines: list[str]) -> list[str]:
        """Route a due reinforcement, returning the hook-context to emit.

        When the supervisor channel is enabled AND a ccy supervisor is armed+live
        for this project, the reinforcement is written as a signal file carrying
        the compact ``[header, body]`` render (the supervisor types it as a real
        user-role line) and this returns ``[]`` so no hook-context is injected. In
        every other case — channel off, no supervisor, no project context, or a
        failed signal write — it FAILS OPEN to the folded hook-context
        (``hook_lines``), so a reinforcement is never silently lost.
        """
        if not self._supervisor_channel_enabled:
            return hook_lines
        try:
            project_root = ProjectContext.project_root()
        except RuntimeError:
            return hook_lines
        if not ccy_supervisor.armed_supervisor_live(project_root):
            return hook_lines
        written = write_standing_auth_signal(
            session_id, self._render_supervisor_lines(), _SOURCE_REINFORCEMENT
        )
        if written is None:
            return hook_lines
        return []

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match any prompt-bearing UserPromptSubmit event."""
        return isinstance(hook_input.get(HookInputField.PROMPT), str)

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Deliver the enabled authorisations on the Plan 00283 cadence.

        First human prompt of a session → full text. Thereafter, silent until a
        reinforcement is due (prompt-count OR time), then the short form.
        Automated turns are ignored entirely: they neither count nor deliver.
        """
        if not self._enabled_ids():
            return BlockingResult(decision=Decision.ALLOW, context=[])

        prompt = str(hook_input.get(HookInputField.PROMPT, "") or "")
        if self._is_automated_prompt(prompt):
            # A cron tick / goal line / our own supervisor-typed reinforcement:
            # not a human prompt, so it earns nothing and advances nothing.
            return BlockingResult(decision=Decision.ALLOW, context=[])

        session_id = str(hook_input.get(HookInputField.SESSION_ID, "") or _UNKNOWN_SESSION)
        state = self._state_for(session_id)
        now = self._clock()

        if not state.delivered_once:
            # Establish the authorisation once, in full, immediately.
            state.delivered_once = True
            state.last_delivery_ts = now
            state.prompts_since_last = 0
            return BlockingResult(decision=Decision.ALLOW, context=self._resolve_entries())

        state.prompts_since_last += 1
        if not self._is_due(state, now):
            return BlockingResult(decision=Decision.ALLOW, context=[])

        # Reinforce, and reset the cadence window regardless of channel — the
        # reinforcement has been delivered either as hook-context or as a
        # supervisor-typed line. The router returns [] when it routed to the
        # supervisor signal, else the short-form lines (hook fallback).
        state.last_delivery_ts = now
        state.prompts_since_last = 0
        lines = self._resolve_entries(short=True)
        context = self._route_reinforcement(session_id, lines)
        return BlockingResult(decision=Decision.ALLOW, context=context)

    def get_claude_md(self) -> str | None:
        """Document the SETTING, deliberately without restating the authorisations.

        Phase 1 measured CLAUDE.md as the lowest-position lever of four, so a
        second copy of the authorisation text here would be the copy that goes
        stale while still reading as authoritative. It points at the config
        instead.
        """
        return (
            "## standing_authorisations — a project can record a standing request\n\n"
            "Some instructions are conditional on the user having asked "
            '("unless the user requested it"). A request made in conversation '
            "does not survive the session, so this project can record one in "
            "config instead, and the daemon replays it.\n\n"
            "**Cadence (Plan 00283)**: the FULL text is delivered once per "
            "session to establish it, then reinforced only on whichever comes "
            "first — a few human prompts, or a set number of minutes elapsed. "
            "Automated turns (failsafe-recovery ticks, goal-injection lines) "
            "neither count nor trigger a reinforcement, so the reminder does "
            "not ride every cron tick.\n\n"
            "Configured in `.claude/hooks-daemon.yaml` under "
            "`handlers.user_prompt_submit.standing_authorisations.options.authorisations`, "
            "as a list of `{id, enabled}` entries. Built-in ids: "
            f"`{AUTHORISATION_SUBAGENT_DELEGATION}`, `{AUTHORISATION_WORKFLOWS}`, "
            f"`{AUTHORISATION_COMMIT_PUSH_CADENCE}`, "
            f"`{AUTHORISATION_SCRATCH_EXPIRED_CLEANUP}`, "
            f"`{AUTHORISATION_DAEMON_AUTO_UPGRADE}`.\n\n"
            "**Every entry ships disabled.** The handler is enabled so the "
            "options are discoverable, but nothing is authorised until the "
            "project turns it on — the daemon must never assert consent that "
            "was not given. Enabling one is a deliberate act by whoever owns "
            "the repository, and removing it withdraws the authorisation.\n\n"
            f"**`{AUTHORISATION_DAEMON_AUTO_UPGRADE}` is inert for now**: until Plan "
            "00625 Phase 9 wires release tag signature verification into the "
            "unattended route, enabling it injects nothing and the session-start "
            "version check never invites an unattended upgrade.\n\n"
            "**Tuning the cadence**: `prompt_interval` (default 5) and "
            "`interval_minutes` (default 15) set when a reinforcement is due. "
            "**Supervisor channel** (`supervisor_channel_enabled`, default "
            "**off**): when on AND a ccy supervisor is armed+live, a due "
            "reinforcement is typed by the supervisor as a real user-role line "
            "instead of folded hook-context; it FAILS OPEN to hook-context "
            "otherwise. Leave it off unless the deployed supervisor supports the "
            "`*.standing-auth-intent` signal — a running supervisor only learns "
            "it on a ccy relaunch, so enabling it against an older supervisor "
            "would silently drop reinforcements.\n"
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Standing authorisations are silent until a project enables one",
                command='echo "test"',
                description=(
                    "Default state check. With no authorisations enabled (the"
                    " shipped default), submitting a prompt must inject NO"
                    " standing-authorisation context. Verify by submitting a"
                    " prompt and confirming no 'STANDING AUTHORISATION' text"
                    " appears in the system-reminders."
                ),
                expected_decision=Decision.ALLOW,
                # Deliberately empty: this test asserts that NOTHING is
                # injected in the shipped default state.
                expected_message_patterns=[],
                safety_notes=(
                    "Advisory only - never blocks. This test asserts ABSENCE, so"
                    " it fails loudly if the daemon ever starts asserting an"
                    " authorisation the project did not record."
                ),
                test_type=TestType.CONTEXT,
                requires_event="UserPromptSubmit event (cannot be triggered by subagent)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
