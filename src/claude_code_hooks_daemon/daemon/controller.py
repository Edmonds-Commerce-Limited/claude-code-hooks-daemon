"""DaemonController for managing the hooks daemon lifecycle.

This module provides the DaemonController class that manages the
event router, handler registration, and request processing.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_code_hooks_daemon.config.models import ChainConfig, Config, VerdictLogConfig
from claude_code_hooks_daemon.config.release_call import project_root_of
from claude_code_hooks_daemon.config.validator import ConfigValidator
from claude_code_hooks_daemon.constants.modes import DaemonMode, ModeConstant
from claude_code_hooks_daemon.constants.protocol import RequestEnvelopeField
from claude_code_hooks_daemon.core import ownership
from claude_code_hooks_daemon.core.bounded_dispatch import (
    configure_default_dispatcher,
    get_default_dispatcher,
)
from claude_code_hooks_daemon.core.chain import ChainExecutionResult
from claude_code_hooks_daemon.core.claude_md_injector import ClaudeMdInjector
from claude_code_hooks_daemon.core.data_layer import get_data_layer
from claude_code_hooks_daemon.core.event import EventType, HookEvent
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.mode import ModeManager
from claude_code_hooks_daemon.core.mode_interceptor import get_interceptor_for_mode
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.pseudo_event import (
    PseudoEventConfig,
    PseudoEventDispatcher,
    merge_pseudo_results,
)
from claude_code_hooks_daemon.core.router import EventRouter
from claude_code_hooks_daemon.core.usage_snapshot import resolve_usage_state_file
from claude_code_hooks_daemon.daemon.paths import get_untracked_dir
from claude_code_hooks_daemon.daemon.relay_unused_warning import (
    add_relay_unused_warning,
    is_relay_eligible_event,
)
from claude_code_hooks_daemon.daemon.repl_sighting import ReplSightingRecorder
from claude_code_hooks_daemon.daemon.source_fingerprint import (
    HEALTH_KEY_CONFIG_FINGERPRINT,
    HEALTH_KEY_SOURCE_FINGERPRINT,
)
from claude_code_hooks_daemon.daemon.verdict_log import append_verdicts
from claude_code_hooks_daemon.handlers.registry import HandlerRegistry
from claude_code_hooks_daemon.install.relay_repair import (
    RepairNotice,
    repair_unusable_relay,
    spawn_owned,
)
from claude_code_hooks_daemon.utils.cli_command import is_recovery_command
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.protected_file_index import IndexPrewarmer
from claude_code_hooks_daemon.utils.stamped_fields import as_sent
from claude_code_hooks_daemon.version import __version__

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import (
        BranchesConfig,
        ClaudeMdConfig,
        DaemonConfig,
        DocumentationConfig,
        PlanWorkflowConfig,
        PluginsConfig,
        ProjectHandlersConfig,
        ReferenceReposConfig,
        ScratchConfig,
        TeamSeatConfig,
        WorktreeConfig,
    )
    from claude_code_hooks_daemon.core.handler import Handler
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.handlers.project_loader import (
        ProjectHandlerDiscovery,
        ProjectHandlerLoadFailure,
    )

logger = logging.getLogger(__name__)

# Key under which get_handlers() reports handlers driven by a pseudo-event.
# Distinct from every EventType value, because these are not dispatched by the
# router and a reader must not mistake one for a hook event.
PSEUDO_EVENT_HANDLERS_KEY = "pseudo-events"


@dataclass(slots=True)
class DaemonStats:
    """Statistics for daemon operation.

    Attributes:
        start_time: When daemon started
        requests_processed: Total requests processed
        requests_by_event: Requests grouped by event type
        total_processing_time_ms: Cumulative processing time
        errors: Total errors encountered
        last_request_time: Time of last request
    """

    start_time: datetime = field(default_factory=datetime.now)
    requests_processed: int = 0
    requests_by_event: dict[str, int] = field(default_factory=dict)
    total_processing_time_ms: float = 0.0
    errors: int = 0
    last_request_time: datetime | None = None

    def record_request(self, event_type: str, processing_time_ms: float) -> None:
        """Record a processed request.

        Args:
            event_type: Event type that was processed
            processing_time_ms: Processing time in milliseconds
        """
        self.requests_processed += 1
        self.requests_by_event[event_type] = self.requests_by_event.get(event_type, 0) + 1
        self.total_processing_time_ms += processing_time_ms
        self.last_request_time = datetime.now()

    def record_error(self) -> None:
        """Record an error."""
        self.errors += 1

    @property
    def uptime_seconds(self) -> float:
        """Get daemon uptime in seconds."""
        return (datetime.now() - self.start_time).total_seconds()

    @property
    def avg_processing_time_ms(self) -> float:
        """Get average processing time in milliseconds."""
        if self.requests_processed == 0:
            return 0.0
        return self.total_processing_time_ms / self.requests_processed

    def to_dict(self) -> dict[str, Any]:
        """Convert stats to dictionary.

        Returns:
            Dictionary representation of stats
        """
        return {
            "start_time": self.start_time.isoformat(),
            "uptime_seconds": round(self.uptime_seconds, 2),
            "requests_processed": self.requests_processed,
            "requests_by_event": self.requests_by_event,
            "avg_processing_time_ms": round(self.avg_processing_time_ms, 2),
            "errors": self.errors,
            "last_request_time": (
                self.last_request_time.isoformat() if self.last_request_time else None
            ),
        }


class DaemonController:
    """Controller for the hooks daemon.

    Manages the event router, handler registration, and request processing.
    Provides a single entry point for processing hook events.
    """

    __slots__ = (
        "_chain_config",
        "_chain_deadline_problems",
        "_claude_md_injector",
        "_config",
        "_config_errors",
        "_config_fingerprint",
        "_config_problems",
        "_deferred_startup",
        "_degraded",
        "_initialised",
        "_mode_manager",
        "_project_handler_load_failures",
        "_pseudo_dispatcher",
        "_registry",
        "_repl_sighting",
        "_router",
        "_source_fingerprint",
        "_stats",
        "_strict_mode",
        "_verdict_log_config",
    )

    def __init__(self, config: "DaemonConfig | None" = None) -> None:
        """Initialise daemon controller.

        Args:
            config: Optional daemon configuration
        """
        self._router = EventRouter()
        self._registry = HandlerRegistry()
        self._config = config
        self._stats = DaemonStats()
        self._initialised = False
        self._degraded = False
        self._config_errors: list[str] = []
        self._mode_manager = self._init_mode_manager(config)
        # Verdict log config (Plan 00209): narrow config-slice passed via
        # initialise() — the same DI idiom already used for plan_workflow /
        # pseudo_events_config, since the `config` constructor parameter
        # above is not populated by the real daemon startup path
        # (_build_initialised_controller constructs DaemonController() with
        # no config and threads individual slices into initialise() instead).
        # Defaults enabled=True (metadata-only, no privacy reason to be dormant).
        self._verdict_log_config: VerdictLogConfig = VerdictLogConfig()
        # Chain dispatch options (Plan 00242): same narrow-slice DI idiom.
        # Defaults keep the deny short-circuit (collect_all_violations=False).
        self._chain_config: ChainConfig = ChainConfig()
        # Plan 00650 Task 5.3: the newest REPL PreToolUse, for the bug
        # reporters' Code Mode line. Writes off the hot path, throttled.
        self._repl_sighting = ReplSightingRecorder(dir_resolver=ProjectContext.daemon_untracked_dir)
        # Why the chain deadline cannot beat the deployed client timeout
        # (Plan 00466 N40 review 2 mA4): reported in health, not rejected.
        self._chain_deadline_problems: list[str] = []
        # Config values the daemon runs with other than as written (Plan
        # 00466 round 3): named in health and at session start, not degraded.
        self._config_problems: list[str] = []
        # Project handlers that failed to load this startup (reported in health).
        self._project_handler_load_failures: list[ProjectHandlerLoadFailure] = []
        # Strict-mode flag (Plan 00466 N24): same narrow-slice DI idiom as
        # the two above. Previously read from `self._config.strict_mode`,
        # which is always None on the real startup path (see the comment
        # block above), so every install's `daemon.strict_mode` was inert.
        # Defaults False -- fail-open for a non-safety handler, matching the
        # pre-existing default before this was wired up.
        self._strict_mode: bool = False
        self._pseudo_dispatcher: PseudoEventDispatcher | None = None
        # Content fingerprint of the code this daemon loaded at startup (Plan
        # 00371); None until initialise() computes it, and never recomputed
        # after that -- staying stale IS the point, so a caller can detect
        # when the on-disk source has moved on without a restart.
        self._source_fingerprint: str | None = None
        self._claude_md_injector: ClaudeMdInjector | None = None
        # Fingerprint of the config bound at startup (Plan 00415), supplied by
        # the caller that loaded it; the same never-recomputed contract.
        self._config_fingerprint: str | None = None
        # Start-up steps ``initialise(defer_nonessential_startup=True)`` held
        # back, as (description, step); drained by ``run_deferred_startup``.
        self._deferred_startup: list[tuple[str, Callable[[], object]]] = []

    def initialise(
        self,
        handler_config: dict[str, dict[str, dict[str, Any]]] | None = None,
        workspace_root: Path | None = None,
        plugins_config: "PluginsConfig | None" = None,
        project_handlers_config: "ProjectHandlersConfig | None" = None,
        project_languages: list[str] | None = None,
        project_exclude_paths: list[str] | None = None,
        pseudo_events_config: dict[str, dict[str, Any]] | None = None,
        plan_workflow: "PlanWorkflowConfig | None" = None,
        documentation: "DocumentationConfig | None" = None,
        verdict_log: "VerdictLogConfig | None" = None,
        project_layout: "ProjectLayout | None" = None,
        project_registry: "ProjectRegistry | None" = None,
        claude_md: "ClaudeMdConfig | None" = None,
        chain: "ChainConfig | None" = None,
        strict_mode: bool | None = None,
        claude_md_on_request: bool = False,
        worktree: "WorktreeConfig | None" = None,
        reference_repos: "ReferenceReposConfig | None" = None,
        branches: "BranchesConfig | None" = None,
        scratch: "ScratchConfig | None" = None,
        team_seat: "TeamSeatConfig | None" = None,
        chain_deadline_problems: list[str] | None = None,
        config_fingerprint: str | None = None,
        config_problems: list[str] | None = None,
        loaded_config: Config | None = None,
        defer_nonessential_startup: bool = False,
    ) -> None:
        """Initialise the controller with handlers.

        Discovers and registers all handlers with the event router,
        then loads any configured plugins and project handlers.

        Args:
            handler_config: Optional handler configuration from hooks-daemon.yaml
            workspace_root: Optional workspace root path (FAIL FAST if None)
            plugins_config: Optional plugin configuration from hooks-daemon.yaml
            project_handlers_config: Optional project handlers configuration
            project_languages: Project-level language filter from daemon.languages config
            project_exclude_paths: Project-level path-exclusion globs from daemon.exclude_paths
            pseudo_events_config: Optional pseudo-event configuration from hooks-daemon.yaml
            plan_workflow: Optional PlanWorkflowConfig for plan-related handlers
            documentation: Optional DocumentationConfig for documentation-related handlers
            verdict_log: Optional VerdictLogConfig (Plan 00209) for the
                per-decision audit log. None uses VerdictLogConfig()'s
                defaults (enabled).
            project_layout: Optional ProjectLayout facade (Plan 00288) injected
                onto every handler instance
            project_registry: Optional ProjectRegistry facade (Plan 00296)
                injected onto every handler instance, mirroring project_layout
            claude_md: Optional ClaudeMdConfig (Plan 00116 Decision I) carrying
                ``promotion.promoted_handlers`` for the injected block's
                two-tier layout. ``None`` behaves like an empty promoted list
                (pure progressive disclosure).
            chain: Optional ChainConfig (Plan 00242) — ``daemon.chain``.
                None keeps the default: a terminal deny short-circuits.
            strict_mode: ``daemon.strict_mode`` (Plan 00466 N24) — narrow
                config-slice, same DI idiom as ``chain``/``verdict_log``.
                None (every existing caller that does not pass it, e.g. most
                unit tests) keeps the pre-existing default: fail-open for a
                non-SAFETY+BLOCKING handler that raises.
            claude_md_on_request: The CLAUDE.md block was explicitly asked for:
                write it even in a linked git worktree or off a home branch.
                Daemon startup leaves it False, so a worktree's branch never
                carries an auto-committed regeneration that conflicts with
                main's on merge and a non-home checkout is left alone;
                ``regenerate-docs`` passes True. Nothing is committed off a
                home branch either way.
            chain_deadline_problems: ``DaemonConfig.chain_deadline_problems``
                (Plan 00466 N40 review 2 mA4). Each is logged and reported in
                ``get_health()`` as the ``chain_deadline`` degraded reason.
            config_fingerprint: ``compute_config_fingerprint`` of the config
                these slices came from (Plan 00415), reported by
                ``get_health`` so a config edit without a restart reads as
                stale. ``None`` reports no config fingerprint, which the
                freshness verdict treats as unverifiable.
            config_problems: ``DaemonConfig.config_problems`` (Plan 00466
                round 3): values the daemon runs with other than as written.
                Named in ``get_health()`` and handed to the SessionStart
                config-problem advisory; not a degraded state.
            loaded_config: The ``Config`` these slices came from. When it was
                loaded from this project's config file, its parsed document
                and model are reused by the config validation and the two
                asset syncs instead of each reading the file again.
            defer_nonessential_startup: Hold back the CLAUDE.md regeneration, the
                two asset syncs and the guard-index pre-warm, none of which
                changes how a request is judged, for ``take_deferred_startup``.
                The serving daemon passes True so it can bind its socket
                first; the default runs them here, as one-shot callers expect.

        Raises:
            ValueError: If workspace_root is None (FAIL FAST requirement)
        """
        if self._initialised:
            logger.warning("DaemonController already initialised")
            return

        # FAIL FAST: workspace_root is required
        if workspace_root is None:
            raise ValueError(
                "workspace_root is required for DaemonController initialization. "
                "This indicates a bug in daemon startup."
            )

        logger.info("Initialising DaemonController")

        # Verdict log config (Plan 00209): a narrow config slice, same idiom
        # as plan_workflow/pseudo_events_config above. None (the default when
        # the caller passes nothing, e.g. every existing unit test) falls
        # back to VerdictLogConfig()'s own defaults (enabled).
        self._verdict_log_config = verdict_log or VerdictLogConfig()
        self._chain_config = chain or ChainConfig()
        configure_default_dispatcher(
            max_inflight=self._chain_config.max_inflight,
            slot_wait_seconds=self._chain_config.slot_wait_seconds,
        )
        self._strict_mode = strict_mode if strict_mode is not None else False
        self._chain_deadline_problems = list(chain_deadline_problems or [])
        for problem in self._chain_deadline_problems:
            logger.warning("Chain deadline: %s", problem)
        self._config_problems = list(config_problems or [])

        # Initialize ProjectContext singleton (single source of truth for project-level constants)
        # May already be initialized from CLI config validation
        config_path = workspace_root / ".claude" / "hooks-daemon.yaml"
        if not ProjectContext._initialized:
            ProjectContext.initialize(config_path)
            logger.info("ProjectContext initialized from config: %s", config_path)
        else:
            logger.info("ProjectContext already initialized")

        # Discover and register built-in handlers
        self._registry.discover()
        count = self._registry.register_all(
            self._router,
            config=handler_config,
            workspace_root=workspace_root,
            project_languages=project_languages,
            project_exclude_paths=project_exclude_paths,
            plan_workflow=plan_workflow,
            documentation=documentation,
            project_layout=project_layout,
            project_registry=project_registry,
            worktree=worktree,
            reference_repos=reference_repos,
            branches=branches,
            scratch=scratch,
            team_seat=team_seat,
            config_problems=self._config_problems,
        )

        logger.info("Registered %d built-in handlers", count)

        # Load and register plugin handlers
        plugin_count = 0
        if plugins_config is not None:
            plugin_count = self._load_plugins(plugins_config, workspace_root)
            logger.info("Loaded %d plugin handlers", plugin_count)

        # Load and register project handlers
        project_count = 0
        if project_handlers_config is not None:
            project_count = self._load_project_handlers(
                project_handlers_config=project_handlers_config,
                workspace_root=workspace_root,
            )
            logger.info("Loaded %d project handlers", project_count)

        # Register pseudo-events (if configured)
        if pseudo_events_config:
            self._register_pseudo_events(pseudo_events_config)

        total_count = count + plugin_count + project_count
        logger.info("DaemonController initialised with %d total handlers", total_count)
        self._initialised = True

        # Content fingerprint of the code just loaded above (Plan 00371):
        # this daemon's own package directory plus -- only when project
        # handlers are actually enabled, matching _load_project_handlers'
        # own condition exactly -- the resolved project-handlers directory.
        # Computed once, here, and never again: go stale the instant the
        # working tree moves on, which is the entire point. Best-effort
        # (OSError during hashing, e.g. an unreadable file) mirrors the
        # fail-open startup contract used by _sync_agent_assets below --
        # never fatal to daemon startup.
        self._source_fingerprint = self._compute_startup_source_fingerprint(
            workspace_root, project_handlers_config
        )
        self._config_fingerprint = config_fingerprint

        # Inject handler guidance into project CLAUDE.md (advisory, never raises).
        # Pseudo-event handlers must be included: they dispatch through the
        # PseudoEventDispatcher rather than the EventRouter, so walking only
        # the router's chains makes them invisible here. Plan 00237 hit this
        # for real — guidance moved onto the nitpick handlers was silently
        # DROPPED from CLAUDE.md on the next restart (and auto-committed),
        # because a live handler returning a section is not the same thing as
        # that section reaching the file.
        # Ledger 00466 N7: read the chain's public `.handlers` property, not
        # the private `._handlers` list -- the property sorts on access
        # (priority, then name) and is the same pattern EventRouter.
        # get_all_handlers() already uses. `_collect_tiers()` below sorts
        # its own tiers independently, so this is a defence-in-depth fix
        # at the source rather than a fix that only matters here.
        all_handlers = [h for chain in self._router._chains.values() for h in chain.handlers]
        if self._pseudo_dispatcher is not None:
            all_handlers.extend(self._pseudo_dispatcher.all_handlers())
        promoted_handlers = claude_md.promotion.promoted_handlers if claude_md else None
        reusable_config = (
            loaded_config
            if loaded_config is not None and loaded_config.was_loaded_from(config_path)
            else None
        )

        claude_md_injector = ClaudeMdInjector(
            workspace_root=workspace_root,
            handlers=all_handlers,
            promoted_handlers=promoted_handlers,
            on_request=claude_md_on_request,
            branches=branches,
            ownership_statement=ownership.ownership_statement(claude_md),
            rules_format=claude_md.rules_format if claude_md else None,
            hot_rule_ids=claude_md.hot_rules.effective_ids() if claude_md else None,
            max_block_tokens=claude_md.max_block_tokens if claude_md else None,
        )
        ownership.configure(claude_md)
        # Wired now, not after the injection: the SessionStart that started this
        # daemon is answered before the deferred injection runs, and the notice
        # is asked for afresh at each SessionStart rather than fixed here.
        self._claude_md_injector = claude_md_injector
        self._publish_claude_md_notices(all_handlers, claude_md_injector.current_notices)

        def inject_claude_md() -> None:
            claude_md_injector.inject(reusable_config)

        # Sync daemon-shipped agent assets with the gating config (Plan 00279):
        # enabled + missing/outdated deploys, disabled + present logs a removal
        # advisory. Best-effort — an unwritable .claude/agents/ must not stop
        # the daemon serving hooks, so the failure is logged, never swallowed
        # silently and never fatal.
        def sync_agent_assets() -> None:
            self._sync_agent_assets(workspace_root, config_path, reusable_config)

        # Sync shipped .claude/rules/ directory-role pointer files (Plan
        # 00288 D5), mirroring the agent-asset sync above: deploys/refreshes
        # on every restart so a layout/documentation config change gets a
        # fresh paths: glob without waiting for a reinstall. Same best-effort
        # contract — never fatal to daemon startup.
        def sync_directory_role_rules() -> None:
            self._sync_directory_role_rules(workspace_root, config_path, reusable_config)

        # Repair an unusable relay binary where the daemon starts, not only at
        # SessionStart (Plan 00608). Deferred only: it can spawn a build, and
        # building a controller (the docs CLI, every test) must not.
        def start_relay_repair() -> None:
            self._start_relay_repair(workspace_root, config_path, reusable_config)

        # The git pre-push hook that keeps the default branch merge-commit-only
        # (Plan 00655). Deferred only: it writes into the clone's hooks directory,
        # which a controller built by a test or the docs CLI must not.
        def install_pre_push_hook() -> None:
            from claude_code_hooks_daemon import pre_push_guard

            answer = pre_push_guard.install_pre_push_hook(workspace_root)
            if answer != "manual":
                logger.info("pre-push hook: %s", answer)
                return
            gap = pre_push_guard.pre_push_hook_gap(workspace_root)
            logger.warning(
                "pre-push hook: manual - %s",
                gap or "the daemon could not install it; the push-time landing check is off",
            )

        # Validate configuration at startup (fail-open: degraded mode on errors).
        # Never deferred: degraded mode changes how requests are answered.
        if defer_nonessential_startup:
            self._validate_config(config_path, reusable_config)
            self._deferred_startup = [
                ("guard-index pre-warm", self.prewarm_indexes),
                ("CLAUDE.md guidance injection", inject_claude_md),
                ("agent-asset sync", sync_agent_assets),
                ("directory-role-rules sync", sync_directory_role_rules),
                ("relay repair", start_relay_repair),
                ("pre-push hook install", install_pre_push_hook),
            ]
        else:
            inject_claude_md()
            self._validate_config(config_path, reusable_config)
            sync_agent_assets()
            sync_directory_role_rules()

    @staticmethod
    def _publish_claude_md_notices(handlers: list[Any], provider: Callable[[], list[str]]) -> None:
        """Give the branch sweep the provider it asks at each SessionStart."""
        from claude_code_hooks_daemon.handlers.session_start.branch_sweep import (
            BranchSweepHandler,
        )

        recipients = [h for h in handlers if isinstance(h, BranchSweepHandler)]
        for handler in recipients:
            handler.claude_md_notices = provider
        if not recipients:
            logger.warning(
                "CLAUDE.md block notices have no recipient: the branch_sweep session_start "
                "handler is not registered (disabled, or switched off through its legacy "
                "branch_count_advisor key). Enable handlers.session_start.branch_sweep for "
                "an agent to be told when the block is stale or unwritten."
            )

    def claude_md_notices(self) -> list[str]:
        """What the CLAUDE.md block currently needs an agent to know; empty before initialise."""
        if self._claude_md_injector is None:
            return []
        return self._claude_md_injector.current_notices()

    def claude_md_stale_notices(self) -> list[str]:
        """The CLAUDE.md notices that need an action, without the size advice; empty before initialise."""
        if self._claude_md_injector is None:
            return []
        return self._claude_md_injector.stale_notices()

    def take_deferred_startup(self) -> list[tuple[str, Callable[[], object]]]:
        """Hand over, once, the start-up steps ``initialise`` held back.

        The serving daemon runs them after its socket is bound, each as its own
        best-effort step. A second call finds nothing left.

        Returns:
            ``(description, step)`` pairs in the order they should run; empty
            when ``initialise`` was not asked to defer, or they were taken.
        """
        steps, self._deferred_startup = self._deferred_startup, []
        return steps

    def prewarm_indexes(self) -> list[str]:
        """Start each guard's protected-file index build, so the first search is judged sooner.

        Called by the serving daemon only, never by ``initialise``: building a
        controller (the docs CLI, every test) must not start background git work.

        Non-blocking: each build is a background thread. This is an optimisation
        that runs during daemon STARTUP, so a handler whose ``prewarm_index``
        raises (an odd config, a third-party handler) must not stop the daemon
        from starting: the failure is logged and the next handler still runs.
        Failing closed would break every session, and the guard's hot path still
        builds and judges against its own index.

        Returns:
            The class names of the handlers whose pre-warm raised.
        """
        failed: list[str] = []
        for handlers in self._router.get_all_handlers().values():
            for handler in handlers:
                if not isinstance(handler, IndexPrewarmer):
                    continue
                try:
                    handler.prewarm_index()
                except Exception as exc:
                    name = type(handler).__name__
                    logger.warning(
                        "Index pre-warm failed for %s: %s: %s", name, type(exc).__name__, exc
                    )
                    failed.append(name)
        return failed

    def _compute_startup_source_fingerprint(
        self,
        workspace_root: Path,
        project_handlers_config: "ProjectHandlersConfig | None",
    ) -> str | None:
        """Fingerprint the code just loaded into this process (Plan 00371).

        Mirrors ``_load_project_handlers``'s own "is this root actually
        loaded" condition exactly, rather than a second copy of it: the
        project-handlers directory is only an extra root when
        ``project_handlers_config`` is present AND enabled, matching the
        condition under which that directory's modules were actually
        imported above.

        Returns ``None`` on an ``OSError`` while hashing (e.g. a file
        vanishing mid-read) -- best-effort, never fatal to daemon startup,
        same convention as ``_sync_agent_assets``.
        """
        from claude_code_hooks_daemon.daemon.source_fingerprint import (
            compute_daemon_identity_fingerprint,
        )
        from claude_code_hooks_daemon.utils.repo_relative_path import (
            resolve_repo_relative_path,
        )

        extra_roots: list[Path] = []
        if project_handlers_config is not None and project_handlers_config.enabled:
            extra_roots.append(
                resolve_repo_relative_path(project_handlers_config.path, workspace_root)
            )
        try:
            return compute_daemon_identity_fingerprint(*extra_roots)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "Could not compute source fingerprint; the fingerprint is only a "
                    "staleness hint, so the daemon continues without one"
                ),
                level=logging.ERROR,
            )
            return None

    def _start_relay_repair(
        self, workspace_root: Path, config_path: Path, config: Config | None = None
    ) -> None:
        """Start the detached relay repair when the configured binary is unusable.

        The SessionStart checker starts the same repair, but a clone provisioned
        after its session began never gets a SessionStart that reaches this
        daemon, so the daemon's own start-up starts it too. Once per cause (the
        repair's ``O_EXCL`` claim) and detached, so a double trigger is harmless
        and nothing waits for a build. Never fatal: a failure is logged at ERROR,
        and the next daemon start retries only causes that were never claimed.

        ``config`` is the already-loaded config for ``config_path``, when the
        caller has one; without it the file is loaded here.
        """
        try:
            transport = (config or Config.load_or_default(config_path)).daemon.transport
            outcome = repair_unusable_relay(
                workspace_root,
                transport,
                untracked_dir=get_untracked_dir(workspace_root),
                version=__version__,
                # Owned, not detached: the daemon's stop ends it (Plan 00608).
                spawn_fn=spawn_owned,
            )
            if outcome is not None:
                self._log_relay_repair_outcome(*outcome)
        except (OSError, ValueError, TypeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="a relay repair that could not be judged or started leaves the relay on the fallback transport, which still enforces every rule; the daemon must keep serving hooks (fail-open startup contract) and the SessionStart checker reports the unusable binary",
                level=logging.ERROR,
            )

    @staticmethod
    def _log_relay_repair_outcome(binary: Path, notice: RepairNotice) -> None:
        """Say in the daemon log what the start-up relay repair did about ``binary``."""
        if notice.failure is not None:
            logger.error("relay repair of %s: %s", binary, notice.failure)
        elif notice.started:
            logger.info(
                "relay repair of %s started in the background (log: %s)", binary, notice.log_path
            )
        else:
            logger.info(
                "relay repair of %s already attempted for this cause (state: %s)",
                binary,
                notice.state_path,
            )

    def _sync_agent_assets(
        self, workspace_root: Path, config_path: Path, config: Config | None = None
    ) -> None:
        """Run the config-driven agent-asset lifecycle sync (Plan 00279).

        ``config`` is the already-loaded config for ``config_path``, when the
        caller has one; without it the file is loaded here.
        """
        from claude_code_hooks_daemon.install.agent_assets import deploy_agents_if_enabled

        messages: list[str] = []
        try:
            messages = deploy_agents_if_enabled(workspace_root, config_path, config).messages
        except (OSError, ValueError, TypeError) as exc:
            # Deliberately non-fatal, mirroring the fail-open startup contract
            # (_validate_config): an unwritable .claude/agents/ (OSError), an
            # invalid config the degraded-mode path already reports
            # (pydantic ValidationError is a ValueError), or a non-Path
            # workspace_root in a mocked unit-test initialise (TypeError) must
            # not stop the daemon serving hooks.
            log_and_continue(
                logger,
                exc,
                reason="a failed agent-asset sync leaves .claude/agents/ as it was; the daemon must keep serving hooks (fail-open startup contract) and the next restart retries",
                level=logging.ERROR,
            )
        for message in messages:
            logger.info("Agent assets: %s", message)

    def _sync_directory_role_rules(
        self, workspace_root: Path, config_path: Path, config: Config | None = None
    ) -> None:
        """Run the config-driven directory-role-rules lifecycle sync (Plan 00288).

        ``config`` is the already-loaded config for ``config_path``, when the
        caller has one; without it the file is loaded here.
        """
        from claude_code_hooks_daemon.install.directory_role_rules import (
            sync_directory_role_rules_if_enabled,
        )

        messages: list[str] = []
        try:
            messages = sync_directory_role_rules_if_enabled(
                workspace_root, config_path, config
            ).messages
        except (OSError, ValueError, TypeError) as exc:
            # Same fail-open contract as _sync_agent_assets: an unwritable
            # .claude/rules/ (OSError), an invalid config (ValueError), or a
            # non-Path workspace_root in a mocked unit-test initialise
            # (TypeError) must not stop the daemon serving hooks.
            log_and_continue(
                logger,
                exc,
                reason="a failed directory-role-rules sync leaves .claude/rules/ as it was; the daemon must keep serving hooks (fail-open startup contract) and the next restart retries",
                level=logging.ERROR,
            )
        for message in messages:
            logger.info("Directory-role rules: %s", message)

    def _load_plugins(self, plugins_config: "PluginsConfig", workspace_root: Path) -> int:
        """Load and register plugin handlers.

        Loads handlers from plugin configuration and registers them with
        the appropriate event type's handler chain.

        Args:
            plugins_config: Plugin configuration from hooks-daemon.yaml
            workspace_root: Workspace root path for resolving relative paths

        Returns:
            Number of plugin handlers loaded and registered
        """
        from claude_code_hooks_daemon.plugins.loader import PluginLoader

        # Load all handlers from plugins config
        handlers = PluginLoader.load_from_plugins_config(plugins_config, workspace_root)

        if not handlers:
            logger.debug("No plugin handlers loaded")
            return 0

        # Build mapping from plugin path to event_type for registration
        # PluginConfig has event_type field that tells us where to register
        path_to_event_type: dict[str, str] = {}
        for plugin in plugins_config.plugins:
            if plugin.enabled:
                # Use the path as key (snake_case module name)
                path_to_event_type[plugin.path] = plugin.event_type

        registered_count = 0
        for handler in handlers:
            # Determine which event type to register this handler for
            # The handler.name comes from the Handler.__init__(name=...) call
            # We need to find which plugin config matches this handler
            event_type_str: str | None = None

            # Try to find matching plugin config by checking all paths
            for plugin in plugins_config.plugins:
                if not plugin.enabled:
                    continue

                # Check if this handler came from this plugin
                # The handler name is set by the handler itself, so we need to
                # match based on the plugin path (module name)
                plugin_module = Path(plugin.path).stem
                # The handler class name would be PascalCase of the module name
                expected_class = PluginLoader.snake_to_pascal(plugin_module)
                expected_class_with_suffix = f"{expected_class}Handler"

                # Check both base class name and with Handler suffix
                # This mirrors the logic in PluginLoader.load_handler() which tries both variants
                if handler.__class__.__name__ in (expected_class, expected_class_with_suffix):
                    event_type_str = plugin.event_type
                    break

            if event_type_str is None:
                # FAIL FAST: If a configured plugin handler can't be registered, CRASH
                # Users MUST know their protection is down - silent failures are unacceptable
                raise RuntimeError(
                    f"Failed to register plugin handler '{handler.name}' "
                    f"(class: {handler.__class__.__name__}). "
                    f"Could not match handler class to any plugin configuration entry. "
                    f"This indicates a mismatch between the loaded handler and the plugin config. "
                    f"Check your plugin configuration in .claude/hooks-daemon.yaml."
                )

            # Convert event type string to EventType enum
            try:
                event_type = EventType.from_string(event_type_str)
            except ValueError as e:
                # FAIL FAST: Invalid event type in config is a fatal error
                raise RuntimeError(
                    f"Invalid event type '{event_type_str}' for plugin handler '{handler.name}'. "
                    f"Event type must be one of: {', '.join(et.value for et in EventType)}. "
                    f"Check your plugin configuration in .claude/hooks-daemon.yaml."
                ) from e

            # Register handler with the router
            self._router.register(event_type, handler)
            logger.info(
                "Registered plugin handler '%s' for %s (priority=%d, terminal=%s)",
                handler.name,
                event_type.value,
                handler.priority,
                handler.terminal,
            )
            registered_count += 1

        return registered_count

    def _load_project_handlers(
        self,
        *,
        project_handlers_config: "ProjectHandlersConfig",
        workspace_root: Path,
    ) -> int:
        """Load and register project-level handlers.

        Discovers handlers from a convention-based directory structure
        and registers them with the appropriate event type's handler chain.

        Args:
            project_handlers_config: Project handlers configuration
            workspace_root: Workspace root path for resolving relative paths

        Returns:
            Number of project handlers loaded and registered
        """
        from claude_code_hooks_daemon.handlers.project_loader import (
            ProjectHandlerDiscovery,
            ProjectHandlerLoader,
        )

        if not project_handlers_config.enabled:
            logger.info("Project handlers are disabled")
            # No project handlers are active — clear any stale degraded state so
            # a previously-failing daemon does not keep alerting after opt-out.
            self._persist_project_handler_health(ProjectHandlerDiscovery())
            return 0

        # Resolve path: a leading {REPO_ROOT} token expands against
        # workspace_root; otherwise relative paths are resolved against
        # workspace_root and an absolute path is used as-is.
        from claude_code_hooks_daemon.utils.repo_relative_path import (
            resolve_repo_relative_path,
        )

        handlers_path = resolve_repo_relative_path(project_handlers_config.path, workspace_root)

        # Discover handlers from convention-based directory structure, capturing
        # both successes and structured load failures (Plan 00143).
        discovery = ProjectHandlerLoader.discover_handlers_with_failures(handlers_path)

        # Persist the running daemon's load failures BEFORE the empty-handler
        # early return below — when an entire event directory fails to load,
        # discovery.handlers is empty but the failures MUST still be recorded so
        # the loud session-start alert and degraded health signal can fire.
        self._persist_project_handler_health(discovery)

        if not discovery.handlers:
            logger.info("No project handlers discovered from %s", handlers_path)
            return 0

        # Register each discovered handler with the router (with conflict detection)
        registered_count = 0
        for event_type, handler in discovery.handlers:
            # Check for handler_id conflict with existing handlers in the same event type
            existing_chain = self._router.get_chain(event_type)
            existing_names = [h.name for h in existing_chain.handlers]

            if handler.name in existing_names:
                logger.warning(
                    "Project handler '%s' conflict: handler with same ID already registered "
                    "for %s. Preferring built-in handler, skipping project handler.",
                    handler.name,
                    event_type.value,
                )
                continue

            # Check for priority collision (warn but still register)
            existing_priorities = [h.priority for h in existing_chain.handlers]
            if handler.priority in existing_priorities:
                logger.warning(
                    "Project handler '%s' priority collision: priority %d already used "
                    "by another handler for %s",
                    handler.name,
                    handler.priority,
                    event_type.value,
                )

            self._router.register(event_type, handler)
            logger.info(
                "Registered project handler '%s' for %s (priority=%d, terminal=%s)",
                handler.name,
                event_type.value,
                handler.priority,
                handler.terminal,
            )
            registered_count += 1

        logger.info(
            "Loaded %d project handlers from %s",
            registered_count,
            handlers_path,
        )
        return registered_count

    def _persist_project_handler_health(
        self,
        discovery: "ProjectHandlerDiscovery",
    ) -> None:
        """Best-effort: persist project-handler load failures (Plan 00143).

        Records what the running daemon failed to load so the session-start
        alert and the status/health/check CLI can surface a loud degraded
        signal. This is observability only — it must NEVER crash handler
        loading, so a misconfigured / uninitialised ProjectContext is caught
        and logged (visibly, not swallowed) rather than propagated.

        Args:
            discovery: The discovery result whose failures (if any) to persist.
                An empty failure list clears any stale degraded state.
        """
        from claude_code_hooks_daemon.daemon.project_handler_health import (
            write_load_failures,
        )

        # Kept for get_health() too (Plan 00466 N40 review 2 nit 3): the
        # state file serves the CLI and the SessionStart alert, but the
        # daemon's own health answer said "healthy" while a handler was gone.
        self._project_handler_load_failures = list(discovery.failures)
        try:
            write_load_failures(
                discovery.failures,
                loaded_count=len(discovery.handlers),
            )
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="the project-handler health file is observability only; the failures are already held in memory for the daemon's own health answer and the handlers' loading is unaffected",
            )

    def _register_pseudo_events(
        self,
        pseudo_events_config: dict[str, dict[str, Any]],
    ) -> None:
        """Parse pseudo-event config and register with dispatcher.

        Creates a PseudoEventDispatcher, parses each pseudo-event config,
        looks up the setup function and handler factories, and registers them.

        Args:
            pseudo_events_config: Pseudo-event config dict from hooks-daemon.yaml
        """
        from claude_code_hooks_daemon.core.chain import HandlerChain
        from claude_code_hooks_daemon.pseudo_events.registry import (
            enabled_pseudo_event_handler_classes,
        )

        # Registry of known pseudo-event setup functions and handler factories
        setup_registry = self._get_pseudo_event_setup_registry()

        dispatcher = PseudoEventDispatcher()
        registered_count = 0

        for name, pe_data in pseudo_events_config.items():
            try:
                pe_config = PseudoEventConfig.from_dict(name, pe_data)
            except ValueError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=(
                        f"Invalid pseudo-event config for {name!r}, skipping; one bad "
                        "pseudo-event entry must not stop the others registering"
                    ),
                    level=logging.ERROR,
                )
                continue

            if not pe_config.enabled:
                logger.info("Pseudo-event %r is disabled, skipping", name)
                continue

            if name not in setup_registry:
                logger.warning(
                    "Unknown pseudo-event %r — no setup function registered, skipping",
                    name,
                )
                continue

            setup_fn, handler_factories = setup_registry[name]

            # Build handler chain from the ENABLED factories. The per-handler
            # `enabled` flag under `pseudo_events.<name>.handlers` was parsed
            # into PseudoEventConfig.handler_configs and read by nothing before
            # Plan 00237, so setting it false silently did nothing. Filtering
            # here through the shared registry makes the flag mean the same
            # thing to dispatch as it does to every reporting surface.
            enabled_classes = enabled_pseudo_event_handler_classes(pseudo_events_config).get(
                name, {}
            )
            chain = HandlerChain()
            for factory in handler_factories:
                if factory not in enabled_classes.values():
                    logger.info(
                        "Pseudo-event %r handler %s is disabled in config, skipping",
                        name,
                        factory.__name__,
                    )
                    continue
                handler = factory()
                chain.add(handler)

            if len(chain) == 0:
                logger.info("Pseudo-event %r has no enabled handlers, skipping", name)
                continue

            dispatcher.register(pe_config, setup_fn=setup_fn, chain=chain)
            registered_count += 1
            logger.info(
                "Registered pseudo-event %r with %d handlers and %d triggers",
                name,
                len(handler_factories),
                len(pe_config.triggers),
            )

        if registered_count > 0:
            self._pseudo_dispatcher = dispatcher
            logger.info("PseudoEventDispatcher active with %d pseudo-events", registered_count)

    @staticmethod
    def _get_pseudo_event_setup_registry() -> dict[str, tuple[Any, list[Any]]]:
        """Get registry mapping pseudo-event names to (setup_fn, handler_factories).

        The handler half comes from ``pseudo_events.registry``, not from a list
        maintained here. It used to be maintained here, which meant dispatch was
        the only component that knew these handlers existed — and the guidance
        injector, the docs generator and the acceptance playbook each silently
        omitted the whole category (Plan 00237). Only the SETUP function stays
        local, since setup is genuinely a dispatch concern.

        Returns:
            Dict mapping name to (setup_function, list_of_handler_factory_callables)
        """
        from claude_code_hooks_daemon.pseudo_events.nitpick import NitpickSetup
        from claude_code_hooks_daemon.pseudo_events.registry import (
            NITPICK,
            pseudo_event_handler_classes,
        )

        setup_functions: dict[str, Any] = {NITPICK: NitpickSetup()}

        return {
            name: (setup_functions[name], list(entries.values()))
            for name, entries in pseudo_event_handler_classes().items()
            if name in setup_functions
        }

    def _validate_config(self, config_path: Path, loaded_config: Config | None = None) -> None:
        """Validate configuration at startup, entering degraded mode on errors.

        Fail-open: If validation fails or the validator itself crashes,
        the daemon still starts but enters degraded mode.

        Args:
            config_path: Path to the configuration file
            loaded_config: The config already loaded from ``config_path``; its
                parsed document is validated instead of parsing the file again
        """
        try:
            from claude_code_hooks_daemon.config.loader import ConfigLoader

            if loaded_config is not None:
                config_dict = ConfigLoader.require_mapping(loaded_config.source_document)
            else:
                config_dict = ConfigLoader.load(config_path)
            errors = ConfigValidator.validate(
                config_dict, project_root=project_root_of(config_path)
            )
            if errors:
                self._degraded = True
                self._config_errors = errors
                logger.warning(
                    "Configuration validation failed with %d error(s). "
                    "Daemon is running in DEGRADED mode.",
                    len(errors),
                )
                for error in errors:
                    logger.warning("Config error: %s", error)
            else:
                logger.info("Configuration validation passed")
        except Exception as e:
            # Validator itself crashed or config file unreadable -
            # still enter degraded mode (fail-open)
            self._degraded = True
            self._config_errors = [f"Config validator error: {type(e).__name__}: {e}"]
            logger.warning(
                "Configuration validator crashed: %s. Daemon is running in DEGRADED mode.",
                e,
            )

    @staticmethod
    def _degraded_mode_safety_net(event: HookEvent) -> HookResult | None:
        """Run the destructive-command guard family even while degraded.

        Plan 00304 (real-repo canary, LongTermSupport/php-qa-ci): a bad
        HANDLER OPTION -- unrelated to whether a command is destructive --
        must not silently disable the destructive-git guard. This handler
        needs no config (it hard-codes its own patterns), so it is safe to
        run outside the normal, config-dependent handler chain.

        Only PreToolUse can carry a deny on the wire (Plan 00271's tiering),
        so this is a no-op for every other event.

        Args:
            event: The hook event being processed while degraded.

        Returns:
            A deny ``HookResult`` (with degraded-mode context appended) if
            the guard fires, else ``None`` to fall through to the ordinary
            degraded-mode configuration-error advisory.
        """
        if event.event_type != EventType.PRE_TOOL_USE:
            return None

        from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
            DestructiveGitHandler,
        )

        hook_input_dict = event.hook_input.model_dump(by_alias=False)
        guard = DestructiveGitHandler()
        if not guard.matches(hook_input_dict):
            return None

        result = guard.handle(hook_input_dict)
        if result.decision != Decision.DENY:
            return None

        return result.model_copy(
            update={
                "context": [
                    *result.context,
                    "",
                    "NOTE: The hooks daemon is running in DEGRADED MODE (invalid "
                    "configuration) -- this destructive-command guard still ran "
                    "because it does not depend on config. Other handlers may not "
                    "be active. Fix the configuration and restart the daemon.",
                ]
            }
        )

    @staticmethod
    def _init_mode_manager(config: "DaemonConfig | None") -> ModeManager:
        """Initialize ModeManager from config.

        Args:
            config: Optional daemon configuration with default_mode field.

        Returns:
            Initialized ModeManager (falls back to DEFAULT on invalid mode).
        """
        if config is None:
            return ModeManager()

        mode_str = getattr(config, "default_mode", DaemonMode.DEFAULT.value)
        try:
            mode = DaemonMode(mode_str)
        except ValueError:
            logger.warning(
                "Invalid default_mode '%s' in config, falling back to '%s'",
                mode_str,
                DaemonMode.DEFAULT.value,
            )
            mode = DaemonMode.DEFAULT

        return ModeManager(initial_mode=mode)

    def get_mode(self) -> dict[str, Any]:
        """Get current daemon mode as dictionary.

        Returns:
            Dictionary with mode and custom_message fields.
        """
        return self._mode_manager.to_dict()

    def set_mode(
        self,
        mode: DaemonMode,
        custom_message: str | None = None,
    ) -> bool:
        """Set daemon mode.

        Args:
            mode: New daemon mode.
            custom_message: Optional custom message.

        Returns:
            True if mode changed, False if unchanged.
        """
        return self._mode_manager.set_mode(mode, custom_message)

    def process_event(
        self, event: HookEvent, *, arrival_time: float | None = None
    ) -> ChainExecutionResult:
        """Process a hook event.

        Routes the event to the appropriate handler chain.
        In degraded mode, returns configuration error for every request.

        Args:
            event: Hook event to process
            arrival_time: ``time.perf_counter()`` reading taken at request
                arrival (Plan 00466 N40 M1) -- e.g. right after the socket
                read, before any executor queueing delay. None (the
                default) leaves the chain deadline measured from
                ``HandlerChain.execute``'s own call, as before M1.

        Returns:
            Chain execution result
        """
        if not self._initialised:
            self.initialise()

        # In degraded mode, run the config-independent destructive-command
        # safety net first (Plan 00304): a CONFIG VALIDATION failure says
        # nothing about whether a destructive git command is safe, so
        # blanket fail-open here was a real gap (a real-repo canary caught
        # `git reset --hard` sailing through unblocked). Everything else
        # still gets the config-error advisory (fail-open remains the
        # design for ordinary handlers -- see PLAN.md for the rationale).
        if self._degraded:
            safety_net_result = self._degraded_mode_safety_net(event)
            if safety_net_result is not None:
                return ChainExecutionResult(
                    result=safety_net_result,
                    execution_time_ms=0.0,
                )
            config_error_result = HookResult.configuration_error(self._config_errors)
            return ChainExecutionResult(
                result=config_error_result,
                execution_time_ms=0.0,
            )

        start_time = time.perf_counter()
        try:
            # Convert HookInput to dict for handlers (use Python field names, not camelCase aliases)
            hook_input_dict = event.hook_input.model_dump(by_alias=False)

            # Mode interceptor: short-circuit before handler chain
            interceptor = get_interceptor_for_mode(
                self._mode_manager.current_mode,
                self._mode_manager.custom_message,
            )
            if interceptor is not None:
                intercept_result = interceptor.intercept(event.event_type, hook_input_dict)
                if intercept_result is not None:
                    processing_time = (time.perf_counter() - start_time) * 1000
                    self._stats.record_request(event.event_type.value, processing_time)
                    logger.info(
                        "Mode interceptor short-circuited %s event (mode=%s)",
                        event.event_type.value,
                        self._mode_manager.current_mode.value,
                    )
                    return ChainExecutionResult(
                        result=intercept_result,
                        execution_time_ms=processing_time,
                    )

            # Update data layer SessionState on StatusLine events
            if event.event_type == EventType.STATUS_LINE:
                logger.debug("StatusLine raw hook_input: %s", as_sent(hook_input_dict))
                status_layer = get_data_layer()
                status_layer.session.update_from_status_event(hook_input_dict)
                # Plan 00479: account-wide usage, kept for every later handler.
                status_layer.usage.update_from_status_event(
                    hook_input_dict, now=time.time(), state_file=resolve_usage_state_file()
                )

            # strict_mode is a narrow config-slice threaded through
            # initialise() (Plan 00466 N24), the same DI idiom as
            # chain/verdict_log — NOT `self._config`, whose comment in
            # __init__ explains why it is never populated by the real
            # daemon startup path.
            strict_mode = self._strict_mode

            result = self._router.route(
                event.event_type,
                hook_input_dict,
                strict_mode=strict_mode,
                collect_all=self._chain_config.collect_all_violations,
                deadline_seconds=self._chain_config.deadline_for(event.event_type),
                max_safety_input_bytes=self._chain_config.max_safety_input_bytes,
                arrival_time=arrival_time,
                # Plan 00533 (issue #124): the exact command that restarts a
                # saturated daemon must not itself wait for a slot.
                capacity_exempt=(
                    event.event_type == EventType.PRE_TOOL_USE
                    and is_recovery_command(hook_input_dict)
                ),
            )
            processing_time = (time.perf_counter() - start_time) * 1000
            self._stats.record_request(event.event_type.value, processing_time)

            # Record each handler's OWN verdict in the data layer history
            # (Plan 00242 Phase 2). Attributing the MERGED decision to every
            # matched handler credited an advisory handler with a deny it
            # never made — which is how lsp_enforcement's session block-once
            # was burnt by another handler's deny.
            data_layer = get_data_layer()
            tool_name = event.hook_input.tool_name or ""
            self._repl_sighting.observe(
                event_type=event.event_type,
                tool_name=tool_name,
                session_id=event.hook_input.session_id,
            )
            for verdict in result.decisions:
                data_layer.history.record(
                    handler_id=verdict.handler,
                    event_type=event.event_type.value,
                    decision=verdict.decision.value,
                    tool_name=tool_name,
                    reason=result.result.reason if verdict.handler == result.decided_by else None,
                    session_id=event.hook_input.session_id,
                )

            # Persist the verdict log (Plan 00209): every matched handler's
            # OWN decision (result.decisions, from HandlerChain.execute —
            # NOT the blunt "attribute the final chain decision to every
            # matched handler" the loop above does for HandlerHistory), so
            # the daemon's effectiveness stops being anecdote.
            self._record_verdicts(event, result, hook_input_dict)

            # Dispatch pseudo-events (if configured)
            if self._pseudo_dispatcher is not None:
                session_id = event.hook_input.session_id or "default"
                pseudo_results = self._pseudo_dispatcher.check_and_fire(
                    event.event_type,
                    hook_input_dict,
                    session_id,
                )
                if pseudo_results:
                    # The pseudo-event's decision is delivered under the REAL
                    # event's response, so pass the name the response will be
                    # serialised under (to_json takes the same value below).
                    result = merge_pseudo_results(result, pseudo_results, event.event_type.value)

            # Check if a handler crashed (strict mode creates error result with context)
            if any("Handler exception:" in ctx for ctx in result.result.context):
                self._stats.record_error()

            return result
        except Exception as e:
            processing_time = (time.perf_counter() - start_time) * 1000
            self._stats.record_request(event.event_type.value, processing_time)
            self._stats.record_error()
            logger.exception("Error processing event")

            # Plan 00466 n24 security review, B1: an exception anywhere in
            # THIS method -- request conversion, the mode interceptor,
            # router.route (the handler chain, which already fails closed on
            # its own for a raise/timeout/oversize -- N24/N25/N34), pseudo-
            # event dispatch -- used to reach here and get the FAIL-OPEN
            # `HookResult.error()` (documented "Returns allow decision"),
            # which is an ALLOW for PreToolUse. "No verdict" must never read
            # as "allowed" here, same as inside the chain. Scoped to
            # PreToolUse deliberately, per the review's own direction: other
            # event types were not shown to have the same exploitability and
            # a blanket fail-closed risks denying non-security flows (e.g.
            # SessionStart) for no security benefit.
            error_result = (
                HookResult.error_deny(
                    error_type="internal_error",
                    error_details=f"{type(e).__name__}: {e}",
                )
                if event.event_type == EventType.PRE_TOOL_USE
                else HookResult.error(
                    error_type="internal_error",
                    error_details=f"{type(e).__name__}: {e}",
                )
            )
            return ChainExecutionResult(
                result=error_result,
                execution_time_ms=processing_time,
            )

    def _record_verdicts(
        self,
        event: HookEvent,
        result: ChainExecutionResult,
        hook_input_dict: dict[str, Any],
    ) -> None:
        """Append this dispatch's verdict lines to verdicts.jsonl (Plan 00209).

        Fail-open by design, mirroring payload_capture: a logging failure
        must never break hook dispatch,
        which carries safety-critical handlers. RuntimeError (ProjectContext
        not initialised — the default-config / standalone entry-point branch
        exercised by many unit tests) and OSError (unwritable dir) are
        logged at warning level, never silently swallowed.
        """
        if not self._verdict_log_config.enabled:
            return
        try:
            log_dir = ProjectContext.daemon_untracked_dir() / "logs" / "hooks"
            append_verdicts(
                enabled=True,
                decisions=result.decisions,
                hook_input=hook_input_dict,
                event=event.event_type.value,
                tool_name=event.hook_input.tool_name or "",
                session_id=event.hook_input.session_id or "default",
                log_dir=log_dir,
                max_bytes=self._verdict_log_config.max_bytes,
                record_status_events=self._verdict_log_config.record_status_events,
            )
        except RuntimeError as e:
            log_and_continue(
                logger,
                e,
                reason="without a project context there is nowhere to write the verdict log, so this dispatch's verdicts are not recorded; the hook result itself is unaffected",
            )
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason="an unwritable verdict log loses only this dispatch's audit record; the hook result is already decided and must still be returned",
            )

    def process_request(
        self, request_data: dict[str, Any], *, arrival_time: float | None = None
    ) -> dict[str, Any]:
        """Process a raw request from the socket server.

        Parses the request, routes to handler chain, and formats response.

        Args:
            request_data: Raw request dictionary
            arrival_time: ``time.perf_counter()`` reading taken at request
                arrival (Plan 00466 N40 M1). See ``process_event``.

        Returns:
            Response dictionary per PRD 3.2.2 format
        """
        try:
            event = HookEvent.model_validate(request_data)
        except Exception as e:
            logger.warning("Invalid request data: %s", e)
            # Plan 00466 n24 security review, B1: no validated HookEvent
            # exists yet at this point, so the event type is read directly
            # off the raw request dict, best-effort -- same PreToolUse-only
            # scoping as process_event's own catch-all above.
            error_result = (
                HookResult.error_deny(
                    error_type="invalid_request",
                    error_details=str(e),
                )
                if request_data.get("event") == EventType.PRE_TOOL_USE.value
                else HookResult.error(
                    error_type="invalid_request",
                    error_details=str(e),
                )
            )
            return error_result.to_response_dict("Unknown", 0.0)

        result = self.process_event(event, arrival_time=arrival_time)

        # Use to_json() for Claude Code hook format, not to_response_dict()
        hook_input_dict = event.hook_input.model_dump(by_alias=False)
        stop_hook_active = bool(
            hook_input_dict.get("stop_hook_active") or hook_input_dict.get("stopHookActive")
        )
        # Plan 00167: forward the terminal width (init.sh injects it for Status)
        # so the Status renderer can wrap onto multiple rows on a narrow screen.
        response = result.result.to_json(
            event.event_type.value,
            stop_hook_active=stop_hook_active,
            terminal_columns=hook_input_dict.get("terminal_columns"),
        )
        return self._warn_if_relay_unused(request_data, event.event_type, response)

    @staticmethod
    def _warn_if_relay_unused(
        request_data: dict[str, Any], event_type: EventType, response: dict[str, Any]
    ) -> dict[str, Any]:
        """Name an unused relay binary on the answer; the verdict is never changed.

        Plan 00529: the relay guard fell through to the bash path, so every
        answer says so until ``transport on`` is run. A marker on an event that
        has no relay guard, or one that is not a string, is a protocol defect:
        it is logged at ERROR and the verdict is returned as decided.
        """
        marker = request_data.get(RequestEnvelopeField.RELAY_UNUSED)
        if marker is None or marker == "":
            return response
        if not isinstance(marker, str):
            logger.error(
                "Request envelope field %s must be a string, got %s; no relay warning added",
                RequestEnvelopeField.RELAY_UNUSED,
                type(marker).__name__,
            )
            return response
        if not is_relay_eligible_event(event_type):
            logger.error(
                "Request envelope field %s on %s, whose forwarder has no relay guard; "
                "no relay warning added",
                RequestEnvelopeField.RELAY_UNUSED,
                event_type.value,
            )
            return response
        return add_relay_unused_warning(response, event_type, marker)

    def get_stats(self) -> DaemonStats:
        """Get daemon statistics.

        Returns:
            Current daemon statistics
        """
        return self._stats

    def get_health(self) -> dict[str, Any]:
        """Get health check information.

        Returns:
            Health status dictionary
        """
        degraded_reasons: list[str] = []
        if self._degraded:
            degraded_reasons.append("config")

        # Plan 00466 N40 M2: surface the shared dispatcher's straggler state
        # (handler calls still running past their own deadline_seconds
        # timeout) -- a pileup is exactly what denies every future
        # PreToolUse call once it reaches the dispatcher's own straggler
        # cap, and that should be visible in health well before it does.
        straggler_health = get_default_dispatcher().straggler_health()
        unhealthy_count = self._chain_config.straggler_unhealthy_count
        if unhealthy_count is not None and straggler_health.count >= unhealthy_count:
            degraded_reasons.append("stragglers")
        if self._chain_deadline_problems:
            degraded_reasons.append("chain_deadline")
        if self._project_handler_load_failures:
            degraded_reasons.append("project_handlers")

        health: dict[str, Any] = {
            "status": "degraded" if degraded_reasons else "healthy",
            "initialised": self._initialised,
            "stats": self._stats.to_dict(),
            "handlers": self._router.get_handler_count(),
            ModeConstant.KEY_MODE: self._mode_manager.current_mode.value,
            # Plan 00371: content fingerprint of the code loaded at startup,
            # so a caller can detect a daemon whose loaded code has fallen
            # behind the working tree. None until initialise() runs.
            HEALTH_KEY_SOURCE_FINGERPRINT: self._source_fingerprint,
            # Plan 00415: fingerprint of the config bound at startup, the
            # other half of the freshness verdict. None until initialise().
            HEALTH_KEY_CONFIG_FINGERPRINT: self._config_fingerprint,
            "stragglers": {
                "count": straggler_health.count,
                "oldest_age_seconds": straggler_health.oldest_age_seconds,
                # Plan 00466 N40 M2: carried in get_health()'s own dict (not
                # a separate accessor) so the daemon's self-restart watchdog
                # (server.py's _monitor_straggler_health) needs no direct
                # ChainConfig access -- get_health() stays the single
                # source of truth for both count/age AND the threshold.
                "restart_after_seconds": self._chain_config.straggler_restart_after_seconds,
                # Plan 00466 N40 review 2 mA3: at the cap nothing can be
                # judged, so the watchdog restarts without waiting for age.
                "at_capacity": straggler_health.at_capacity,
            },
        }

        if degraded_reasons:
            health["degraded_reasons"] = degraded_reasons
        if self._degraded:
            health["config_errors"] = self._config_errors
        if self._chain_deadline_problems:
            health["chain_deadline_problems"] = list(self._chain_deadline_problems)
        if self._config_problems:
            health["config_problems"] = list(self._config_problems)
        if self._project_handler_load_failures:
            health["project_handler_load_failures"] = [
                {"filename": f.filename, "event_dir": f.event_dir, "reason": f.reason}
                for f in self._project_handler_load_failures
            ]

        # Plan 00466 N19: a handler whose options could not be collected runs
        # on its defaults, which is degraded protection the operator must see.
        option_failures = self._registry.option_failures
        if option_failures:
            health["option_failures"] = option_failures

        return health

    def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
        """Get all registered handlers with details.

        Includes pseudo-event handlers under a ``pseudo:<name>`` key. They
        dispatch through the PseudoEventDispatcher rather than the router, so
        a router-only walk reports an incomplete picture — and this is a
        DIAGNOSTIC, where an incomplete picture is worse than none: it invites
        the reader to conclude a handler is not loaded.

        Returns:
            Dictionary mapping event type to handler details
        """

        def _describe(handler: "Handler") -> dict[str, Any]:
            return {
                "name": handler.name,
                "class": handler.__class__.__name__,
                "priority": handler.priority,
                "terminal": handler.terminal,
            }

        result: dict[str, list[dict[str, Any]]] = {
            event_type: [_describe(h) for h in handlers]
            for event_type, handlers in self._router.get_all_handlers().items()
        }

        if self._pseudo_dispatcher is not None:
            pseudo = self._pseudo_dispatcher.all_handlers()
            if pseudo:
                result[PSEUDO_EVENT_HANDLERS_KEY] = [_describe(h) for h in pseudo]

        return result

    def get_router(self) -> EventRouter:
        """Get the event router.

        Returns:
            Event router instance
        """
        return self._router

    def get_registry(self) -> HandlerRegistry:
        """Get the handler registry.

        Returns:
            Handler registry instance
        """
        return self._registry

    @property
    def is_initialised(self) -> bool:
        """Check if controller is initialised."""
        return self._initialised

    @property
    def is_degraded(self) -> bool:
        """Check if controller is in degraded mode due to config errors."""
        return self._degraded

    @property
    def config_errors(self) -> list[str]:
        """Get configuration validation errors (empty if valid)."""
        return self._config_errors


# Global controller instance
_controller: DaemonController | None = None


def get_controller() -> DaemonController:
    """Get the global daemon controller.

    Creates the controller on first access.

    Returns:
        Global DaemonController instance
    """
    global _controller
    if _controller is None:
        _controller = DaemonController()
    return _controller


def reset_controller() -> None:
    """Reset the global controller (for testing)."""
    global _controller
    _controller = None
