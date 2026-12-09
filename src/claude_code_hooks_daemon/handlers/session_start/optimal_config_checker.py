"""OptimalConfigCheckerHandler - Checks Claude Code config for optimal settings.

Runs on SessionStart. As of the lean-SessionStart rework (Plan 00128) handle()
no longer emits the full per-setting audit — that report now lives in the
`cli check` command (which reuses ``_run_checks()``). On a session start the
handler only silently enforces critical settings and announces an actual
settings write via a single ``CONFIG SYNC: ...`` line.

The full audit (``_run_checks()``) covers:
1. Agent Teams env var (CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1)
1b. Code Mode (CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1; informational, off still passes)
2. Effort Source (warns when anything pins one effort level on every model,
   overriding settings.json's per-model levels; never recommends a level)
3. Extended Thinking (alwaysThinkingEnabled)
4. Max Output Tokens (CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000)
5. Auto Memory (CLAUDE_CODE_DISABLE_AUTO_MEMORY should NOT be "1")
6. Bash Working Directory (CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1)
7. Idle Compaction (idleCompaction not false, and no disabler; Plan 00557)
8. Idle Compaction Threshold (CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS at the 100000
   floor; warns when unset or higher, never auto-written)
9. Auto Compact Window (CLAUDE_CODE_AUTO_COMPACT_WINDOW; documented grammar only,
   unset and any value of 100000 or more are informational, no ceiling; Plan 00428)

``handle()`` also writes ``alwaysThinkingEnabled: true`` and
``idleCompaction: true`` to the user settings when those keys are ABSENT; an
explicit value, including ``idleCompaction: false``, is never overwritten.
"""

import json
import logging
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.handlers.status_line.settings_reader import get_settings_path
from claude_code_hooks_daemon.utils.code_mode import CODE_MODE_ENV_VAR, code_mode_requested
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.hook_registration import (
    MIN_CLAUDE_CODE_VERSION_FOR_COMPACT_WINDOW_SUFFIX,
    claude_code_at_least,
)
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session

logger = logging.getLogger(__name__)

DOCS_URL = "https://code.claude.com/docs/en/settings"

# ── Code Mode check (informational; experimental opt-in) ─────────────────────
_CODE_MODE_CHECK_NAME = "Code Mode"
_CODE_MODE_CHECK_WHY = (
    "Code Mode is an experimental opt-in. Off is not a problem and does not "
    "count against your config. The env var only requests it: only the session "
    "itself can confirm Code Mode, by offering the REPL tool."
)

# ── Effort source check (Plan 00466 N47) ─────────────────────────────────────
_EFFORT_ENV_VAR = "CLAUDE_CODE_EFFORT_LEVEL"
# Claude Code reads these as "no explicit level", so they pin nothing.
_EFFORT_ENV_NON_PINNING_VALUES = frozenset({"", "auto", "unset"})
# The settings files that outrank the user file and are read from the project.
_PROJECT_SETTINGS_FILES = ("settings.json", "settings.local.json")
_EFFORT_CHECK_NAME = "Effort Source"
_EFFORT_CHECK_WHY = (
    "Effort is set per model in settings.json under modelSettings, so each model "
    "(and each automatic fallback) runs at its own configured level. The "
    "CLAUDE_CODE_EFFORT_LEVEL environment variable -- set in the shell, or in any "
    "settings file's own env section, which Claude Code applies the same way -- or "
    "a top-level effortLevel in the project or local settings file, pins ONE level "
    "on every model instead and silently overrides those per-model entries."
)
_EFFORT_CHECK_FIX = (
    "Remove the pin and keep levels per model in modelSettings: "
    "unset CLAUDE_CODE_EFFORT_LEVEL everywhere it is set (shell or a settings "
    "file's env section), and delete the top-level effortLevel key "
    "from the project/local settings file"
)
_EFFORT_CHECK_WHERE = (
    "environment (~/.bashrc, ~/.zshrc), the env section of ~/.claude/settings.json, "
    ".claude/settings.json or .claude/settings.local.json, and a top-level effortLevel "
    "in .claude/settings.json or .claude/settings.local.json. Not checked: a managed "
    "settings file, and --settings"
)

# ── Idle compaction check (Plan 00557) ───────────────────────────────────────
_IDLE_COMPACTION_CHECK_NAME = "Idle Compaction"
# Env vars that switch idle compaction off when set truthy.
_IDLE_COMPACTION_DISABLER_ENV = (
    "DISABLE_AUTO_COMPACT",
    "DISABLE_COMPACT",
    "FORCE_PROMPT_CACHING_5M",
)
_ENV_FALSY_VALUES = frozenset({"", "0", "false", "no", "off"})
_IDLE_COMPACTION_CHECK_WHY = (
    "Idle compaction compacts a long idle session just before its one-hour prompt "
    "cache expires, so the next turn does not re-read the whole context uncached. "
    "Applies only to interactive sessions on the one-hour cache; needs Claude Code 2.1.290 or later."
)
_IDLE_COMPACTION_CHECK_FIX = (
    'Remove what disables it: set {"idleCompaction": true} (or delete the key) and '
    'delete {"autoCompactEnabled": false} in settings.json, and unset '
    "DISABLE_AUTO_COMPACT, DISABLE_COMPACT and FORCE_PROMPT_CACHING_5M"
)
_IDLE_COMPACTION_CHECK_WHERE = (
    "environment (~/.bashrc, ~/.zshrc), the env section of any settings file, and "
    "idleCompaction / autoCompactEnabled in ~/.claude/settings.json, "
    ".claude/settings.json or .claude/settings.local.json"
)

# ── Idle compaction threshold check ──────────────────────────────────────────
_IDLE_THRESHOLD_NAME = "Idle Compaction Threshold"
_IDLE_THRESHOLD_ENV_VAR = "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"
# Claude Code raises any lower value to this floor, the lowest threshold.
_IDLE_THRESHOLD_FLOOR = 100000
_IDLE_THRESHOLD_DEFAULT = 200000
_IDLE_THRESHOLD_WHY = (
    "Idle compaction only applies once the conversation's context reaches this many "
    f"tokens (default {_IDLE_THRESHOLD_DEFAULT}). The lowest value Claude Code accepts is "
    f"{_IDLE_THRESHOLD_FLOOR}, which lets the most idle sessions compact before the "
    "one-hour prompt cache expires."
)
_IDLE_THRESHOLD_FIX = (
    'Add to the "env" section of ~/.claude/settings.json: '
    f'{{"env": {{"{_IDLE_THRESHOLD_ENV_VAR}": "{_IDLE_THRESHOLD_FLOOR}"}}}}'
)
_IDLE_THRESHOLD_WHERE = (
    f"{_IDLE_THRESHOLD_ENV_VAR} in the environment or the env section of "
    "~/.claude/settings.json, .claude/settings.json or .claude/settings.local.json"
)

# ── Auto compact window check (Plan 00428; informational, documented grammar only) ──
_AUTO_COMPACT_NAME = "Auto Compact Window"
_AUTO_COMPACT_ENV_VAR = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
# Vendored remote-docs/code.claude.com/docs/en/env-vars.md: "a token count of
# 100000 or more". The docs name no ceiling, so none is asserted.
_AUTO_COMPACT_FLOOR = 100000
_AUTO_COMPACT_SUFFIX = re.compile(r"(\d+)([kKmM])")
_AUTO_COMPACT_SUFFIX_MULTIPLIER = {"k": 1000, "m": 1000000}
_AUTO_COMPACT_WHY = (
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW is a token count of 100000 or more; a k or M "
    "suffix (200k, 1M) needs Claude Code "
    f"{MIN_CLAUDE_CODE_VERSION_FOR_COMPACT_WINDOW_SUFFIX} or later. A value Claude Code "
    "does not honour is ignored, so the session runs on its default window."
)
_AUTO_COMPACT_FIX = (
    'Set it to a plain token count of at least 100000 in the "env" section of '
    '~/.claude/settings.json, e.g. {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000"}}'
)
_AUTO_COMPACT_WHERE = (
    f"{_AUTO_COMPACT_ENV_VAR} in the environment or the env section of "
    "~/.claude/settings.json, .claude/settings.json or .claude/settings.local.json"
)


def _env_truthy(value: object) -> bool:
    """True if an env-style value is set to something other than a falsy word."""
    return str(value).strip().lower() not in _ENV_FALSY_VALUES


def _whole_number(value: str) -> int | None:
    """``value`` as a non-negative whole number, or None when it is not one.

    None is a verdict the caller reports ("not a whole number"), never a
    silent default.
    """
    stripped = value.strip()
    return int(stripped) if stripped.isascii() and stripped.isdigit() else None


def _idle_compaction_disablers(data: dict[str, Any], location: str) -> list[str]:
    """Return what in one settings dict (``location``) turns idle compaction off."""
    causes: list[str] = []
    if data.get("idleCompaction") is False:
        causes.append(f"{location} idleCompaction=false")
    if data.get("autoCompactEnabled") is False:
        causes.append(f"{location} autoCompactEnabled=false")
    env_obj = data.get("env")
    if isinstance(env_obj, dict):
        causes.extend(
            f"{location} env.{name}={env_obj[name]!r}"
            for name in _IDLE_COMPACTION_DISABLER_ENV
            if name in env_obj and _env_truthy(env_obj[name])
        )
    return causes


def _read_env_effort_pin(data: dict[str, Any], location: str) -> str | None:
    """Return a pin description if ``data``'s ``env`` object pins effort, else None.

    Claude Code applies a settings file's ``env`` object to the session
    exactly as if it were set in the shell (Plan 00466 N47 review 5 finding
    3) -- so a value here is the same unconditional, every-model pin as the
    ``CLAUDE_CODE_EFFORT_LEVEL`` environment variable itself, checked with the
    same non-pinning values.
    """
    env_obj = data.get("env")
    if not isinstance(env_obj, dict):
        return None
    raw = env_obj.get(_EFFORT_ENV_VAR)
    if raw is None:
        return None
    value = str(raw)
    if value.strip().lower() in _EFFORT_ENV_NON_PINNING_VALUES:
        return None
    return f"{location} env.{_EFFORT_ENV_VAR}={value!r}"


def _models_with_effort_level(data: dict[str, Any], location: str) -> list[str]:
    """Return ``"<model id> (<location>)"`` for each ``modelSettings`` entry in ``data``
    that carries an ``effortLevel`` key; an entry without one is not a level.
    """
    model_settings = data.get("modelSettings")
    if not isinstance(model_settings, dict):
        return []
    return [
        f"{model_id} ({location})"
        for model_id, entry in model_settings.items()
        if isinstance(entry, dict) and "effortLevel" in entry
    ]


class OptimalConfigCheckerHandler(SessionStartHandlerBase):
    """Check Claude Code environment for optimal configuration on session start.

    Advisory handler that runs on new sessions only (not resumes). On session
    start it silently enforces critical settings and announces an actual
    settings write via a single ``CONFIG SYNC: ...`` line; the full per-setting
    audit (with fix instructions and doc links) is exposed via ``cli check``.
    """

    def __init__(self) -> None:
        """Initialise the optimal config checker handler."""
        super().__init__(
            handler_id=HandlerID.OPTIMAL_CONFIG_CHECKER,
            priority=Priority.OPTIMAL_CONFIG_CHECKER,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.WORKFLOW,
                HandlerTag.NON_TERMINAL,
                HandlerTag.ENVIRONMENT,
            ],
        )
        #: Injection point for tests; production probes `claude --version` (cached).
        self.installed_version_reader: Callable[[], str | None] = (
            self._read_installed_claude_version
        )

    def _read_installed_claude_version(self) -> str | None:
        """Installed Claude Code version via the contract-staleness probe, or None."""
        from claude_code_hooks_daemon.handlers.session_start.contract_staleness import (
            ContractStalenessHandler,
        )

        return ContractStalenessHandler().installed_version_reader()

    def _get_settings_path(self) -> Path:
        """Get path to Claude global settings file.

        Returns:
            Path to ``<config dir>/settings.json`` (``$CLAUDE_CONFIG_DIR``, else
            ``~/.claude``; Plan 00468 G13)
        """
        return get_settings_path()

    def _read_global_settings(self) -> dict[str, Any]:
        """Read ~/.claude/settings.json.

        Returns:
            Parsed settings dict, or empty dict on failure
        """
        try:
            settings_path = self._get_settings_path()
            if not settings_path.exists():
                return {}
            with settings_path.open() as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            return {}
        except (OSError, json.JSONDecodeError, ValueError) as e:
            log_and_continue(
                logger,
                e,
                reason="unreadable global settings read as empty, so the checker advises as if nothing were set; the file is not modified",
                level=logging.DEBUG,
            )
            return {}

    def _write_global_settings(self, settings: dict[str, Any]) -> bool:
        """Write settings back to ~/.claude/settings.json.

        Args:
            settings: Complete settings dict to write

        Returns:
            True if write succeeded, False on failure
        """
        try:
            settings_path = self._get_settings_path()
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            with settings_path.open("w") as f:
                json.dump(settings, f, indent=2)
                f.write("\n")
            return True
        except (OSError, ValueError) as e:
            log_and_continue(
                logger,
                e,
                reason="the global settings cannot be written, so the optimisation is not applied (False); the checker's advice is unchanged",
                level=logging.DEBUG,
            )
            return False

    def _check_agent_teams(self) -> dict[str, Any]:
        """Check if agent teams env var is enabled."""
        value = os.environ.get("CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS", "")
        passed = value == "1"
        return {
            "name": "Agent Teams",
            "passed": passed,
            "current": f"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS={value!r}" if value else "Not set",
            "why": (
                "Enables multi-agent team collaboration. Agents can spawn teammates "
                "for parallel work, code review, and complex orchestration."
            ),
            "fix": 'Set environment variable: export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS="1"',
            "where": "~/.bashrc, ~/.zshrc, or settings.json env section",
            "docs": DOCS_URL,
        }

    def _check_code_mode(self) -> dict[str, Any]:
        """Report whether Code Mode was requested. Informational: off still passes.

        The env var is a request only (a resumed session can ignore it), so the
        wording never claims Code Mode is on; the session itself confirms it.
        """
        enabled = code_mode_requested()
        return {
            "name": _CODE_MODE_CHECK_NAME,
            "passed": True,
            "current": (
                f"requested ({CODE_MODE_ENV_VAR}=1); only the session itself can "
                "confirm the REPL tool is offered"
                if enabled
                else "not requested (experimental opt-in)"
            ),
            "info": True,
            "why": _CODE_MODE_CHECK_WHY,
            "fix": "" if enabled else f'To try it: export {CODE_MODE_ENV_VAR}="1"',
            "where": "~/.bashrc, ~/.zshrc, or settings.json env section",
            "docs": DOCS_URL,
        }

    def _check_effort_source(self, project_root: Path) -> dict[str, Any]:
        """Warn when something pins ONE effort level on every model.

        Plan 00466 N47: effort is settings.json's call, set per model under
        ``modelSettings`` -- the daemon holds no opinion on the level itself
        and never recommends one. What it can see is anything that silently
        overrides those per-model levels for every model at once: the
        ``CLAUDE_CODE_EFFORT_LEVEL`` environment variable (in the shell, or
        set through any settings file's own ``env`` object -- review 5
        finding 3, Claude Code applies both identically), and a top-level
        ``effortLevel`` in the project's or the local settings file (both
        outrank the user file, and a top-level key there applies to every
        model). A top-level ``effortLevel`` in the USER file is not a pin: a
        per-model entry in the same file outranks it. ``null``/``"auto"``
        (and the other values the env var itself treats as unset) are not a
        pin either way -- the same non-pinning values, for the same reason.

        A project settings file that cannot be read is reported too: not
        knowing whether it pins effort is not the same as knowing it does not.

        Managed settings and ``--settings`` are NOT read here: this project
        vendors no confirmed on-disk path for the managed-settings file, and
        guessing one would report a location that might not be where this
        machine's Claude Code actually reads it. ``_EFFORT_CHECK_WHERE`` and
        ``CcySupervisor.md`` name this gap rather than claim coverage the
        code does not have.
        """
        pins: list[str] = []
        env_value = os.environ.get(_EFFORT_ENV_VAR, "")
        if env_value.strip().lower() not in _EFFORT_ENV_NON_PINNING_VALUES:
            pins.append(f"{_EFFORT_ENV_VAR}={env_value!r}")

        user_data = self._read_global_settings()
        user_env_pin = _read_env_effort_pin(user_data, "~/.claude/settings.json")
        if user_env_pin is not None:
            pins.append(user_env_pin)

        for name in _PROJECT_SETTINGS_FILES:
            relative = f".claude/{name}"
            path = project_root / ".claude" / name
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                logger.debug("Cannot read %s for the effort check: %s", path, e)
                pins.append(
                    f"{relative} is unreadable, so a top-level effortLevel cannot be ruled out"
                )
                continue
            if not isinstance(data, dict):
                pins.append(f"{relative} is not a JSON object, so it cannot be checked")
                continue
            if "effortLevel" in data:
                level = data["effortLevel"]
                normalized = "" if level is None else str(level).strip().lower()
                if normalized not in _EFFORT_ENV_NON_PINNING_VALUES:
                    pins.append(f"{relative} sets a top-level effortLevel={level!r}")
            env_pin = _read_env_effort_pin(data, relative)
            if env_pin is not None:
                pins.append(env_pin)

        if not pins:
            leveled = _models_with_effort_level(user_data, "~/.claude/settings.json")
            for name in _PROJECT_SETTINGS_FILES:
                path = project_root / ".claude" / name
                if path.exists():
                    leveled.extend(
                        _models_with_effort_level(
                            json.loads(path.read_text(encoding="utf-8")), f".claude/{name}"
                        )
                    )
            # A user-file top-level effortLevel is the legacy form: not a pin, and
            # it applies only to Opus 5, Fable 5.1 and earlier (remote-docs
            # code.claude.com settings-reference.md, model-config.md).
            top_level = user_data.get("effortLevel")
            top_applies = (
                top_level is not None
                and str(top_level).strip().lower() not in _EFFORT_ENV_NON_PINNING_VALUES
            )
            top_desc = (
                f"top-level effortLevel={top_level!r} in ~/.claude/settings.json applies to "
                "models without an entry only if they are Opus 5, Fable 5.1 and earlier; "
                "Opus 5.5 and later run at their own default"
            )
            if leveled:
                current = "per-model effort levels set in modelSettings: " + ", ".join(leveled)
                if top_applies:
                    current += f"; {top_desc}"
            elif top_applies:
                current = f"no modelSettings effort levels; {top_desc}"
            else:
                current = "no model has an explicit effort level, so each runs at its own default"
            return {
                "name": _EFFORT_CHECK_NAME,
                "passed": True,
                "current": current,
                "why": _EFFORT_CHECK_WHY,
                "fix": _EFFORT_CHECK_FIX,
                "where": _EFFORT_CHECK_WHERE,
                "docs": DOCS_URL,
            }
        return {
            "name": _EFFORT_CHECK_NAME,
            "passed": False,
            "warn": True,
            "current": "; ".join(pins),
            "why": _EFFORT_CHECK_WHY,
            "fix": _EFFORT_CHECK_FIX,
            "where": _EFFORT_CHECK_WHERE,
            "docs": DOCS_URL,
        }

    def _check_extended_thinking(self) -> dict[str, Any]:
        """Check if extended thinking is enabled."""
        settings = self._read_global_settings()
        enabled = settings.get("alwaysThinkingEnabled", False)

        return {
            "name": "Extended Thinking",
            "passed": bool(enabled),
            "current": f"alwaysThinkingEnabled={enabled!r}",
            "why": (
                "Extended thinking gives Claude a scratchpad for complex reasoning before "
                "responding. Significantly improves quality on hard problems, debugging, "
                "and architectural decisions."
            ),
            "fix": 'Set in ~/.claude/settings.json: {"alwaysThinkingEnabled": true}',
            "where": "~/.claude/settings.json",
            "docs": DOCS_URL,
        }

    def _check_max_output_tokens(self) -> dict[str, Any]:
        """Check if max output tokens is set to maximum (64000)."""
        value = os.environ.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "")
        try:
            tokens = int(value) if value else 0
        except ValueError:
            tokens = 0

        passed = tokens >= 64000

        return {
            "name": "Max Output Tokens",
            "passed": passed,
            "current": (
                f"CLAUDE_CODE_MAX_OUTPUT_TOKENS={value!r}" if value else "Not set (default: 32000)"
            ),
            "why": (
                "Default is 32,000 tokens. Setting to 64,000 doubles the maximum response "
                "length, preventing truncated outputs on large code generation, refactoring, "
                "and detailed explanations."
            ),
            "fix": 'Set environment variable: export CLAUDE_CODE_MAX_OUTPUT_TOKENS="64000"',
            "where": "~/.bashrc, ~/.zshrc, or settings.json env section",
            "docs": DOCS_URL,
        }

    def _untracked_memory_forbidden(self) -> bool:
        """True if markdown_organization.allow_untracked_claude_memory is false.

        Reads the daemon config (single source of truth for the policy) so this
        SessionStart advisory does not contradict the PreToolUse block. Fail-safe:
        any read/parse problem means 'policy not active', so default auto-memory
        advice still applies. Plan 00131.
        """
        try:
            from claude_code_hooks_daemon.config.models import Config, handler_options
            from claude_code_hooks_daemon.core import ProjectContext
            from claude_code_hooks_daemon.handlers.pre_tool_use.markdown_organization import (
                ALLOW_UNTRACKED_CLAUDE_MEMORY_OPTION,
                DEFAULT_ALLOW_UNTRACKED_CLAUDE_MEMORY,
            )

            config = Config.load_or_default(ProjectContext.config_path())
            options = handler_options(config.handlers.pre_tool_use.get("markdown_organization"))
            # Fallback to the shipped default (SSoT) so an unset option is read
            # exactly as the handler treats it — no drift between block + advisory.
            return (
                options.get(
                    ALLOW_UNTRACKED_CLAUDE_MEMORY_OPTION, DEFAULT_ALLOW_UNTRACKED_CLAUDE_MEMORY
                )
                is False
            )
        except (RuntimeError, OSError, ValueError, AttributeError) as e:
            log_and_continue(
                logger,
                e,
                reason="the untracked-memory policy cannot be determined, so the answer is False and the checker raises no advice on it; the debug log names the cause",
                level=logging.DEBUG,
            )
            return False

    def _check_auto_memory(self) -> dict[str, Any]:
        """Check auto-memory state, reconciled with the tracked-docs policy.

        When allow_untracked_claude_memory: false is active, the daemon BLOCKS
        memory writes — so this check must never nag to re-enable memory (it
        always passes and frames disabling as an optional best-effort step).
        """
        value = os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "")
        disabled = value == "1"

        if self._untracked_memory_forbidden():
            state = (
                "DISABLED (CLAUDE_CODE_DISABLE_AUTO_MEMORY=1)" if disabled else "Enabled (default)"
            )
            return {
                "name": "Auto Memory",
                "passed": True,
                "current": (
                    f"{state} — untracked Claude memory is BLOCKED by the daemon "
                    "(allow_untracked_claude_memory: false)"
                ),
                "why": (
                    "This project forbids untracked Claude memory "
                    "(allow_untracked_claude_memory: false): the daemon blocks memory "
                    "writes and durable knowledge lives in tracked project docs. The "
                    "auto-memory env var no longer matters — the block is the enforcement."
                ),
                "fix": "Optional: disable auto-memory too — export CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
                "where": "~/.bashrc, ~/.zshrc, or settings.json env section",
                "docs": DOCS_URL,
            }

        return {
            "name": "Auto Memory",
            "passed": not disabled,
            "current": (
                "DISABLED (CLAUDE_CODE_DISABLE_AUTO_MEMORY=1)" if disabled else "Enabled (default)"
            ),
            "why": (
                "Auto-memory lets Claude learn from past sessions - recording patterns, "
                "mistakes, and project-specific knowledge in MEMORY.md files. "
                "Disabling it means Claude starts fresh every session."
            ),
            "fix": "Remove or unset: unset CLAUDE_CODE_DISABLE_AUTO_MEMORY",
            "where": "Check ~/.bashrc, ~/.zshrc, and settings.json env section",
            "docs": DOCS_URL,
        }

    def _check_bash_working_dir(self) -> dict[str, Any]:
        """Check if bash maintains project working directory."""
        value = os.environ.get("CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "")
        passed = value == "1"

        return {
            "name": "Bash Working Directory",
            "passed": passed,
            "current": (
                f"CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR={value!r}" if value else "Not set"
            ),
            "why": (
                "Without this, cd commands in bash persist between tool calls, causing "
                "Claude to lose track of the working directory. With it enabled, each "
                "bash command resets to the project root - preventing path confusion."
            ),
            "fix": 'Set environment variable: export CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR="1"',
            "where": "~/.bashrc, ~/.zshrc, or settings.json env section",
            "docs": DOCS_URL,
        }

    def _check_idle_compaction(self, project_root: Path) -> dict[str, Any]:
        """Check that idle compaction is in effect (Plan 00557).

        The default is on, so an absent ``idleCompaction`` passes. It fails when
        anything disables it: ``idleCompaction: false``, ``autoCompactEnabled:
        false``, or a truthy ``DISABLE_AUTO_COMPACT``, ``DISABLE_COMPACT`` or
        ``FORCE_PROMPT_CACHING_5M`` -- in the shell or a settings file's ``env``
        section. Reads the user file and the project's own settings files; a
        project file that cannot be read, or is not a JSON object, is reported
        as a cause that cannot be ruled out, as ``_check_effort_source`` does.
        """
        causes = [
            f"{name}={os.environ[name]!r}"
            for name in _IDLE_COMPACTION_DISABLER_ENV
            if name in os.environ and _env_truthy(os.environ[name])
        ]
        causes.extend(
            _idle_compaction_disablers(self._read_global_settings(), "~/.claude/settings.json")
        )
        for name in _PROJECT_SETTINGS_FILES:
            relative = f".claude/{name}"
            path = project_root / ".claude" / name
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                logger.debug("Cannot read %s for the idle compaction check: %s", path, e)
                causes.append(f"{relative} is unreadable, so a disabler cannot be ruled out")
                continue
            if not isinstance(data, dict):
                causes.append(f"{relative} is not a JSON object, so it cannot be checked")
                continue
            causes.extend(_idle_compaction_disablers(data, relative))
        return {
            "name": _IDLE_COMPACTION_CHECK_NAME,
            "passed": not causes,
            "current": "; ".join(causes) if causes else "In effect (default on, no disabler found)",
            "why": _IDLE_COMPACTION_CHECK_WHY,
            "fix": _IDLE_COMPACTION_CHECK_FIX,
            "where": _IDLE_COMPACTION_CHECK_WHERE,
            "docs": DOCS_URL,
        }

    def _idle_threshold_value(self, project_root: Path) -> tuple[str, str] | None:
        """Return ``(value, source)`` of the idle threshold setting, or None if unset."""
        return self._env_setting_value(project_root, _IDLE_THRESHOLD_ENV_VAR)

    def _env_setting_value(self, project_root: Path, var: str) -> tuple[str, str] | None:
        """Return ``(value, source)`` of env var ``var``, or None if unset.

        Precedence: shell environment, then project local settings, project
        settings, user settings. An unreadable project file is skipped.
        """
        if var in os.environ:
            return os.environ[var], "environment"
        sources: list[tuple[str, dict[str, Any]]] = []
        for name in reversed(_PROJECT_SETTINGS_FILES):
            path = project_root / ".claude" / name
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                log_and_continue(
                    logger,
                    e,
                    reason=f"cannot read {path} for the idle threshold check; the idle "
                    "compaction check already reports it as unreadable",
                    level=logging.DEBUG,
                )
                continue
            if isinstance(data, dict):
                sources.append((f".claude/{name}", data))
        sources.append(("~/.claude/settings.json", self._read_global_settings()))
        for location, data in sources:
            env_obj = data.get("env")
            if isinstance(env_obj, dict) and var in env_obj:
                return str(env_obj[var]).strip(), location
        return None

    def _check_auto_compact_window(self, project_root: Path) -> dict[str, Any]:
        """Audit CLAUDE_CODE_AUTO_COMPACT_WINDOW against its documented grammar only.

        Unset is not a warning and no ceiling is asserted (Plan 00428 ruling).
        A warning means the docs say Claude Code will not honour the value.
        """
        base: dict[str, Any] = {
            "name": _AUTO_COMPACT_NAME,
            "why": _AUTO_COMPACT_WHY,
            "fix": _AUTO_COMPACT_FIX,
            "where": _AUTO_COMPACT_WHERE,
            "docs": DOCS_URL,
        }
        report = {**base, "passed": True, "info": True}
        warning = {**base, "passed": False, "warn": True}
        found = self._env_setting_value(project_root, _AUTO_COMPACT_ENV_VAR)
        if found is None:
            return {**report, "fix": "", "current": "Not set (Claude Code default window)"}
        value, source = found
        value = value.strip()
        suffixed = _AUTO_COMPACT_SUFFIX.fullmatch(value)
        if suffixed:
            expanded = (
                int(suffixed.group(1)) * _AUTO_COMPACT_SUFFIX_MULTIPLIER[suffixed.group(2).lower()]
            )
            # The value is wrong on any version, so the floor is reported ahead
            # of the version and the version is not probed.
            if expanded < _AUTO_COMPACT_FLOOR:
                return {
                    **warning,
                    "current": f"{value} ({source}) is {expanded} tokens, below the documented "
                    f"{_AUTO_COMPACT_FLOOR} floor; Claude Code will not honour it",
                }
            support = claude_code_at_least(
                self.installed_version_reader(), MIN_CLAUDE_CODE_VERSION_FOR_COMPACT_WINDOW_SUFFIX
            )
            minimum = MIN_CLAUDE_CODE_VERSION_FOR_COMPACT_WINDOW_SUFFIX
            if support is False:
                return {
                    **warning,
                    "current": f"{value!r} ({source}): a k/M suffix needs Claude Code {minimum} "
                    "or later and the installed version is older, so it will not honour it",
                }
            note = (
                f"installed Claude Code version unknown, suffix needs {minimum}"
                if support is None
                else "suffix supported"
            )
            return {**report, "fix": "", "current": f"{value} ({source}); {note}"}
        tokens = _whole_number(value)
        if tokens is None:
            return {
                **warning,
                "current": f"{value!r} ({source}) is not a token count; Claude Code will not honour it",
            }
        if tokens < _AUTO_COMPACT_FLOOR:
            return {
                **warning,
                "current": f"{value} ({source}) is below the documented {_AUTO_COMPACT_FLOOR} "
                "floor; Claude Code will not honour it",
            }
        return {**report, "fix": "", "current": f"{value} ({source})"}

    def _check_idle_threshold(self, project_root: Path) -> dict[str, Any]:
        """Encourage the lowest idle compaction threshold (100000).

        Advisory only: an unset or higher value is reported with the exact fix,
        never rewritten. Not flagged while idle compaction itself is off.
        """
        base: dict[str, Any] = {
            "name": _IDLE_THRESHOLD_NAME,
            "why": _IDLE_THRESHOLD_WHY,
            "fix": _IDLE_THRESHOLD_FIX,
            "where": _IDLE_THRESHOLD_WHERE,
            "docs": DOCS_URL,
        }
        if not self._check_idle_compaction(project_root)["passed"]:
            return {**base, "passed": True, "current": "Not applicable: idle compaction is off"}
        found = self._idle_threshold_value(project_root)
        if found is None:
            return {
                **base,
                "passed": False,
                "warn": True,
                "current": f"Not set (default {_IDLE_THRESHOLD_DEFAULT})",
            }
        value, source = found
        tokens = _whole_number(value)
        if tokens is None:
            return {
                **base,
                "passed": False,
                "warn": True,
                "current": f"{value!r} ({source}) is not a whole number of tokens",
            }
        if tokens <= _IDLE_THRESHOLD_FLOOR:
            return {**base, "passed": True, "current": f"{value} ({source})"}
        return {
            **base,
            "passed": False,
            "warn": True,
            "current": f"{value!r} ({source}), above the {_IDLE_THRESHOLD_FLOOR} floor",
        }

    def _run_checks(self, project_root: Path) -> list[dict[str, Any]]:
        """Run all configuration checks.

        Args:
            project_root: The checked project, whose own settings files can
                override the user's (read by the effort source check)

        Returns:
            List of check result dicts with name, passed, current, why, fix,
            where, docs -- plus ``warn: True`` on a failing check that is a
            warning about an override rather than a missing setting
        """
        return [
            self._check_agent_teams(),
            self._check_code_mode(),
            self._check_effort_source(project_root),
            self._check_extended_thinking(),
            self._check_max_output_tokens(),
            self._check_auto_memory(),
            self._check_bash_working_dir(),
            self._check_idle_compaction(project_root),
            self._check_idle_threshold(project_root),
            self._check_auto_compact_window(project_root),
        ]

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Only match on new sessions (not resumes).

        Args:
            hook_input: SessionStart hook input

        Returns:
            True for new sessions, False for resumes
        """
        return not is_resume_session(hook_input)

    def _enforce_settings_sync(self) -> list[str]:
        """Ensure critical settings exist in ~/.claude/settings.json.

        When alwaysThinkingEnabled is missing from settings, writes the
        optimal default so the statusline and config stay in sync. Likewise
        writes ``idleCompaction: true`` when that key is absent (Plan 00557);
        an explicit value, ``false`` included, is the user's choice and is
        never overwritten (``_check_idle_compaction`` reports it instead).

        Effort is deliberately NOT written here (Plan 00466 N47): the ccy
        supervisor redesign removed the supervisor as a second, silent opinion
        fighting the owner's own settings.json — auto-writing `effortLevel`
        here would reintroduce exactly that problem through a different
        handler. The daemon holds no effort opinion at all; `cli check` only
        warns about a pin that overrides settings.json (`_check_effort_source`).

        Reads the file directly (not via _read_global_settings) to distinguish
        between "file missing/empty" (safe to create) and "read error" (abort
        to avoid clobbering existing settings).

        Returns:
            List of setting names that were written
        """
        try:
            settings_path = self._get_settings_path()
            if settings_path.exists():
                raw = settings_path.read_text()
                settings = json.loads(raw)
                if not isinstance(settings, dict):
                    logger.debug("Settings file is not a dict, skipping sync")
                    return []
            else:
                settings = {}
        except (OSError, json.JSONDecodeError, ValueError) as e:
            # Read failed — do NOT write to avoid clobbering existing settings
            log_and_continue(
                logger,
                e,
                reason="settings could not be read, so the sync aborts without writing (empty result) rather than clobbering a settings file it could not see",
                level=logging.DEBUG,
            )
            return []

        written: list[str] = []

        if "alwaysThinkingEnabled" not in settings:
            settings["alwaysThinkingEnabled"] = True
            written.append("alwaysThinkingEnabled=true")

        if "idleCompaction" not in settings:
            settings["idleCompaction"] = True
            written.append("idleCompaction=true")

        if written:
            self._write_global_settings(settings)

        return written

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Run config checks and return advisory context.

        Also enforces that alwaysThinkingEnabled is explicitly set in
        ~/.claude/settings.json so the statusline stays in sync with actual
        configuration, and idleCompaction when absent (never overwriting an
        explicit false). Effort is never auto-written (Plan 00466 N47).

        Args:
            hook_input: SessionStart hook input

        Returns:
            AdvisoryResult with ALLOW decision and config check results
        """
        # Lean SessionStart (Plan 00128): do NOT emit the full config audit here.
        # It is verbose and rarely actionable on every session; the full
        # per-setting report now lives in the `cli check` command (which reuses
        # `_run_checks()` below). We still enforce critical settings silently and
        # announce ONLY an actual settings write — a real, one-time change the
        # user should know about.
        enforced = self._enforce_settings_sync()

        lines: list[str] = []
        if enforced:
            lines.append(f"CONFIG SYNC: Auto-set {', '.join(enforced)} in ~/.claude/settings.json")

        return AdvisoryResult(decision=Decision.ALLOW, context=lines)

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="optimal config checker - announces settings sync",
                command='echo "test"',
                description=(
                    "Tests that the handler silently enforces extended thinking on a "
                    "new session and announces an actual settings.json write via a "
                    "'CONFIG SYNC' line. Effort is never auto-written."
                ),
                expected_decision=Decision.ALLOW,
                # handle() only emits 'CONFIG SYNC: ...' and only on first run /
                # unset settings (when it actually writes settings.json).
                expected_message_patterns=[r"CONFIG SYNC"],
                safety_notes="Advisory handler - reports but does not block",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session only)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
