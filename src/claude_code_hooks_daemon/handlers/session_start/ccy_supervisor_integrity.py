"""CcySupervisorIntegrityHandler — warn on a brick-risk ccy supervisor setup.

Runs on SessionStart (new sessions only). When the ccy supervisor is ARMED — a
non-comment line in ``.claude/ccy/ccy.env`` exports ``CCY_CLAUDE_WRAPPER``
referencing ``claude-supervise.py`` — the ccy launcher will ``exec`` that script
to wrap every ``claude`` launch. If the script is then missing, not executable,
or git-ignored (so it never reaches teammates), the ccy launch breaks. This
advisory surfaces those states loudly so the project is set up properly; it
never blocks. Non-ccy projects and un-armed setups are silent no-ops.
"""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult, Decision
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.utils import ccy_supervisor
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.host_identity import ENV_CCY_HOST_HOSTNAME
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session

logger = logging.getLogger(__name__)

_CCY_DIR_PARTS: tuple[str, str] = (".claude", "ccy")
_SUPERVISOR_SCRIPT_NAME = "claude-supervise.py"
_LAUNCHER_NAME = "claude-supervise"
_CCY_ENV_NAME = "ccy.env"
_CONFIG_REL_PARTS: tuple[str, str] = (".claude", "hooks-daemon.yaml")
_GIT_CHECK_IGNORE_TIMEOUT_SECONDS = 5
# git check-ignore exits 0 when the path IS ignored, 1 when it is NOT — both are
# valid answers. Anything else (git unavailable, a fatal error) is a genuine
# failure worth a debug log.
_GIT_IGNORED_RETURNCODE = 0
_GIT_NOT_IGNORED_RETURNCODE = 1

# Compaction-presence advisories (issue #543, Plan 00428): PRESENCE only. No
# numeric ceiling is asserted and nothing of Claude Code's value grammar is parsed.
_AUTO_COMPACT_SETTING = "autoCompactWindow"
_AUTO_COMPACT_ENV_VAR = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
_PROJECT_SETTINGS_FILES: tuple[str, ...] = ("settings.json", "settings.local.json")
_SETTINGS_ENV_KEY = "env"
_SETTINGS_DIR_NAME = ".claude"
_USER_SETTINGS_FILE = "settings.json"
_SOURCE_FIELD = "source"
_SOURCE_STARTUP = "startup"

# Stale-supervisor detection (Plan 00164 Phase 3). The running supervisor writes
# its identity to the status file read via the shared ``ccy_supervisor`` util;
# we compare its fingerprint against the on-disk claude-supervise.py.
_VERSION_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")


class CcySupervisorIntegrityHandler(SessionStartHandlerBase):
    """Advisory: warn when the ccy supervisor is armed but its files are unsafe."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.CCY_SUPERVISOR_INTEGRITY,
            priority=Priority.CCY_SUPERVISOR_INTEGRITY,
            terminal=False,
            tags=[
                HandlerTag.ADVISORY,
                HandlerTag.GIT,
                HandlerTag.NON_TERMINAL,
                HandlerTag.ENVIRONMENT,
            ],
        )

    # ------------------------------------------------------------------
    # Project root / session helpers
    # ------------------------------------------------------------------

    def _get_project_root(self) -> Path | None:
        try:
            return ProjectContext.project_root()
        except RuntimeError:
            logger.debug("ProjectContext not initialised; using cwd for ccy integrity check")
            return Path.cwd()

    # ------------------------------------------------------------------
    # Integrity checks
    # ------------------------------------------------------------------

    def _settings_set_auto_compact(self, settings_path: Path) -> bool:
        """True when one project settings file sets the window (key or env entry)."""
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unreadable settings file gives no evidence either way, so it counts as not setting the window (False); settings errors are reported on their own path",
                level=logging.DEBUG,
            )
            return False
        if not isinstance(data, dict):
            return False
        env_section = data.get(_SETTINGS_ENV_KEY)
        env_sets = isinstance(env_section, dict) and bool(env_section.get(_AUTO_COMPACT_ENV_VAR))
        return _AUTO_COMPACT_SETTING in data or env_sets

    def _user_settings_path(self) -> Path | None:
        """~/.claude/settings.json, or None when the home directory cannot be resolved."""
        try:
            return Path.home() / _SETTINGS_DIR_NAME / _USER_SETTINGS_FILE
        except (RuntimeError, OSError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unresolvable home gives no user-level settings evidence, so only the project and env var are consulted",
                level=logging.DEBUG,
            )
            return None

    def _auto_compact_window_configured(self, project_root: Path) -> bool:
        """True when the env var, project settings or user settings set the window."""
        if os.environ.get(_AUTO_COMPACT_ENV_VAR, "").strip():
            return True
        paths = [project_root / _SETTINGS_DIR_NAME / name for name in _PROJECT_SETTINGS_FILES]
        user_path = self._user_settings_path()
        if user_path is not None:
            paths.append(user_path)
        return any(self._settings_set_auto_compact(path) for path in paths)

    def _ccy_session_detected(self) -> bool:
        """True when ccy launched this session.

        ccy exports ``CCY_HOST_HOSTNAME`` into every session it starts (it is the
        host-name hand-off the daemon already relies on), so a non-blank value is
        the most specific ccy signal available; no dedicated ccy-session helper
        exists. Being in a container alone is NOT ccy.
        """
        return bool(os.environ.get(ENV_CCY_HOST_HOSTNAME, "").strip())

    def _compaction_presence_lines(self, project_root: Path, ccy_dir: Path) -> list[str]:
        """Loud, short advisories for a missing compaction mechanism (presence only)."""
        lines: list[str] = []
        if not self._auto_compact_window_configured(project_root):
            lines += [
                "🚨 AUTO-COMPACT WINDOW NOT SET — no autoCompactWindow in "
                ".claude/settings.json, .claude/settings.local.json or "
                f"~/.claude/settings.json, and {_AUTO_COMPACT_ENV_VAR} is unset "
                "(all checked).",
                f"Fix: set {_AUTO_COMPACT_SETTING} in .claude/settings.json (or export the env var).",
            ]
        if self._ccy_session_detected():
            ccy_rel = f"{_CCY_DIR_PARTS[0]}/{_CCY_DIR_PARTS[1]}/"
            gap = ""
            if not ccy_dir.is_dir():
                gap = f"this ccy session's project has no {ccy_rel} supervisor files"
            elif not self._is_armed(ccy_dir / _CCY_ENV_NAME):
                gap = f"the {ccy_rel} supervisor is present but not armed"
            if gap:
                if lines:
                    lines.append("")
                lines += [
                    f"🚨 CCY SUPERVISOR MISSING — {gap}, so the daemon's compact signal is "
                    "never acted on.",
                    f"Fix: create {ccy_rel}, set ccy.deploy_supervisor: true, run the "
                    "daemon upgrade or install, then commit the files.",
                ]
        return lines

    def _is_armed(self, ccy_env: Path) -> bool:
        """Armed = a non-comment line exports the wrapper referencing the script."""
        return ccy_supervisor.is_armed(ccy_env)

    def _git_ignored(self, project_root: Path, rel_path: str) -> bool:
        """Return True only when git positively reports ``rel_path`` as ignored.

        Skipped (returns False) when the project is not a git repo or git cannot
        be run — an undetermined state must never raise a false alarm.
        """
        if not (project_root / ".git").exists():
            return False
        result = run_git(
            project_root,
            "check-ignore",
            "-q",
            rel_path,
            timeout=_GIT_CHECK_IGNORE_TIMEOUT_SECONDS,
        )
        if result.returncode not in (_GIT_IGNORED_RETURNCODE, _GIT_NOT_IGNORED_RETURNCODE):
            logger.debug("git check-ignore failed for %s: %s", rel_path, result.stderr)
        return result.returncode == _GIT_IGNORED_RETURNCODE

    def _deploy_explicitly_disabled(self, project_root: Path) -> bool:
        """True only when ``ccy.deploy_supervisor`` is explicitly ``false`` in config.

        An absent key (``None``) still deploys+arms on upgrade, so it is NOT an
        inconsistency. Only an explicit ``false`` contradicts an armed, present
        supervisor: the installer returns early on ``false`` and will never
        refresh ``claude-supervise.py`` again, leaving the project on a stale
        supervisor. A missing/unparseable config never raises a false alarm.
        """
        config_path = project_root.joinpath(*_CONFIG_REL_PARTS)
        try:
            config = Config.load_or_default(config_path)
        except (OSError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unreadable config means the ccy deploy cannot be shown to be missing, so no warning is raised (False); config errors are reported on their own path",
                level=logging.DEBUG,
            )
            return False
        return config.ccy.deploy_supervisor is False

    # ------------------------------------------------------------------
    # Stale-supervisor detection (Plan 00164 Phase 3)
    # ------------------------------------------------------------------

    # These four delegate to the shared ``ccy_supervisor`` util (Plan 00283 DRY
    # extraction): the ``standing_authorisations`` channel router needs the same
    # liveness/arming logic, so it lives in one place. Kept as thin instance
    # methods because existing tests call and patch them on the handler.

    def _daemon_untracked_dir(self, project_root: Path) -> Path:
        """Resolve the daemon untracked dir (install-mode-aware) from the root."""
        return ccy_supervisor.daemon_untracked_dir(project_root)

    def _hash_supervisor_source(self, path: Path) -> str:
        """Short sha256 fingerprint of ``path`` — MUST match the supervisor's."""
        return ccy_supervisor.hash_supervisor_source(path)

    def _pid_alive(self, pid: object) -> bool:
        """Return True iff ``pid`` is a live process we can see."""
        return ccy_supervisor.pid_alive(pid)

    def _read_supervisor_status(self, project_root: Path) -> dict[str, Any]:
        """Read the running supervisor's status file (empty dict when absent)."""
        return ccy_supervisor.read_supervisor_status(project_root)

    def _parse_ondisk_version(self, script: Path) -> str:
        """Extract ``__version__`` from the on-disk supervisor (``?`` if absent)."""
        try:
            match = _VERSION_RE.search(script.read_text(encoding="utf-8"))
        except OSError as exc:
            logger.debug("Could not read supervisor for version parse: %s", exc)
            return "?"
        return match.group(1) if match else "?"

    def _check_supervisor_staleness(self, project_root: Path, ccy_dir: Path) -> list[str]:
        """Return advisory lines when the RUNNING supervisor is behind on-disk.

        Silent (empty list) unless: the script exists, a status file names a
        LIVE supervisor process, and that process's recorded source fingerprint
        differs from the on-disk script. Using a content fingerprint (not just
        the version string) means a dev edit between releases is caught too.
        """
        script = ccy_dir / _SUPERVISOR_SCRIPT_NAME
        if not script.is_file():
            return []  # missing script is handled by _find_problems

        status = self._read_supervisor_status(project_root)
        if not status:
            return []  # no supervisor has advertised itself

        if not self._pid_alive(status.get("pid")):
            return []  # advertised supervisor is not running — not a staleness concern

        running_hash = status.get("source_hash")
        if not isinstance(running_hash, str) or not running_hash:
            return []  # pre-Phase-3 supervisor with no fingerprint; nothing to compare

        ondisk_hash = self._hash_supervisor_source(script)
        if running_hash == ondisk_hash:
            return []  # up to date

        running_version = status.get("version", "?")
        ondisk_version = self._parse_ondisk_version(script)
        return [
            "🔄 CCY SUPERVISOR OUTDATED — restart ccy to load the new supervisor",
            "",
            f"The running ccy supervisor is v{running_version} (source {running_hash}), but a "
            f"NEWER supervisor is on disk: v{ondisk_version} (source {ondisk_hash}). A daemon "
            "upgrade replaced claude-supervise.py, but the live process keeps running the old "
            "code until ccy is relaunched.",
            "",
            "Fix: exit this ccy session and start a new one so the wrapper re-execs the updated "
            "supervisor. (Nothing is broken meanwhile — the old supervisor keeps working.)",
        ]

    def _launcher_prefix_problem(
        self, prefix: ccy_supervisor.LauncherPrefix, env_rel: str, launcher_rel: str
    ) -> str:
        """Describe a command word in front of the launcher, and how to fix it."""
        shell = ccy_supervisor.SHELL_INTERPRETER
        fix = (
            f"Fix: use `{shell} {launcher_rel}` (or no prefix, if the file is executable) in "
            "CCY_CLAUDE_WRAPPER"
        )
        if not prefix.is_python:
            return (
                f"{env_rel} runs the {_LAUNCHER_NAME} launcher under `{prefix.word}`, whose "
                "value cannot be checked here. The launcher is a sh script, so if that "
                "variable names a Python it fails with a SyntaxError and Claude Code cannot "
                f"start. {fix}, and set CCY_PYTHON to choose the Python."
            )
        repair = (
            "a daemon upgrade repairs the line"
            if prefix.upgrade_repairs
            else "a daemon upgrade leaves this line alone, so change it by hand"
        )
        return (
            f"{env_rel} runs the {_LAUNCHER_NAME} launcher under `{prefix.word}`, but the "
            "launcher is a sh script: Python fails on it with a SyntaxError and Claude "
            f"Code cannot start. {fix}; {repair}."
        )

    def _find_problems(self, project_root: Path, ccy_dir: Path) -> list[str]:
        """Return a list of brick-risk problem descriptions (empty when healthy)."""
        problems: list[str] = []
        script = ccy_dir / _SUPERVISOR_SCRIPT_NAME
        script_rel = f"{_CCY_DIR_PARTS[0]}/{_CCY_DIR_PARTS[1]}/{_SUPERVISOR_SCRIPT_NAME}"
        env_rel = f"{_CCY_DIR_PARTS[0]}/{_CCY_DIR_PARTS[1]}/{_CCY_ENV_NAME}"
        config_rel = f"{_CONFIG_REL_PARTS[0]}/{_CONFIG_REL_PARTS[1]}"

        if self._deploy_explicitly_disabled(project_root):
            problems.append(
                f"ccy.deploy_supervisor is FALSE in {config_rel}, but the supervisor is "
                "armed and present — the installer skips deploy on `false`, so daemon "
                "upgrades will NEVER refresh claude-supervise.py and this project will "
                "run an increasingly stale supervisor. Fix: set ccy.deploy_supervisor: "
                "true (or, if you truly want it off, disarm CCY_CLAUDE_WRAPPER in ccy.env)."
            )

        if not script.is_file():
            problems.append(
                f"{script_rel} is MISSING — the ccy launcher will fail to exec the "
                "supervisor. Redeploy it (daemon upgrade) or restore it from git."
            )
        elif not os.access(script, os.X_OK):
            problems.append(
                f"{script_rel} is not executable — the launcher's `exec` will fail. "
                f"Fix: chmod +x {script_rel}"
            )

        env_path = ccy_dir / _CCY_ENV_NAME
        launcher = ccy_dir / _LAUNCHER_NAME
        launcher_rel = f"{_CCY_DIR_PARTS[0]}/{_CCY_DIR_PARTS[1]}/{_LAUNCHER_NAME}"
        tracked_rels = [script_rel, env_rel]
        bare_lines = ccy_supervisor.bare_script_lines(env_path)
        if bare_lines:
            left_alone = ccy_supervisor.bare_script_lines_left_alone(env_path)
            fix = f"run a daemon upgrade, which repoints CCY_CLAUDE_WRAPPER at {launcher_rel}"
            if left_alone:
                fix = (
                    "a daemon upgrade leaves these lines alone (Python options or a variable "
                    "stand before the script, or it is outside the deployed directory), so "
                    f"change them by hand to `{ccy_supervisor.SHELL_INTERPRETER} {launcher_rel}`: "
                    + " | ".join(left_alone)
                )
                if len(left_alone) < len(bare_lines):
                    fix += "; a daemon upgrade repoints the other lines"
            problems.append(
                f"{env_rel} execs claude-supervise.py directly, bypassing the {_LAUNCHER_NAME} "
                "launcher. On a system Python older than 3.11 the supervisor crashes at "
                f"import and Claude Code cannot start. Fix: {fix}."
            )
        prefix = ccy_supervisor.wrapper_prefix_before_launcher(env_path)
        if prefix is not None:
            problems.append(self._launcher_prefix_problem(prefix, env_rel, launcher_rel))
        if ccy_supervisor.wrapper_names_launcher(env_path):
            tracked_rels.append(launcher_rel)
            if not launcher.is_file():
                problems.append(
                    f"{launcher_rel} is MISSING — CCY_CLAUDE_WRAPPER execs it, so ccy cannot "
                    "start the wrapped claude. Redeploy it (daemon upgrade) or restore it from git."
                )
            elif not os.access(launcher, os.X_OK):
                problems.append(
                    f"{launcher_rel} is not executable — the launcher's `exec` will fail. "
                    f"Fix: chmod +x {launcher_rel}"
                )

        for rel in tracked_rels:
            if self._git_ignored(project_root, rel):
                problems.append(
                    f"{rel} is GIT-IGNORED — it will not be committed, so teammates "
                    "cloning the repo get a broken/half-configured supervisor. Fix: add "
                    f"a `!{Path(rel).name}` whitelist line in .claude/ccy/.gitignore and "
                    "commit the file (or `git add -f` it)."
                )
        return problems

    # ------------------------------------------------------------------
    # Handler protocol
    # ------------------------------------------------------------------

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return not is_resume_session(hook_input)

    @staticmethod
    def _is_startup_source(hook_input: dict[str, Any]) -> bool:
        """True for a startup session; an absent source is treated as startup."""
        source = hook_input.get(_SOURCE_FIELD)
        return source == _SOURCE_STARTUP if isinstance(source, str) else True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        project_root = self._get_project_root()
        if project_root is None:
            return AdvisoryResult(decision=Decision.ALLOW, context=[])

        ccy_dir = project_root.joinpath(*_CCY_DIR_PARTS)
        # Presence advisories fire once per session, not again on compact/clear.
        presence = (
            self._compaction_presence_lines(project_root, ccy_dir)
            if self._is_startup_source(hook_input)
            else []
        )
        if not ccy_dir.is_dir() or not self._is_armed(ccy_dir / _CCY_ENV_NAME):
            # Not armed → supervisor is inert; only the presence advisories apply.
            return AdvisoryResult(decision=Decision.ALLOW, context=presence)

        problems = self._find_problems(project_root, ccy_dir)
        stale_lines = self._check_supervisor_staleness(project_root, ccy_dir)

        context: list[str] = list(presence)
        if presence and (problems or stale_lines):
            context.append("")
        if problems:
            context += [
                "🚨 CCY SUPERVISOR MISCONFIGURED — armed but not properly set up",
                "",
                "The ccy supervisor is ARMED (ccy.env exports CCY_CLAUDE_WRAPPER), but:",
                "",
            ]
            context += [f"  ❌ {problem}" for problem in problems]
            context += [
                "",
                "An armed-but-broken supervisor can brick ccy launches for this project "
                "and for teammates. Fix the above, then commit the ccy files.",
            ]

        if stale_lines:
            if context:
                context.append("")
            context += stale_lines

        return AdvisoryResult(decision=Decision.ALLOW, context=context)

    def get_claude_md(self) -> str | None:
        return (
            "## ccy_supervisor_integrity — keep the ccy supervisor properly set up\n\n"
            "At session start this handler checks a ccy project (`.claude/ccy/`) whose "
            "supervisor is **armed** (`ccy.env` exports `CCY_CLAUDE_WRAPPER` referencing "
            "`claude-supervise.py`). It warns — never blocks — when the setup is "
            "brick-risky:\n\n"
            "- **`claude-supervise.py` missing** → the launcher's `exec` fails. Redeploy "
            "via a daemon upgrade or restore from git.\n"
            "- **not executable** → `chmod +x .claude/ccy/claude-supervise.py`.\n"
            "- **git-ignored** → it won't be committed; teammates get a broken supervisor. "
            "Add a `!claude-supervise.py` / `!ccy.env` whitelist line to "
            "`.claude/ccy/.gitignore` and commit the files.\n"
            "- **`claude-supervise` launcher missing, not executable or git-ignored** → "
            "`CCY_CLAUDE_WRAPPER` execs this shell launcher, which picks a Python >= 3.11 "
            "(or starts claude unsupervised with a warning). Same fixes as the script.\n"
            "- **wrapper still execs `claude-supervise.py` directly** → on a system Python "
            "older than 3.11 Claude Code cannot start; a daemon upgrade repoints it at "
            "the launcher, unless Python options or a variable stand before the script or "
            "it is outside the deployed directory, which must be fixed by hand.\n"
            "- **wrapper runs the launcher under a Python interpreter** (`python3 "
            ".claude/ccy/claude-supervise`) → the launcher is a sh script, so Python dies "
            "with a SyntaxError; use `sh .claude/ccy/claude-supervise` or no prefix (a "
            "daemon upgrade repairs a plain interpreter word before the deployed launcher, "
            "but not one with Python options or a launcher elsewhere). A variable such as "
            "`$PY` in front of the launcher is reported as unverifiable.\n"
            "- **`ccy.deploy_supervisor: false` while armed+present** → the installer "
            "skips deploy on `false`, so upgrades never refresh `claude-supervise.py` and "
            "the project runs an increasingly stale supervisor. Set it to `true` (or "
            "disarm `CCY_CLAUDE_WRAPPER` if you truly want it off).\n\n"
            "It also detects a **stale running supervisor** (Plan 00164): when a daemon "
            "upgrade has put a NEWER `claude-supervise.py` on disk than the live process "
            "(compared by source fingerprint, not just version), it advises restarting ccy "
            "so the wrapper re-execs the updated supervisor. Nothing is broken meanwhile — "
            "the old supervisor keeps working until the session is relaunched.\n\n"
            "Presence-only compaction advisories (never a block, no numeric ceiling): it "
            "also warns when neither the `autoCompactWindow` setting (project "
            "`.claude/settings.json` / `settings.local.json`, or user `~/.claude/settings.json`) nor "
            "`CLAUDE_CODE_AUTO_COMPACT_WINDOW` is set, and, in a ccy session (`CCY_HOST_HOSTNAME` set), "
            "on startup only, when the project has no `.claude/ccy/` supervisor files or they are not armed "
            "(fix: `ccy.deploy_supervisor: true`, daemon upgrade or install, commit).\n\n"
            "When you see this alert, fix the listed item(s) and commit the ccy files so "
            "the supervisor works for everyone."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="ccy supervisor integrity - silent when not a ccy project",
                command='echo "test"',
                description=(
                    "Verifies the ccy supervisor integrity check runs on new sessions "
                    "and stays silent in a non-ccy project (no .claude/ccy/ directory)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Advisory handler - warns but does not block",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session only)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
