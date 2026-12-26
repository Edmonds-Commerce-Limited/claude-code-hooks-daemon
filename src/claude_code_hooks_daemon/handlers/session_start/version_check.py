"""Version check handler for SessionStart events.

Checks if the daemon is up-to-date with the latest GitHub release on new sessions only.
Uses 1-day cache to avoid excessive git operations.
"""

import json
import logging
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    Timeout,
)
from claude_code_hooks_daemon.core import AdvisoryResult, ProjectContext
from claude_code_hooks_daemon.core.handler_bases import SessionStartHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.daemon.metadata import read_daemon_metadata
from claude_code_hooks_daemon.install.background_sync import (
    SyncStatus,
    log_path,
    read_sync_record,
)
from claude_code_hooks_daemon.install.expected_version import read_expected_version
from claude_code_hooks_daemon.install.install_stamp import InstallStamp, read_install_stamp
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.deployed_version import read_installed_source_version
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.remote_refs import list_remote_refs
from claude_code_hooks_daemon.utils.session_helpers import is_resume_session
from claude_code_hooks_daemon.version import __version__

if TYPE_CHECKING:
    from claude_code_hooks_daemon.install.auto_upgrade import Eligibility

logger = logging.getLogger(__name__)

#: Our own repo — ls-remote reads its tags to detect an available upgrade.
_GITHUB_REPO_URL: Final[str] = (
    "https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon.git"
)

#: ``run_git`` needs a cwd for ``-C``, and the filesystem root is used rather than
#: ``Path.cwd()`` because a process whose working directory has been DELETED makes
#: ``Path.cwd()`` raise ``FileNotFoundError`` — a state this daemon can create for
#: itself, since it makes and removes worktrees. That raise would escape a handler
#: documented as unable to raise (Plan 00248 F3). The root always exists.
#:
#: The cwd is NOT immaterial, which is what this comment used to claim (Plan 00253
#: finding E). ``git -C <dir>`` selects which repo-local config applies, and
#: ``ls-remote`` reads ``url.<base>.insteadOf``, ``http.proxy``, ``http.sslCAInfo``
#: and ``credential.*`` from it — so running at the root deliberately BYPASSES any
#: repo-local remote configuration. That is the intended trade here: the URL is a
#: fixed, known-external one (this project's own GitHub repo), and a client's
#: repo-local ``insteadOf`` almost always redirects ITS dependencies rather than
#: this repo, so honouring it would be as likely to send the check to a mirror that
#: has no such repository. Proxy and CA settings that genuinely need to apply are
#: conventionally global or system, and those are still read. The cost of the trade
#: is real but bounded: a project whose repo-local config is load-bearing for
#: github.com gets no upgrade advisory rather than a wrong one.
_REMOTE_ONLY_CWD: Final[Path] = Path("/")

#: The tracked script, in the project's .claude/, that syncs the clone.
_PROVISION_SCRIPT_NAME: Final[str] = "provision.sh"
_RESTART_COMMAND: Final[str] = ".claude/hooks-daemon/bin/hooks-daemon restart"

_DEFAULT_CACHE_TTL_HOURS: Final[int] = 24

#: The branch-tip answer has its own cache file: the release cache is read as
#: "up to date" whenever it holds no ``is_outdated``, which a tip entry never has.
_CACHE_FILENAME: Final[str] = "version_check_cache.json"
_TIP_CACHE_FILENAME: Final[str] = "version_check_tip_cache.json"

#: A failed or empty listing is cached too, but briefly: long enough that an
#: offline machine does not wait at every session start, short enough that the
#: network coming back is noticed within the hour.
_NEGATIVE_TTL_SECONDS: Final[int] = 3600

_TIP_KIND_TIP: Final[str] = "tip"
_TIP_KIND_TAG: Final[str] = "tag"
_TIP_KIND_ABSENT: Final[str] = "absent"
_TIP_KIND_UNREAD: Final[str] = "unread"
_TIP_KINDS: Final[frozenset[str]] = frozenset(
    {_TIP_KIND_TIP, _TIP_KIND_TAG, _TIP_KIND_ABSENT, _TIP_KIND_UNREAD}
)


@dataclass(frozen=True)
class _TipLookup:
    """What the remote said about the tracked ref (``sha`` is set only for a branch tip)."""

    kind: str
    sha: str | None


_FULL_SHA_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{40}$")
_SHORT_SHA_LENGTH: Final[int] = 7
_SECONDS_PER_HOUR: Final[int] = 3600


class VersionCheckHandler(SessionStartHandlerBase):
    """Check daemon version against latest GitHub release on new sessions.

    Only runs on new sessions (not resume) to avoid annoying users.
    Caches result for 24 hours to minimize git overhead.
    """

    CACHE_TTL_SECONDS = 86400  # 24 hours

    def __init__(self) -> None:
        """Initialize handler."""
        super().__init__(
            handler_id=HandlerID.VERSION_CHECK,
            priority=Priority.VERSION_CHECK,
            terminal=False,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.ADVISORY,
                HandlerTag.NON_TERMINAL,
            ],
        )

        self.config: dict[str, Any] = {"enabled": True}
        # Injected by the registry as self._cache_ttl_hours (Plan 00466 N17:
        # it was read from a configure() dict production never fills).
        self._cache_ttl_hours: object = _DEFAULT_CACHE_TTL_HOURS

    def configure(self, config: dict[str, Any]) -> None:
        """Apply configuration."""
        self.config.update(config)

    def _get_cache_file(self, *, tip: bool = False) -> Path:
        """Get path to the version check cache file (``tip``: the branch-tip one)."""
        name = _TIP_CACHE_FILENAME if tip else _CACHE_FILENAME
        try:
            cache_dir = ProjectContext.daemon_untracked_dir()
            return cache_dir / name
        except (OSError, RuntimeError):
            # Fallback to project-relative untracked dir (avoid /tmp per B108)
            fallback = Path.cwd() / "untracked"
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback / name

    def _cache_ttl_seconds(self) -> int:
        """The cache lifetime in seconds; a TTL that is not a whole number of hours is the default."""
        ttl_hours = self._cache_ttl_hours
        if isinstance(ttl_hours, int | float | str):
            try:
                return int(ttl_hours) * _SECONDS_PER_HOUR
            except (ValueError, OverflowError) as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="version_check cache_ttl_hours is not a whole number; the default TTL applies",
                )
        return _DEFAULT_CACHE_TTL_HOURS * _SECONDS_PER_HOUR

    def _is_cache_valid(self, cache_file: Path) -> bool:
        """Check if cache file exists and is not expired."""
        if not cache_file.exists():
            return False

        try:
            with open(cache_file) as f:
                cache_data = json.load(f)

            cached_at = float(cache_data.get("cached_at", 0))
            return bool((time.time() - cached_at) < self._cache_ttl_seconds())
        except (OSError, json.JSONDecodeError, ValueError, KeyError):
            return False

    def _get_cached_result(self, cache_file: Path) -> dict[str, Any] | None:
        """Read cached version check result."""
        try:
            with open(cache_file) as f:
                data: dict[str, Any] = json.load(f)
                return data
        except (OSError, json.JSONDecodeError):
            return None

    def _write_cache(self, cache_file: Path, data: dict[str, Any]) -> None:
        """Write version check result to cache."""
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            with open(cache_file, "w") as f:
                json.dump(data, f)
        except (OSError, TypeError) as e:
            log_and_continue(
                logger,
                e,
                reason="an unwritable version cache only means the upstream check is repeated at the next session start; the result for this session is already computed",
                level=logging.DEBUG,
            )

    def _get_latest_version(self) -> str | None:
        """Get latest version tag from GitHub (git ls-remote).

        Returns:
            Latest version string (e.g., "2.7.0") or None if failed
        """
        # SECURITY: fixed argv, no shell, trusted URL (our own repository).
        # run_git never raises: an absent git binary or a timeout comes back as
        # a non-zero returncode with the reason in stderr, so there is nothing
        # left to catch here. That is only true while nothing else in this
        # function can raise either — see _REMOTE_ONLY_CWD for why the cwd is not
        # `Path.cwd()`, and for what running at the root deliberately bypasses.
        result = run_git(
            _REMOTE_ONLY_CWD,
            "ls-remote",
            "--tags",
            "--refs",
            "--sort=-v:refname",
            _GITHUB_REPO_URL,
            timeout=Timeout.VERSION_CHECK,
        )

        if result.returncode != 0:
            logger.debug("git ls-remote failed: %s", result.stderr)
            return None

        # Parse output: "hash refs/tags/vX.Y.Z"
        # Get first line (latest version)
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2:
                tag = parts[1].split("/")[-1]  # refs/tags/v2.7.0 -> v2.7.0
                if tag.startswith("v"):
                    return tag[1:]  # v2.7.0 -> 2.7.0
                return tag

        return None

    def matches(self, hook_input: dict[str, Any] | None) -> bool:
        """Check if handler should run.

        Only runs on NEW SessionStart events (not resume).
        """
        if not hook_input or not isinstance(hook_input, dict):
            return False

        if not self.config.get("enabled", True):
            return False

        event_name = hook_input.get(HookInputField.HOOK_EVENT_NAME)
        if event_name != "SessionStart":
            return False

        # The update advisory is for new sessions only. Version drift (the tracked
        # daemon.expected_version names another version than the one running) is
        # reported on a resumed session too: a pull between sessions is exactly
        # when it appears, and a resume is how that session comes back.
        if is_resume_session(hook_input):
            return self._expected_drift() is not None
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """The version advisory, led by a word on a config ahead of the pinned release."""
        result = self._version_result()
        ahead = self._config_ahead_lines()
        if ahead:
            result.context = [*ahead, *([""] if result.context else []), *result.context]
        return result

    @staticmethod
    def _config_ahead_lines() -> list[str]:
        """The keys in the working tree's config the pinned daemon refuses (Plan 00645).

        Nothing in the daemon's own repository, which pins no release.
        """
        # Loaded here, not when the handler is registered (startup budget).
        from claude_code_hooks_daemon.config.pin_report import ahead_lines, report_on

        try:
            if ProjectContext.self_install_mode():
                return []
            text = ProjectContext.config_path().read_text(encoding="utf-8")
        except (RuntimeError, OSError, UnicodeDecodeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "a config that cannot be read is reported by config validation; there is "
                    "nothing here to compare with the pinned release"
                ),
                level=logging.DEBUG,
            )
            return []
        return ahead_lines(report_on(text))

    def _version_result(self) -> AdvisoryResult:
        """Check daemon version and advise upgrade if outdated.

        Returns:
            AdvisoryResult with upgrade notice if outdated, empty if up-to-date
        """
        try:
            # Plan 00291: a guarded branch install is flagged on EVERY new
            # session, before the cache or the network can answer "up to
            # date" -- it is not a release, so there is no version to be
            # current against. Read from the running venv's stamp.
            stamp = read_install_stamp()
            if stamp is not None and stamp.is_branch_install:
                return AdvisoryResult(
                    decision=Decision.ALLOW,
                    reason=None,
                    context=self._branch_install_context(stamp) + self._tracked_ref_lines(),
                )

            # Plan 00477 Task 5.1: the project expects another version than the
            # one running. Local facts only, so it too is answered before the
            # cache or the network, and says nothing about "latest".
            expected = self._expected_drift()
            if expected is not None:
                return AdvisoryResult(
                    decision=Decision.ALLOW, reason=None, context=self._drift_context(expected)
                )

            cache_file = self._get_cache_file()

            # Check cache first
            if self._is_cache_valid(cache_file):
                cached = self._get_cached_result(cache_file)
                if cached and not cached.get("is_outdated", False):
                    # Cache says we're up to date
                    return AdvisoryResult(decision=Decision.ALLOW, reason=None, context=[])

            # Fetch latest version
            latest_version = self._get_latest_version()

            if latest_version is None:
                # Failed to check - fail silently
                logger.debug("Could not check daemon version")
                return AdvisoryResult(decision=Decision.ALLOW, reason=None, context=[])

            # Compare versions
            current = __version__
            is_outdated = self._compare_versions(current, latest_version)

            # Cache result
            cache_data = {
                "cached_at": time.time(),
                "current_version": current,
                "latest_version": latest_version,
                "is_outdated": is_outdated,
            }
            self._write_cache(cache_file, cache_data)

            if not is_outdated:
                # Up to date - no message
                return AdvisoryResult(decision=Decision.ALLOW, reason=None, context=[])

            return AdvisoryResult(
                decision=Decision.ALLOW,
                reason=None,
                context=self._outdated_context(current, latest_version),
            )

        except Exception as e:
            logger.error("Version check failed: %s", e, exc_info=True)
            return AdvisoryResult(decision=Decision.ALLOW, reason=None, context=[])

    def _auto_upgrade_eligibility(self, current: str, latest: str) -> "Eligibility | None":
        """The pre-check verdict, or None when the project has not opted in.

        An opt-in that cannot be read is no opt-in (None: today's wording). For
        a project that did opt in, "cannot tell" (its context cannot be read)
        is a refusal that says so: it never invites, and the reader sees why.
        """
        if not self._project_opted_in():
            return None
        # Loaded when an upgrade is judged, not when the handler is registered (startup budget).
        from claude_code_hooks_daemon.install.auto_upgrade import Eligibility, check_eligibility

        try:
            return check_eligibility(
                installed=current,
                latest=latest,
                authorised=True,
                self_install=ProjectContext.self_install_mode(),
                project_root=ProjectContext.project_root(),
                untracked_dir=ProjectContext.daemon_untracked_dir(),
                daemon_dir=ProjectContext.project_root() / ".claude" / "hooks-daemon",
            )
        except (RuntimeError, OSError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "an opted-in project whose context cannot be read gives nothing to "
                    "judge an automatic upgrade against, so it is refused with that reason"
                ),
                level=logging.DEBUG,
            )
            return Eligibility(
                eligible=False,
                reasons=[f"the project's context cannot be read ({exc})"],
            )

    @staticmethod
    def _project_opted_in() -> bool:
        """Whether this project's config opts in to ``daemon-auto-upgrade``.

        The same contract as ``project_authorises_auto_upgrade`` one step
        earlier: a config path that cannot be resolved holds no opt-in, so the
        answer is False, logged with that reason.
        """
        try:
            config_path = ProjectContext.config_path()
        except (RuntimeError, OSError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "without a project config there is no opt-in to daemon-auto-upgrade, "
                    "so the advisory keeps its ordinary wording"
                ),
                level=logging.DEBUG,
            )
            return False
        from claude_code_hooks_daemon.install.auto_upgrade import project_authorises_auto_upgrade

        return project_authorises_auto_upgrade(config_path)

    def _outdated_context(self, current: str, latest: str) -> list[str]:
        """The advisory for a daemon older than the latest release (Plan 00625).

        Authorised and eligible: tells the agent to run the unattended upgrade
        now. Authorised but refused: today's wording plus why it is not
        automatic. Not authorised: today's wording unchanged.
        """
        header = f"📦 Hooks daemon update available: v{current} → v{latest}"
        verdict = self._auto_upgrade_eligibility(current, latest)
        if verdict is not None and verdict.eligible:
            return [
                header,
                "",
                "AUTO-UPGRADE AUTHORISED: run the hooks-daemon skill upgrade with "
                "--unattended now (Skill tool: skill=hooks-daemon, args=upgrade --unattended), "
                "then finish the skill's steps.",
                "This project's standing authorisation (daemon-auto-upgrade) covers it; the "
                "upgrade stops and changes nothing if a person is needed. To switch it off, "
                "list {id: daemon-auto-upgrade, enabled: false} under "
                "handlers.user_prompt_submit.standing_authorisations.options.authorisations "
                "in .claude/hooks-daemon.yaml.",
                "",
                "💡 New features and fixes available in the latest version.",
            ]
        context = [
            header,
            "",
            "To upgrade, use the hooks-daemon skill to upgrade "
            "(Skill tool: skill=hooks-daemon, args=upgrade).",
            "It fetches the latest upgrade script, runs it, reconciles project",
            "docs, and commits the result atomically — no manual steps needed.",
            "",
            "💡 New features and fixes available in the latest version.",
        ]
        if verdict is not None:
            context += ["", f"Not automatic: {'; '.join(verdict.reasons)}."]
            if verdict.attempted:
                context.append(
                    f"It is not retried until a newer release than v{latest} is published; "
                    "a person can still upgrade to it with the command above."
                )
        return context

    def _expected_drift(self) -> str | None:
        """The version the project expects, when the running daemon is not it.

        None (no drift) when the version matches, when ``daemon.expected_version``
        is absent or invalid (a branch install never writes it; an invalid value
        is reported by config validation), in the daemon's own repository, and on
        a branch install, which has its own advisory. Starts nothing.
        """
        stamp = read_install_stamp()
        if stamp is not None and stamp.is_branch_install:
            return None
        try:
            if ProjectContext.self_install_mode():
                return None
            expected = read_expected_version(ProjectContext.config_path())
            if expected is not None and expected != __version__:
                return expected
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "ProjectContext is not initialised, so there is no expected version to "
                    "compare the running daemon with, and no drift is reported"
                ),
                level=logging.DEBUG,
            )
        except (OSError, ValueError) as exc:
            # A config that cannot be read or parsed is reported by config
            # validation; this advisory must not guess at what it said.
            log_and_continue(
                logger,
                exc,
                reason=(
                    "Version drift check skipped: a config that cannot be read or parsed is "
                    "reported by config validation, and this advisory must not guess at what "
                    "it said, so no drift is reported"
                ),
            )
        return None

    def _drift_context(self, expected: str) -> list[str]:
        """The notice for a running daemon that is not the version the project expects.

        For an UPGRADE in a project carrying the tracked ``provision.sh``, the
        session-start forwarder has started the sync in the background (Plan
        00477 Task 5.2); this reports it, and its outcome at every later session
        start. A downgrade is never synced automatically: the notice names what a
        human runs. A clone that is already at the expected version needs only a
        restart of the daemon, whichever environment synced it (GitHub #1173).
        """
        on_disk = read_installed_source_version(ProjectContext.daemon_untracked_dir().parent)
        if on_disk == expected:
            return self._old_process_lines(expected)
        is_upgrade = self._compare_versions(__version__, expected)
        direction = "UPGRADE" if is_upgrade else "DOWNGRADE"
        installed = (
            f"Installed and running: v{__version__}."
            if on_disk is None or on_disk == __version__
            else f"Running: v{__version__}; the clone on disk is at v{on_disk}."
        )
        lines = [
            f"⚠️  HOOKS DAEMON VERSION DRIFT: running v{__version__}, "
            f"this project expects v{expected} ({direction})",
            "",
            f"Expected version: v{expected} (daemon.expected_version in .claude/hooks-daemon.yaml).",
            f"{installed} The clone under .claude/hooks-daemon/ is "
            "gitignored and per-checkout, so a pull that changes the expected version does "
            "not change it.",
        ]
        if not is_upgrade:
            lines += [
                "",
                f"This is a DOWNGRADE: v{expected} is OLDER than the installed v{__version__}. "
                "Confirm it is intended (the commit may have been made from an older "
                "checkout) before syncing; if it is not, correct daemon.expected_version.",
            ]
        provision_script = ProjectContext.config_dir() / _PROVISION_SCRIPT_NAME
        background = is_upgrade and provision_script.is_file()
        if background:
            lines += self._background_sync_lines(expected)
        lines += [
            "",
            "A restart cannot fix this: it runs the version of the clone on disk.",
            ("TO SYNC BY HAND" if background else "TO SYNC")
            + ", a person or an agent runs, from the project root: bash .claude/provision.sh",
            f"Provision checks out exactly v{expected}, runs that release's pre-deploy gate "
            "(which stops first to have the upgrade guides read), rebuilds the venv and "
            "restarts the daemon. It refuses a clone with local changes, and a failed sync "
            f"puts v{__version__} back.",
        ]
        if not background:
            lines.append(
                "Nothing has been changed: a downgrade, or a project without "
                ".claude/provision.sh, is never synced automatically."
            )
        lines += [
            "To move the PROJECT to another version instead (and change "
            "daemon.expected_version), use the hooks-daemon skill to upgrade "
            "(Skill tool: skill=hooks-daemon, args=upgrade <version>).",
        ]
        return lines

    @staticmethod
    def _old_process_lines(expected: str) -> list[str]:
        """The notice for a clone at ``expected`` that an older process still serves."""
        return [
            f"⚠️  HOOKS DAEMON NEEDS A RESTART: running v{__version__}, "
            f"this project expects v{expected}",
            "",
            f"The clone on disk is already at v{expected}, so there is nothing to sync. Only this "
            f"daemon process is from before the change; it keeps serving v{__version__} until it "
            "is restarted.",
            f"Restart it: {_RESTART_COMMAND}",
        ]

    @staticmethod
    def _background_sync_lines(expected: str) -> list[str]:
        """Report the background sync to ``expected``: started, under way, or its outcome.

        The tracked session-start forwarder starts ``provision.sh --background``
        detached, in shell, at every session start; this handler starts nothing.
        The state file that sync writes is read back here at every session start
        until the running version matches.
        """
        untracked = ProjectContext.daemon_untracked_dir()
        record = read_sync_record(untracked, expected)
        running = __version__
        if record is None:
            return [
                "",
                f"🔄 BACKGROUND SYNC LAUNCHED: this session start ran provision to bring "
                f"the daemon to v{expected}, outside the hook "
                f"(log: {log_path(untracked, expected)}).",
                f"v{running} keeps serving until the new daemon is ready; the sync then "
                f"restarts it at v{expected}. Nothing to do now: if the sync fails, every "
                "session start says so, with the command to run.",
                "It has recorded nothing yet. It ends without a record, and a later session start "
                "tries again, when another update holds the lock or no daemon runs from the clone.",
            ]
        if record.status is SyncStatus.RUNNING:
            return [
                "",
                f"🔄 BACKGROUND SYNC TO v{expected} UNDER WAY (pid {record.pid}, log: "
                f"{record.log_path}). v{running} keeps serving until it restarts the daemon.",
            ]
        retry = (
            f"Log: {record.log_path}. It is not retried automatically; to have it retried "
            f"in the background, delete {record.state_path} and start a new session."
        )
        if record.status is SyncStatus.NEEDS_READING:
            return [
                "",
                f"⛔ BACKGROUND SYNC TO v{expected} STOPPED: {record.detail}.",
                f"v{running} is still running. Run bash .claude/provision.sh by hand: it lists "
                "the upgrade guides to read and prints the --skip-reading-confirmation=<digest> "
                "flag to re-run it with once they are read.",
                retry,
            ]
        if record.status is SyncStatus.SYNCED:
            return [
                "",
                f"⛔ BACKGROUND SYNC TO v{expected} recorded success, yet this daemon still "
                f"runs v{running}. Restart it: {_RESTART_COMMAND}",
                retry,
            ]
        return [
            "",
            f"⛔ BACKGROUND SYNC TO v{expected} FAILED: {record.detail}",
            f"v{running} is still running and serving. Sync by hand with the command below; "
            "it reports the same failure in full.",
            retry,
        ]

    @staticmethod
    def _branch_install_context(stamp: InstallStamp) -> list[str]:
        """The advisory a branch install gets every new session."""
        return [
            f"⚠️  Hooks daemon NON-RELEASE install: {stamp.raw} (tracking '{stamp.ref}')",
            "",
            "This install is not a release and is never reported as current.",
            "It has no rollback guarantee and no upgrade-guide coverage until the",
            "release that contains it ships. Reinstall from a release tag before",
            "relying on it (Skill tool: skill=hooks-daemon, args=upgrade).",
        ]

    def _tracked_ref_lines(self) -> list[str]:
        """Whether the ref this install tracks has moved, and the way back.

        One cached, time-bounded listing of the tracked branch, only for a branch
        install that recorded its ref. A pinned full sha never moves, so it makes
        no call; a listing that fails is "not checked", never "current".
        """
        meta = read_daemon_metadata(Path(sys.prefix))
        if meta is None or meta.tracked_ref is None or meta.tracked_sha is None:
            return [
                "",
                "Tracked ref: not checked (this install recorded no ref; re-run the "
                "upgrade that installed it to record one).",
            ]
        ref, installed = meta.tracked_ref, meta.tracked_sha
        short = installed[:_SHORT_SHA_LENGTH]
        lines = [""]
        if _FULL_SHA_RE.fullmatch(ref):
            lines.append(f"Pinned to commit {ref[:_SHORT_SHA_LENGTH]}; a pin never moves.")
        else:
            lookup = self._remote_tip(ref, installed)
            tip = lookup.sha
            if lookup.kind == _TIP_KIND_TAG:
                lines.append(
                    f"Tracked ref {ref} is a tag, not a branch: it does not move, "
                    "so there is nothing to follow."
                )
            elif lookup.kind == _TIP_KIND_ABSENT:
                lines.append(
                    f"Tracked ref {ref}: not checked (the remote has no branch or tag by that name)."
                )
            elif tip is None:
                lines.append(f"Tracked ref {ref}: not checked (the remote could not be read).")
            elif tip == installed:
                lines.append(f"Tracked ref {ref} has not moved since {short}.")
            else:
                lines.append(
                    f"tracked ref {ref} moved {short}..{tip[:_SHORT_SHA_LENGTH]}; "
                    f"re-run the guarded install you used for {ref} to follow it."
                )
        back = meta.last_release_tag or "the latest release"
        lines.append(
            f"To return to {back} in one step: "
            'bash .claude/hooks-daemon/scripts/upgrade.sh --project-root "$PWD" --release '
            "(Skill tool: skill=hooks-daemon, args=upgrade --release)."
        )
        return lines

    def _cached_tip(self, cache_file: Path, ref: str, installed: str) -> _TipLookup | None:
        """The cached answer for ``ref`` as seen from ``installed``, or None when stale.

        An entry applies only to the install it was made for: after the install
        follows a move, the tip cached against the old commit would read as a
        move back. A good answer lives for the configured TTL, a failed or empty
        one for the shorter ``_NEGATIVE_TTL_SECONDS``.
        """
        cached = self._get_cached_result(cache_file)
        if (
            not cached
            or cached.get("tracked_ref") != ref
            or cached.get("installed_sha") != installed
        ):
            return None
        kind = cached.get("kind")
        sha = cached.get("remote_tip")
        if kind not in _TIP_KINDS or (kind == _TIP_KIND_TIP and not sha):
            return None
        ttl = self._cache_ttl_seconds() if kind == _TIP_KIND_TIP else _NEGATIVE_TTL_SECONDS
        cached_at = cached.get("cached_at")
        if not isinstance(cached_at, int | float):
            return None
        if time.time() - cached_at >= ttl:
            return None
        return _TipLookup(str(kind), str(sha) if sha else None)

    def _remote_tip(self, ref: str, installed: str) -> _TipLookup:
        """What the remote holds under ``ref``: a branch tip, a tag, nothing, or unread.

        One bounded listing of the branch and of a tag of that name (a tag is
        accepted by the install's fetch but never moves). Every outcome is
        cached, so an offline machine does not wait at each session start.
        """
        cache_file = self._get_cache_file(tip=True)
        cached_lookup = self._cached_tip(cache_file, ref, installed)
        if cached_lookup is not None:
            return cached_lookup
        head, tag = f"refs/heads/{ref}", f"refs/tags/{ref}"
        listing = list_remote_refs(
            _REMOTE_ONLY_CWD,
            _GITHUB_REPO_URL,
            patterns=(head, tag),
            timeout=Timeout.VERSION_CHECK,
        )
        if listing.failure is not None:
            logger.debug("tracked ref listing failed: %s", listing.failure)
            lookup = _TipLookup(_TIP_KIND_UNREAD, None)
        else:
            by_name = dict(listing.refs)
            if head in by_name:
                lookup = _TipLookup(_TIP_KIND_TIP, by_name[head])
            elif tag in by_name:
                lookup = _TipLookup(_TIP_KIND_TAG, None)
            else:
                lookup = _TipLookup(_TIP_KIND_ABSENT, None)
        self._write_cache(
            cache_file,
            {
                "cached_at": time.time(),
                "tracked_ref": ref,
                "installed_sha": installed,
                "kind": lookup.kind,
                "remote_tip": lookup.sha,
            },
        )
        return lookup

    def _compare_versions(self, current: str, latest: str) -> bool:
        """Compare semantic versions.

        Args:
            current: Current version (e.g., "2.6.1")
            latest: Latest version (e.g., "2.7.0")

        Returns:
            True if current < latest (outdated)
        """
        try:
            current_parts = [int(x) for x in current.split(".")]
            latest_parts = [int(x) for x in latest.split(".")]

            # Pad to same length
            while len(current_parts) < len(latest_parts):
                current_parts.append(0)
            while len(latest_parts) < len(current_parts):
                latest_parts.append(0)

            # Compare major.minor.patch
            return current_parts < latest_parts

        except (ValueError, AttributeError):
            # Parse error - assume not outdated
            return False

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
                title="version check handler test",
                command='echo "test"',
                description="Tests version check handler on new session",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r".*"],
                safety_notes="Advisory handler - provides version update notifications",
                test_type=TestType.CONTEXT,
                requires_event="SessionStart event (new session, not resume)",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
