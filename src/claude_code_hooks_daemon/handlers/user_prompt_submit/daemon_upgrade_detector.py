"""DaemonUpgradeDetectorHandler — a running daemon notices its own upgrade (Plan 00395).

A daemon loads its code once, at startup, and keeps serving it for the life
of the process. When a DIFFERENT session or process on the same filesystem
upgrades this project's installed daemon while this one keeps running, every
safety handler in THIS process is still the OLD version, and nothing said so
before this handler existed.

**The signal needs no startup bookkeeping.** The version this process loaded
is already in memory (``claude_code_hooks_daemon.version.__version__``); the
version currently INSTALLED is the ``__version__`` literal in the installed
source tree's ``version.py`` (Plan 00517), read through
``utils.deployed_version.read_installed_source_version``. It is parsed as
text, never imported: this process already holds its own ``__version__``.
A venv's ``.daemon-metadata.json`` ``daemon_version`` records which daemon
BUILT the venv, which is not the installed version, so it is not consulted.
Comparing the two on every UserPromptSubmit is cheap enough to need no gate,
and it is the moment an agent actually reads what the daemon says.

**Re-read, never remember.** ``version.py`` is read fresh on every
``handle()``, so a source upgraded underneath this process is seen on the next
prompt.

**Silent when nothing changed.** An advisory on every turn for a fact that
changes at most once per upgrade would be worse than the defect it reports.

**Never restarts anything.** The owner's standing ruling (Plans 00386/00389):
advise loudly, name the command, never self-restart or self-upgrade. This
handler runs INSIDE the daemon serving the very hook that triggered it, so a
self-restart would drop the response this session is waiting on.

**Dormant in self-install mode.** In self-install mode the daemon runs from
``src/`` in this very repository — there is no separately deployed clone for
another session to upgrade underneath it, and the in-session cases (an
uncommitted source edit) are already covered by ``daemon_restart_verifier``
and ``check-source-fresh`` (Plan 00371), a different tier this handler must
not re-solve. Read via ``self_install_reader`` (defaulting to
``ProjectContext.self_install_mode()``) rather than re-parsing
``daemon.self_install_mode`` out of ``hooks-daemon.yaml`` directly: no
existing handler-injection channel carries an arbitrary top-level
``DaemonConfig`` field onto a handler instance (only ``worktree``,
``plan_workflow`` and ``documentation`` get that treatment in
``HandlerRegistry.register_all``), and adding one would be exactly the
``DaemonController``/registry startup change this plan's design rules out.
The two values cannot drift apart in a daemon that started successfully:
``daemon/validation.py`` and ``install/client_validator.py`` both refuse to
start unless the declared config flag and the actual daemon-source-at-
project-root layout agree.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import BlockingResult, Decision
from claude_code_hooks_daemon.core.handler_bases import UserPromptSubmitHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
    daemon_root,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.deployed_version import read_installed_source_version
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.version import __version__

logger = logging.getLogger(__name__)

#: The lock ``scripts/upgrade.sh`` holds for a whole upgrade, restart included (#964).
UPGRADE_LOCK_NAME: Final = "hooks-daemon-upgrade.lock"
#: upgrade.sh's ``_UPGRADE_LOCK_EXPIRY_SECONDS``: its heartbeat refreshes the lock far
#: more often, so a lock older than this belongs to an upgrade that died.
UPGRADE_LOCK_EXPIRY_SECONDS: Final = 600


def upgrade_lock_path(project_root: Path) -> Path:
    """Where upgrade.sh takes its lock: the git common directory, else ``.claude/``."""
    common = run_git(project_root, "rev-parse", "--git-common-dir")
    if common.returncode == 0 and common.stdout.strip():
        directory = Path(common.stdout.strip())
        if not directory.is_absolute():
            directory = project_root / directory
        return directory.resolve() / UPGRADE_LOCK_NAME
    return project_root / ".claude" / UPGRADE_LOCK_NAME


def _upgrade_lock_of_project() -> Path | None:
    """The running project's upgrade lock path."""
    return upgrade_lock_path(ProjectContext.project_root())


class DaemonUpgradeDetectorHandler(UserPromptSubmitHandlerBase):
    """Advise when the INSTALLED daemon version has changed underneath this process."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DAEMON_UPGRADE_DETECTOR,
            priority=Priority.DAEMON_UPGRADE_DETECTOR,
            terminal=False,
            tags=[HandlerTag.ADVISORY, HandlerTag.NON_TERMINAL],
        )
        # Injection points for tests (mirrors ContractStalenessHandler's
        # self_install_reader/installed_version_reader pattern); production
        # reads the daemon's own cached self-install determination, the
        # daemon-root resolver and the version this process loaded.
        self.self_install_reader: Callable[[], bool] = ProjectContext.self_install_mode
        self.daemon_root_reader: Callable[[], Path] = daemon_root
        self.running_version_reader: Callable[[], str] = lambda: __version__
        self.upgrade_lock_reader: Callable[[], Path | None] = _upgrade_lock_of_project

    def is_dormant(self) -> bool:
        """Whether self-install mode makes this check meaningless here.

        Fails toward dormant (True) when the reader cannot even tell which
        install mode is running: an advisory that does not know its own
        precondition must not announce itself as active policy.
        """
        try:
            return self.self_install_reader()
        except RuntimeError:
            return True

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Run on every UserPromptSubmit turn, except when dormant."""
        return not self.is_dormant()

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Compare the installed daemon version against the one this process loaded."""
        installed = self._resolve_installed_daemon_version()
        if installed is None:
            return BlockingResult(decision=Decision.ALLOW, context=[])

        running = self.running_version_reader()
        if installed == running or self._upgrade_in_progress():
            return BlockingResult(decision=Decision.ALLOW, context=[])

        return BlockingResult(
            decision=Decision.ALLOW,
            context=[self._advisory(running=running, installed=installed)],
        )

    def _upgrade_in_progress(self) -> bool:
        """Whether upgrade.sh holds a live lock (#964): its own restart is coming.

        Between the upgrade writing the new files and restarting, the old daemon
        still serves prompts and would advise a restart the upgrade is about to do.
        Anything unreadable means no upgrade is known, so the advisory stands.
        """
        try:
            lock = self.upgrade_lock_reader()
            if lock is None:
                return False
            age = time.time() - lock.stat().st_mtime
        except FileNotFoundError as exc:
            log_and_continue(
                logger,
                exc,
                reason="daemon_upgrade_detector: no upgrade lock exists, so no upgrade is "
                "running and the version advisory stands",
                level=logging.DEBUG,
            )
            return False
        except (OSError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="daemon_upgrade_detector: the upgrade lock is unreadable, so no upgrade "
                "is known and the version advisory stands",
                level=logging.DEBUG,
            )
            return False
        return age < UPGRADE_LOCK_EXPIRY_SECONDS

    def _resolve_installed_daemon_version(self) -> str | None:
        """Return the CURRENTLY INSTALLED daemon's bare ``X.Y.Z`` version.

        None covers every "cannot tell" case — no project context yet, a
        missing or unreadable ``version.py``, no version literal in it — and
        every one of them means fail-open, never a block.
        """
        try:
            daemon_dir = self.daemon_root_reader()
        except RuntimeError:
            return None

        return read_installed_source_version(daemon_dir)

    @staticmethod
    def _advisory(*, running: str, installed: str) -> str:
        """The full remedy, in one message: what changed and how to fix it."""
        return (
            "DAEMON VERSION CHANGED UNDERNEATH THIS SESSION: this process "
            f"loaded v{running}, but the installed daemon is now v{installed} "
            "-- another session or process upgraded it while this one kept "
            "running with everything it loaded at startup, safety handlers "
            "included. Restart to pick it up: "
            + daemon_cli_command("restart")
            + ". Nothing restarts itself: this handler runs INSIDE the "
            "daemon serving this very hook, so a self-restart would drop "
            "the response you are about to receive."
        )

    def get_claude_md(self) -> str | None:
        """Document the standing check: silent by default, loud when it fires."""
        return (
            "## daemon_upgrade_detector — a running daemon notices its own upgrade\n"
            "\n"
            "A daemon loads its code once at startup and keeps serving it for "
            "the life of the process. If a DIFFERENT session or process on "
            "the same filesystem upgrades this project's installed daemon "
            "while this one keeps running, every safety handler in this "
            "process is still the OLD version.\n"
            "\n"
            "Checked on every user turn: the version this process loaded "
            "against the CURRENTLY INSTALLED version on disk (the installed "
            "source tree's `version.py`), re-read each time — never a value "
            "remembered from startup, and never a venv's "
            "`.daemon-metadata.json`, which records what built the venv. "
            "**Silent when they match** — an advisory "
            "on every turn for a fact that changes at most once per upgrade "
            "would be worse than the defect.\n"
            "\n"
            "When they differ, it names both versions and the restart "
            "command: " + daemon_cli_command_for_docs("restart") + ". "
            "ADVISORY ONLY, and never self-restarts: this handler runs "
            "INSIDE the daemon serving the very hook that triggered it, so "
            "restarting here would drop the response this session is "
            "waiting on.\n"
            "\n"
            "**Dormant in self-install mode** (this repository): there is "
            "no separately deployed clone for another session to upgrade "
            "underneath it here, and the in-session case (an uncommitted "
            "source edit) is already covered by "
            "`daemon_restart_verifier`/`check-source-fresh`. Relevant only "
            "to a CLIENT project with an installed `.claude/hooks-daemon/` "
            "clone.\n"
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="daemon-upgrade-detector — reports a version changed underneath it",
                command=(
                    "Submit a prompt while the installed source tree's "
                    "version.py names a different version than "
                    "claude_code_hooks_daemon.version.__version__"
                ),
                harness_cannot_produce=(
                    "This handler compares against the REAL installed source "
                    "tree's version.py, read fresh on every prompt -- the "
                    "harness has no way to make a live daemon's own "
                    "installation disagree with itself without actually "
                    "running a second install underneath it. Covered by "
                    "tests/unit/handlers/user_prompt_submit/"
                    "test_daemon_upgrade_detector.py, which writes a "
                    "version.py on disk and rewrites it between calls."
                ),
                description=(
                    "The UserPromptSubmit context contains a 'DAEMON VERSION "
                    "CHANGED UNDERNEATH THIS SESSION' block naming both "
                    "versions and the restart command; a matching version "
                    "produces no context at all."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"DAEMON VERSION CHANGED UNDERNEATH"],
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
            )
        ]
