"""Handler identifier constants - Single source of truth for all handler names.

This module defines the canonical identifiers for all handlers in the system.
Each handler has three name formats:
- class_name: PascalCase with "Handler" suffix (Python class name)
- config_key: snake_case without suffix (YAML config key)
- display_name: kebab-case, descriptive (user-facing name)

Usage:
    from claude_code_hooks_daemon.constants import HandlerID

    class DestructiveGitHandler(Handler):
        def __init__(self) -> None:
            super().__init__(
                handler_id=HandlerID.DESTRUCTIVE_GIT,
                priority=Priority.DESTRUCTIVE_GIT,
            )
"""

from dataclasses import dataclass
from typing import Final, Literal


@dataclass(frozen=True)
class HandlerIDMeta:
    """Metadata for a handler identifier.

    Attributes:
        class_name: Python class name (PascalCase with Handler suffix)
        config_key: YAML config key (snake_case, no suffix)
        display_name: User-facing name (kebab-case, descriptive)
    """

    class_name: str
    config_key: str
    display_name: str


class HandlerID:
    """Single source of truth for all handler identifiers.

    Each constant provides all three naming formats for a handler.
    Use these instead of hardcoding handler names anywhere in the codebase.
    """

    # Test handlers (Priority: 5)
    TEST_SERVER = HandlerIDMeta(
        class_name="TestServerHandler",
        config_key="test_server",
        display_name="test-server",
    )

    # Safety handlers (Priority: 10-21)
    DESTRUCTIVE_GIT = HandlerIDMeta(
        class_name="DestructiveGitHandler",
        config_key="destructive_git",
        display_name="prevent-destructive-git",
    )
    DAEMON_LOCATION_GUARD = HandlerIDMeta(
        class_name="DaemonLocationGuardHandler",
        config_key="daemon_location_guard",
        display_name="daemon-location-guard",
    )
    DAEMON_DOCS_GUARD = HandlerIDMeta(
        class_name="DaemonDocsGuardHandler",
        config_key="daemon_docs_guard",
        display_name="daemon-docs-guard",
    )
    SED_BLOCKER = HandlerIDMeta(
        class_name="SedBlockerHandler",
        config_key="sed_blocker",
        display_name="block-sed-command",
    )
    PIP_BREAK_SYSTEM = HandlerIDMeta(
        class_name="PipBreakSystemHandler",
        config_key="pip_break_system",
        display_name="block-pip-break-system",
    )
    SUDO_PIP = HandlerIDMeta(
        class_name="SudoPipHandler",
        config_key="sudo_pip",
        display_name="block-sudo-pip",
    )
    # Plan 00483 Task 2.2 (owner ruling A6): four commands whose reach goes past
    # the project -- host-root container mounts, the GitHub token, a non-PyPI
    # package index and a crontab wipe.
    HOST_COMMAND_GUARD = HandlerIDMeta(
        class_name="HostCommandGuardHandler",
        config_key="host_command_guard",
        display_name="host-command-guard",
    )
    LOCK_FILE_EDIT_BLOCKER = HandlerIDMeta(
        class_name="LockFileEditBlockerHandler",
        config_key="lock_file_edit_blocker",
        display_name="lock-file-edit-blocker",
    )
    # Plan 00627 Task 4.5: a new entry made directly in a scratch root has no owner.
    SCRATCH_UNOWNED_ENTRY = HandlerIDMeta(
        class_name="ScratchUnownedEntryHandler",
        config_key="scratch_unowned_entry",
        display_name="scratch-unowned-entry",
    )
    # Plan 00499: paths agents may read but never create, change, move onto or delete.
    WRITE_PROTECTED_PATHS = HandlerIDMeta(
        class_name="WriteProtectedPathsHandler",
        config_key="write_protected_paths",
        display_name="write-protected-paths",
    )
    CURL_PIPE_SHELL = HandlerIDMeta(
        class_name="CurlPipeShellHandler",
        config_key="curl_pipe_shell",
        display_name="block-curl-pipe-shell",
    )
    DANGEROUS_PERMISSIONS = HandlerIDMeta(
        class_name="DangerousPermissionsHandler",
        config_key="dangerous_permissions",
        display_name="block-dangerous-permissions",
    )
    AUTO_APPROVE_READS = HandlerIDMeta(
        class_name="AutoApproveReadsHandler",
        config_key="auto_approve_reads",
        display_name="auto-approve-reads",
    )
    ASK_USER_QUESTION_BLOCKER = HandlerIDMeta(
        class_name="AskUserQuestionBlockerHandler",
        config_key="ask_user_question_blocker",
        display_name="block-ask-user-question",
    )
    VALIDATE_ESLINT_ON_WRITE = HandlerIDMeta(
        class_name="ValidateEslintOnWriteHandler",
        config_key="validate_eslint_on_write",
        display_name="validate-eslint-on-write",
    )
    COMPACTION_SIGNAL = HandlerIDMeta(
        class_name="CompactionSignalHandler",
        config_key="compaction_signal",
        display_name="compaction-signal",
    )
    # Plan 00116 Phase 4: resets DisclosureTracker state for the firing agent
    # on PreCompact (verbose content the agent saw is about to be compacted
    # away, so the next fire of a rule must be verbose again).
    DISCLOSURE_RESET_PRE_COMPACT = HandlerIDMeta(
        class_name="DisclosureResetPreCompactHandler",
        config_key="disclosure_reset_pre_compact",
        display_name="disclosure-reset-pre-compact",
    )
    ABSOLUTE_PATH = HandlerIDMeta(
        class_name="AbsolutePathHandler",
        config_key="absolute_path",
        display_name="require-absolute-paths",
    )
    TDD_ENFORCEMENT = HandlerIDMeta(
        class_name="TddEnforcementHandler",
        config_key="tdd_enforcement",
        display_name="enforce-tdd",
    )
    AUTO_CONTINUE_STOP = HandlerIDMeta(
        class_name="AutoContinueStopHandler",
        config_key="auto_continue_stop",
        display_name="auto-continue-stop",
    )
    WORKTREE_FILE_COPY = HandlerIDMeta(
        class_name="WorktreeFileCopyHandler",
        config_key="worktree_file_copy",
        display_name="prevent-worktree-file-copying",
    )
    PROJECT_CONTAINMENT = HandlerIDMeta(
        class_name="ProjectContainmentHandler",
        config_key="project_containment",
        display_name="enforce-project-containment",
    )
    WORKTREE_CREATE = HandlerIDMeta(
        class_name="WorktreeCreateHandler",
        config_key="worktree_create",
        display_name="worktree-create",
    )
    WORKTREE_REMOVE = HandlerIDMeta(
        class_name="WorktreeRemoveHandler",
        config_key="worktree_remove",
        display_name="worktree-remove",
    )
    GIT_CONTEXT_INJECTOR = HandlerIDMeta(
        class_name="GitContextInjectorHandler",
        config_key="git_context_injector",
        display_name="git-context-injector",
    )
    GIT_REPO_NAME = HandlerIDMeta(
        class_name="GitRepoNameHandler",
        config_key="git_repo_name",
        display_name="status-git-repo-name",
    )
    GIT_BRANCH = HandlerIDMeta(
        class_name="GitBranchHandler",
        config_key="git_branch",
        display_name="status-git-branch",
    )
    ENVIRONMENT_INDICATOR = HandlerIDMeta(
        class_name="EnvironmentIndicatorHandler",
        config_key="environment_indicator",
        display_name="status-environment-indicator",
    )
    HOST_HOSTNAME = HandlerIDMeta(
        class_name="HostHostnameHandler",
        config_key="host_hostname",
        display_name="status-host-hostname",
    )
    CURRENT_TIME = HandlerIDMeta(
        class_name="CurrentTimeHandler",
        config_key="current_time",
        display_name="status-current-time",
    )
    PROMPT_CACHE_INDICATOR = HandlerIDMeta(
        class_name="PromptCacheIndicatorHandler",
        config_key="prompt_cache_indicator",
        display_name="status-prompt-cache-indicator",
    )
    # Plan 00471 L7: subagent spend, live agents and unmeasured gate calls.
    SPEND_METER = HandlerIDMeta(
        class_name="SpendMeterHandler",
        config_key="spend_meter",
        display_name="status-spend-meter",
    )
    # Plan 00501 Task 4.1: this session's active session mode(s).
    SESSION_MODE_INDICATOR = HandlerIDMeta(
        class_name="SessionModeIndicatorHandler",
        config_key="session_mode_indicator",
        display_name="status-session-mode-indicator",
    )
    USAGE_INDICATOR = HandlerIDMeta(
        class_name="UsageIndicatorHandler",
        config_key="usage_indicator",
        display_name="status-usage-indicator",
    )
    SUBAGENT_CACHE_AGGREGATOR = HandlerIDMeta(
        class_name="SubagentCacheAggregatorHandler",
        config_key="subagent_cache_aggregator",
        display_name="subagent-cache-aggregator",
    )
    MULTITHREAD_INDICATOR = HandlerIDMeta(
        class_name="MultithreadIndicatorHandler",
        config_key="multithread_indicator",
        display_name="status-multithread-indicator",
    )
    PIPE_BLOCKER = HandlerIDMeta(
        class_name="PipeBlockerHandler",
        config_key="pipe_blocker",
        display_name="pipe-blocker",
    )
    ERROR_HIDING_BLOCKER = HandlerIDMeta(
        class_name="ErrorHidingBlockerHandler",
        config_key="error_hiding_blocker",
        display_name="error-hiding-blocker",
    )
    SECURITY_ANTIPATTERN = HandlerIDMeta(
        class_name="SecurityAntipatternHandler",
        config_key="security_antipattern",
        display_name="block-security-antipatterns",
    )
    SENSITIVE_CONTENT = HandlerIDMeta(
        class_name="SensitiveContentHandler",
        config_key="sensitive_content",
        display_name="block-sensitive-content",
    )
    # Read-direction sibling of SENSITIVE_CONTENT (Plan 00272): denies any
    # tool call that would put a protected FILE's contents into context.
    # Write-time provenance gate for the vendored remote-docs tree (Plan
    # 00326 Task 3.4): a file with no recorded source cannot be refreshed,
    # dated or trusted, and is indistinguishable from something we authored.
    REMOTE_DOCS_PROVENANCE = HandlerIDMeta(
        class_name="RemoteDocsProvenanceHandler",
        config_key="remote_docs_provenance",
        display_name="remote-docs-provenance",
    )
    SECRET_FILE_GUARD = HandlerIDMeta(
        class_name="SecretFileGuardHandler",
        config_key="secret_file_guard",
        display_name="block-secret-file-read",
    )
    # Content-channel guard (Plan 00278 Phase 3d.1, handover §3.3): denies
    # content-revealing git/grep commands (git diff/show/log -p/add -p,
    # grep/rg family) that reference a configured flaggable path -- the one
    # leak an agent-side convention cannot plug, because the content arrives
    # in a routine command's output with no deliberate Read at all.
    FLAGGABLE_CONTENT_CHANNEL_GUARD = HandlerIDMeta(
        class_name="FlaggableContentChannelGuardHandler",
        config_key="flaggable_content_channel_guard",
        display_name="flaggable-content-channel-guard",
    )
    # Quarantine-artefact read boundary (Plan 00278 Phase 3d.2, handover
    # §3.4): denies Read/Edit/Grep/NotebookEdit and content-revealing Bash
    # over a configured "*-opus-security-DETAIL*"-style glob. The coordinator
    # must never read that artefact; only a human or another quarantine
    # agent opens it on purpose.
    QUARANTINE_ARTEFACT_READ_GUARD = HandlerIDMeta(
        class_name="QuarantineArtefactReadGuardHandler",
        config_key="quarantine_artefact_read_guard",
        display_name="quarantine-artefact-read-guard",
    )
    # Artefact publishing (Plan 00259): the Artifact tool mints a claude.ai URL
    # for a locally-rendered page. It is the one disclosure path with no guard,
    # so it is blocked by default and only a human may lift the block.
    ARTIFACT_PUBLISH_BLOCKER = HandlerIDMeta(
        class_name="ArtifactPublishBlockerHandler",
        config_key="artifact_publish_blocker",
        display_name="block-artefact-publishing",
    )
    # Write-clobber guard (Plan 00261): a Write to an existing file the agent
    # has not read destroys its contents with no warning and no diff. The
    # harness documents read-before-overwrite but does not enforce it under
    # bypassPermissions, so the daemon restores that contract.
    WRITE_CLOBBER_GUARD = HandlerIDMeta(
        class_name="WriteClobberGuardHandler",
        config_key="write_clobber_guard",
        display_name="block-unread-overwrite",
    )
    GIT_STASH = HandlerIDMeta(
        class_name="GitStashHandler",
        config_key="git_stash",
        display_name="block-git-stash",
    )
    # Ancestry-preserving merge (Plan 00207): blocks git merge --squash,
    # gh pr merge --squash and gh pr merge --rebase by default, since all
    # three sever ancestry and leave git branch -d permanently unusable.
    ANCESTRY_PRESERVING_MERGE = HandlerIDMeta(
        class_name="AncestryPreservingMergeHandler",
        config_key="ancestry_preserving_merge",
        display_name="block-ancestry-severing-merge",
    )
    # Merge-to-main approval (Plan 00367 Phase 4): with
    # `worktree.merge_to_main_requires_human_approval` on, a git merge run in
    # the main checkout on the default branch is denied until a human records
    # approval with `hooks-daemon approve-merge <branch>`.
    MERGE_TO_MAIN_APPROVAL = HandlerIDMeta(
        class_name="MergeToMainApprovalHandler",
        config_key="merge_to_main_approval",
        display_name="merge-to-main-approval",
    )
    # Human approval check (Plan 00634): a coordinator team seat's push,
    # delete, world-writable chmod or merge into main needs a cited
    # questions-room line a declared human sent.
    HUMAN_APPROVAL_CHECK = HandlerIDMeta(
        class_name="HumanApprovalCheckHandler",
        config_key="human_approval_check",
        display_name="human-approval-check",
    )
    # Host seat lane guard (Plan 00635): a session holding a teamchat seat
    # with duty host runs no test, build, lint or QA command.
    HOST_SEAT_LANE_GUARD = HandlerIDMeta(
        class_name="HostSeatLaneGuardHandler",
        config_key="host_seat_lane_guard",
        display_name="host-seat-lane-guard",
    )
    # GitHub #843: a session holding a teamchat seat opens no tool that waits
    # on a person at the terminal (plan mode, permission prompts).
    SEAT_TERMINAL_WAIT_GUARD = HandlerIDMeta(
        class_name="SeatTerminalWaitGuardHandler",
        config_key="seat_terminal_wait_guard",
        display_name="seat-terminal-wait-guard",
    )
    SEAT_PERMISSION_PROMPT_GUARD = HandlerIDMeta(
        class_name="SeatPermissionPromptGuardHandler",
        config_key="seat_permission_prompt_guard",
        display_name="seat-permission-prompt-guard",
    )
    # Backtick substitution in a git message (Plan 00219): backticks inside a
    # DOUBLE-quoted -m are executed by bash, not quoted, so the span is
    # replaced by the command's stdout and the text is silently lost.
    GIT_MESSAGE_BACKTICK = HandlerIDMeta(
        class_name="GitMessageBacktickHandler",
        config_key="git_message_backtick",
        display_name="block-git-message-backtick",
    )
    # GitHub auto-closing keyword references in a git message (Plan 00275):
    # "Fixes #123" auto-closes the issue when the commit reaches the default
    # branch, cannot be disabled repo-side, and is written accidentally.
    GITHUB_AUTO_CLOSE_KEYWORDS = HandlerIDMeta(
        class_name="GithubAutoCloseKeywordsHandler",
        config_key="github_auto_close_keywords",
        # Display name deliberately equals the config key/module stem: the
        # repo-hygiene orphan check resolves guidance markers against module
        # stems even when its imported HandlerID predates this handler (e.g.
        # in a worktree), so this spelling can never read as orphaned.
        display_name="github_auto_close_keywords",
    )
    ROOT_RECURSION_GUARD = HandlerIDMeta(
        class_name="RootRecursionGuardHandler",
        config_key="root_recursion_guard",
        display_name="root-recursion-guard",
    )
    # A process probe that matches the shell running it (Plan 00363): the Bash
    # tool runs every command through `bash -c "<command>"`, so a `pgrep -f`
    # pattern is always in the probing shell's own argv.
    SELF_MATCHING_PROCESS_PROBE = HandlerIDMeta(
        class_name="SelfMatchingProcessProbeHandler",
        config_key="self_matching_process_probe",
        display_name="block-self-matching-process-probe",
    )
    # Long-running foreground command guard (Plan 00602): a foreground Bash call
    # in the main thread blocks the owner's messages, so a wait, a long
    # `timeout` or a known-slow program is sent to `run_in_background`.
    LONG_RUNNING_COMMAND_GUARD = HandlerIDMeta(
        class_name="LongRunningCommandGuardHandler",
        config_key="long_running_command_guard",
        display_name="long-running-command-guard",
    )
    # QA enforcement handlers (Priority: 30-35)
    QA_SUPPRESSION = HandlerIDMeta(
        class_name="QaSuppressionHandler",
        config_key="qa_suppression",
        display_name="qa-suppression-blocker",
    )
    BASH_SAFE_MODE = HandlerIDMeta(
        class_name="BashSafeModeHandler",
        config_key="bash_safe_mode",
        display_name="bash-safe-mode",
    )
    VERIFICATION_RESULT_GATE = HandlerIDMeta(
        class_name="VerificationResultGateHandler",
        config_key="verification_result_gate",
        display_name="verification-result-gate",
    )
    PLAN_NUMBER_HELPER = HandlerIDMeta(
        class_name="PlanNumberHelperHandler",
        config_key="plan_number_helper",
        display_name="plan-number-helper",
    )
    # Plan journal guard (PreToolUse) -- Plan 00461: a journal entry reaches a
    # JOURNAL/ day-file only through `mkplan.bash --journal`, which stamps the
    # real UTC time. Hand-typed stamps landed 40 minutes in the future.
    PLAN_JOURNAL_GUARD = HandlerIDMeta(
        class_name="PlanJournalGuardHandler",
        config_key="plan_journal_guard",
        display_name="plan-journal-guard",
    )
    DAEMON_STATS = HandlerIDMeta(
        class_name="DaemonStatsHandler",
        config_key="daemon_stats",
        display_name="status-daemon-stats",
    )
    COMMENT_CHANGELOG = HandlerIDMeta(
        class_name="CommentChangelogHandler",
        config_key="comment_changelog",
        display_name="block-comment-changelog",
    )
    COMMENT_SIZE = HandlerIDMeta(
        class_name="CommentSizeHandler",
        config_key="comment_size",
        display_name="block-comment-size",
    )
    MARKDOWN_ORGANIZATION = HandlerIDMeta(
        class_name="MarkdownOrganizationHandler",
        config_key="markdown_organization",
        display_name="enforce-markdown-organization",
    )
    VALIDATE_INSTRUCTION_CONTENT = HandlerIDMeta(
        class_name="ValidateInstructionContentHandler",
        config_key="validate_instruction_content",
        display_name="validate-instruction-content",
    )

    # LSP enforcement (Priority: 38 - workflow range)
    LSP_ENFORCEMENT = HandlerIDMeta(
        class_name="LspEnforcementHandler",
        config_key="lsp_enforcement",
        display_name="enforce-lsp-usage",
    )

    # Workflow handlers (Priority: 40-55)
    GH_ISSUE_COMMENTS = HandlerIDMeta(
        class_name="GhIssueCommentsHandler",
        config_key="gh_issue_comments",
        display_name="require-gh-issue-comments",
    )
    GH_PR_COMMENTS = HandlerIDMeta(
        class_name="GhPrCommentsHandler",
        config_key="gh_pr_comments",
        display_name="require-gh-pr-comments",
    )
    PLAN_TIME_ESTIMATES = HandlerIDMeta(
        class_name="PlanTimeEstimatesHandler",
        config_key="plan_time_estimates",
        display_name="block-plan-time-estimates",
    )
    PLAN_WORKFLOW = HandlerIDMeta(
        class_name="PlanWorkflowHandler",
        config_key="plan_workflow",
        display_name="plan-workflow-guidance",
    )
    NPM_COMMAND = HandlerIDMeta(
        class_name="NpmCommandHandler",
        config_key="npm_command",
        display_name="enforce-npm-commands",
    )
    AGENT_ISOLATION_ADVISOR = HandlerIDMeta(
        class_name="AgentIsolationAdvisorHandler",
        config_key="agent_isolation_advisor",
        display_name="agent-isolation-advisor",
    )
    # Plan 00518: records name -> subagent_type of a NAMED Agent dispatch, so
    # the full-QA blocker's exempt_agent_types can resolve a teammate's type.
    AGENT_DISPATCH_RECORDER = HandlerIDMeta(
        class_name="AgentDispatchRecorderHandler",
        config_key="agent_dispatch_recorder",
        display_name="agent-dispatch-recorder",
    )
    # Plan 00665: refuses `git commit` while the target worktree's HEAD is detached
    # (unless a rebase, cherry-pick, revert, bisect or merge is in progress there).
    DETACHED_HEAD_COMMIT_GUARD = HandlerIDMeta(
        class_name="DetachedHeadCommitGuardHandler",
        config_key="detached_head_commit_guard",
        display_name="detached-head-commit-guard",
    )
    # Plan 00620: admits a branch-reject reviewer dispatch only with the exact
    # daemon-composed prompt, and records the nonce's dispatch.
    BRANCH_REJECT_DISPATCH_GATE = HandlerIDMeta(
        class_name="BranchRejectDispatchGateHandler",
        config_key="branch_reject_dispatch_gate",
        display_name="branch-reject-dispatch-gate",
    )
    # Plan 00471 L2: a subagent's context budget (soft advisory, hard handoff-only).
    SUBAGENT_CONTEXT_BUDGET = HandlerIDMeta(
        class_name="SubagentContextBudgetHandler",
        config_key="subagent_context_budget",
        display_name="subagent-context-budget",
    )
    # Plan 00471 L2: the SubagentStop companion, a handoff before an over-budget stop.
    SUBAGENT_HANDOFF_GATE = HandlerIDMeta(
        class_name="SubagentHandoffGateHandler",
        config_key="subagent_handoff_gate",
        display_name="subagent-handoff-gate",
    )
    # Plan 00471 L3: a SendMessage that would cold-resume a large stopped agent.
    RESUME_GUARD = HandlerIDMeta(
        class_name="ResumeGuardHandler",
        config_key="resume_guard",
        display_name="resume-guard",
    )
    # Plan 00471 L4/L5: live-agent count and five-hour advisory on a spawn.
    SPAWN_RATE_ADVISOR = HandlerIDMeta(
        class_name="SpawnRateAdvisorHandler",
        config_key="spawn_rate_advisor",
        display_name="spawn-rate-advisor",
    )
    # Plan 00471 L9: counts review dispatches per plan or branch.
    REVIEW_ROUND_ADVISOR = HandlerIDMeta(
        class_name="ReviewRoundAdvisorHandler",
        config_key="review_round_advisor",
        display_name="review-round-advisor",
    )
    # Plan 00472 T1: joins resolvedModel/modelsUsed onto a dispatch's tier row.
    DISPATCH_MODEL_RECORDER = HandlerIDMeta(
        class_name="DispatchModelRecorderHandler",
        config_key="dispatch_model_recorder",
        display_name="dispatch-model-recorder",
    )
    # Plan 00620: fills a branch-reject dispatch record's agent id from agentId.
    BRANCH_REJECT_AGENT_BINDER = HandlerIDMeta(
        class_name="BranchRejectAgentBinderHandler",
        config_key="branch_reject_agent_binder",
        display_name="branch-reject-agent-binder",
    )
    # Plan 00472 T3/T4: names a cheaper tier, or a floor, at dispatch time.
    SUBAGENT_TIER_ADVISOR = HandlerIDMeta(
        class_name="SubagentTierAdvisorHandler",
        config_key="subagent_tier_advisor",
        display_name="subagent-tier-advisor",
    )
    # Plan 00472 Workflow (a)/(c): a Workflow script's fan-out and tier.
    WORKFLOW_FANOUT_ADVISOR = HandlerIDMeta(
        class_name="WorkflowFanoutAdvisorHandler",
        config_key="workflow_fanout_advisor",
        display_name="workflow-fanout-advisor",
    )
    # Plan 00471 L4: records a Stop's background_tasks for the live count.
    BACKGROUND_TASK_RECORDER = HandlerIDMeta(
        class_name="BackgroundTaskRecorderHandler",
        config_key="background_task_recorder",
        display_name="background-task-recorder",
    )
    # Plan 00468 G16: a write into an installed Claude Code plugin's files.
    INSTALLED_PLUGIN_EDIT_ADVISOR = HandlerIDMeta(
        class_name="InstalledPluginEditAdvisorHandler",
        config_key="installed_plugin_edit_advisor",
        display_name="installed-plugin-edit-advisor",
    )
    GIT_HOOKS_EXECUTABLE_FIXER = HandlerIDMeta(
        class_name="GitHooksExecutableFixerHandler",
        config_key="git_hooks_executable_fixer",
        display_name="git-hooks-executable-fixer",
    )
    WEB_SEARCH_YEAR = HandlerIDMeta(
        class_name="WebSearchYearHandler",
        config_key="web_search_year",
        display_name="validate-websearch-year",
    )
    SUGGEST_STATUSLINE = HandlerIDMeta(
        class_name="SuggestStatusLineHandler",
        config_key="suggest_status_line",
        display_name="suggest-statusline",
    )
    VERSION_CHECK = HandlerIDMeta(
        class_name="VersionCheckHandler",
        config_key="version_check",
        display_name="version-check",
    )
    # Skill-opportunity detector (SessionStart handler) — Plan 00274: TTL-gated
    # advisory pointing at the `skill-scan` CLI pipeline
    SKILL_OPPORTUNITY_DETECTOR = HandlerIDMeta(
        class_name="SkillOpportunityDetectorHandler",
        config_key="skill_opportunity_detector",
        display_name="skill-opportunity-detector",
    )
    # Config-optimisation reminder (SessionStart handler) — Plan 00308:
    # reminds when the installed daemon version changed since the last
    # recorded config-optimisation run.
    CONFIG_OPTIMISATION_REMINDER = HandlerIDMeta(
        class_name="ConfigOptimisationReminderHandler",
        config_key="config_optimisation_reminder",
        display_name="config-optimisation-reminder",
    )
    # Model-fallback detector (SessionStart handler) — Plan 00278 Phase 3/3b:
    # loud advisory when the transcript records a safety-triggered model
    # fallback, plus a redacted diagnostic snapshot
    MODEL_FALLBACK_DETECTOR = HandlerIDMeta(
        class_name="ModelFallbackDetectorHandler",
        config_key="model_fallback_detector",
        display_name="model-fallback-detector",
    )
    # Flaggable-work advisor (PreToolUse handler) — Plan 00278 Phase 3:
    # delegate-before-reading advisory for safeguard-flaggable work
    FLAGGABLE_WORK_ADVISOR = HandlerIDMeta(
        class_name="FlaggableWorkAdvisorHandler",
        config_key="flaggable_work_advisor",
        display_name="flaggable-work-advisor",
    )
    CONTRACT_STALENESS = HandlerIDMeta(
        class_name="ContractStalenessHandler",
        config_key="contract_staleness",
        display_name="contract-staleness",
    )
    # Conflict-marker commit gate (PreToolUse handler) — Plan 00466 N211: a
    # commit whose added lines carry a merge-conflict marker, raw or disguised
    # by the markdown formatter.
    CONFLICT_MARKER_COMMIT_GATE = HandlerIDMeta(
        class_name="ConflictMarkerCommitGateHandler",
        config_key="conflict_marker_commit_gate",
        display_name="conflict-marker-commit-gate",
    )
    # Merge QA advisor (PreToolUse handler) — Plan 00475 Task 4.2 (ledger 00474
    # N278): a `git merge` of a work branch whose head has no recorded green
    # `llm_qa.py changed` run. Advisory only.
    MERGE_QA_ADVISOR = HandlerIDMeta(
        class_name="MergeQaAdvisorHandler",
        config_key="merge_qa_advisor",
        display_name="merge-qa-advisor",
    )
    # Remote-docs commit gate (PreToolUse handler) — Plan 00326: the backstop
    # for the write-time gate, which keys on Write/Edit and so cannot see a
    # heredoc or redirect into the tree.
    REMOTE_DOCS_COMMIT_GATE = HandlerIDMeta(
        class_name="RemoteDocsCommitGateHandler",
        config_key="remote_docs_commit_gate",
        display_name="remote-docs-commit-gate",
    )
    # Remote-docs routing (PreToolUse handler) — Plan 00326 Tasks 5.1/5.3:
    # route a WebFetch to the vendored copy, and warn at Read time when that
    # copy has gone stale.
    REMOTE_DOCS_ROUTING = HandlerIDMeta(
        class_name="RemoteDocsRoutingHandler",
        config_key="remote_docs_routing",
        display_name="remote-docs-routing",
    )
    # Remote-docs staleness (SessionStart handler) — Plan 00326 Task 4.3:
    # report vendored documents past their `stale_after` date, or whose
    # provenance no longer parses. Advises; never blocks (D7).
    REMOTE_DOCS_STALENESS = HandlerIDMeta(
        class_name="RemoteDocsStalenessHandler",
        config_key="remote_docs_staleness",
        display_name="remote-docs-staleness",
    )
    # Secret file hygiene checker (SessionStart handler) — Plan 00272 Task 6.1:
    # advise when a configured protected path exists but is not gitignored,
    # is git-tracked, or has group/world-readable permissions.
    SECRET_FILE_HYGIENE_CHECKER = HandlerIDMeta(
        class_name="SecretFileHygieneCheckerHandler",
        config_key="secret_file_hygiene_checker",
        display_name="secret-file-hygiene-checker",
    )
    RECOVERY_CRON_ADVISOR = HandlerIDMeta(
        class_name="RecoveryCronAdvisorHandler",
        config_key="recovery_cron_advisor",
        display_name="recovery-cron-advisor",
    )
    BACKGROUND_PROCESS_TRACKER = HandlerIDMeta(
        class_name="BackgroundProcessTrackerHandler",
        config_key="background_process_tracker",
        display_name="background-process-tracker",
    )
    GLOBAL_NPM_ADVISOR = HandlerIDMeta(
        class_name="GlobalNpmAdvisorHandler",
        config_key="global_npm_advisor",
        display_name="advise-global-npm",
    )
    # Dispatch-declaration handler (PreToolUse on Agent/Task) -- Plan 00307
    # Task 2.1: injects/enforces the file-handoff report-location contract
    # at dispatch time (advisory by default; strict mode denies).
    DISPATCH_DECLARATION = HandlerIDMeta(
        class_name="DispatchDeclarationHandler",
        config_key="dispatch_declaration",
        display_name="dispatch-declaration",
    )
    # SubagentStop report-size blocker -- Plan 00307 Task 3.1: blocks an
    # oversized subagent final message until it is re-routed through a file.
    SUBAGENT_REPORT_SIZE_BLOCKER = HandlerIDMeta(
        class_name="SubagentReportSizeBlockerHandler",
        config_key="subagent_report_size_blocker",
        display_name="subagent-report-size-blocker",
    )
    # SubagentStop report-path verifier -- Plan 00446 (ledger 00422 N15): an
    # agent that CLAIMS to have written a report file must have written it.
    # Sibling to the size blocker: same surface, opposite failure -- that one
    # catches a report too big to survive the wire, this one catches a report
    # that was never written at all.
    SUBAGENT_REPORT_PATH_VERIFIER = HandlerIDMeta(
        class_name="SubagentReportPathVerifierHandler",
        config_key="subagent_report_path_verifier",
        display_name="subagent-report-path-verifier",
    )
    # SubagentStop report persister -- Plan 00460 Task 1.6: persists EVERY
    # sub-agent's last_assistant_message to a gitignored, bounded location,
    # regardless of agent type or Write access, so the size blocker never
    # needs to ask an agent to write one itself.
    SUBAGENT_REPORT_PERSISTENCE = HandlerIDMeta(
        class_name="SubagentReportPersistenceHandler",
        config_key="subagent_report_persistence",
        display_name="subagent-report-persistence",
    )
    COMMAND_HINTS = HandlerIDMeta(
        class_name="CommandHintsHandler",
        config_key="command_hints",
        display_name="command-hints",
    )
    GOAL_INJECTION = HandlerIDMeta(
        class_name="GoalInjectionHandler",
        config_key="goal_injection",
        display_name="goal-injection",
    )
    # Plan fact-check feed (PostToolUse) -- Plan 00480 Task 4.1: feeds plan
    # edits to the debouncer so a burst yields one pending fact-check.
    PLAN_FACT_CHECK_FEED = HandlerIDMeta(
        class_name="PlanFactCheckFeedHandler",
        config_key="plan_fact_check_feed",
        display_name="plan-fact-check-feed",
    )
    # Budget-exhaustion detector (PostToolUse) -- Plan 00315 Task 2.1: a
    # generic advisory that catches budget/quota-exhaustion messaging in a
    # completed tool call's response and tells the agent to surface it to
    # the user prominently instead of retrying or silently degrading.
    BUDGET_EXHAUSTION_DETECTOR = HandlerIDMeta(
        class_name="BudgetExhaustionDetectorHandler",
        config_key="budget_exhaustion_detector",
        display_name="budget-exhaustion-detector",
    )
    # Agent-terminated-early failure detector (PostToolUseFailure) -- Plan
    # 00466 N46 review 2's follow-up: a foreground Agent/Task dispatch that
    # dies with is_error: true delivers the harness's usage-limit-termination
    # text via PostToolUseFailure's `error` field, a DIFFERENT event
    # budget_exhaustion_detector (its PostToolUse sibling) never receives.
    AGENT_TERMINATED_EARLY_FAILURE_DETECTOR = HandlerIDMeta(
        class_name="AgentTerminatedEarlyFailureDetectorHandler",
        config_key="agent_terminated_early_failure_detector",
        display_name="agent-terminated-early-failure-detector",
    )
    # GitHub #753: releases a branch-reject dispatch whose Agent call failed.
    BRANCH_REJECT_DISPATCH_RELEASER = HandlerIDMeta(
        class_name="BranchRejectDispatchReleaserHandler",
        config_key="branch_reject_dispatch_releaser",
        display_name="branch-reject-dispatch-releaser",
    )
    FAILSAFE_CRON_BLOCKAGE_SUPPRESSOR = HandlerIDMeta(
        class_name="FailsafeCronBlockageSuppressorHandler",
        config_key="failsafe_cron_blockage_suppressor",
        display_name="failsafe-cron-blockage-suppressor",
    )
    # Model-downgrade recorder (PostToolUse) -- Plan 00328 Task 2.2: publishes
    # Claude Code's own automatic model-downgrade record as a per-session
    # signal, so the ccy supervisor's auto-restore arms on a positively
    # attributed machine action instead of guessing that a family change was
    # not the human's.
    MODEL_DOWNGRADE_RECORDER = HandlerIDMeta(
        class_name="ModelDowngradeRecorderHandler",
        config_key="model_downgrade_recorder",
        display_name="model-downgrade-recorder",
    )
    # Merge QA report (PostToolUse) -- Plan 00373 Phase 3: `git merge`/`pull`/
    # `rebase` create a commit without ever invoking `git commit`, so none of
    # plan_qa_commit_gate/docs_qa_commit_gate/staged_lint_gate ever see it.
    # This handler is the post-hoc backstop: reports only the plan-QA/docs-QA
    # findings attributable to `ORIG_HEAD..HEAD`, silent otherwise.
    MERGE_QA_REPORT = HandlerIDMeta(
        class_name="MergeQaReportHandler",
        config_key="merge_qa_report",
        display_name="merge-qa-report",
    )
    DAEMON_SYNC_AFTER_MERGE = HandlerIDMeta(
        class_name="DaemonSyncAfterMergeHandler",
        config_key="daemon_sync_after_merge",
        display_name="daemon-sync-after-merge",
    )
    # Cleanup after merge (PostToolUse) -- Plan 00558 Task 3.1: after a merge
    # into the default branch or an integration line, delete (or advise
    # deleting) the merged branch, printing its restore line.
    CLEANUP_AFTER_MERGE = HandlerIDMeta(
        class_name="CleanupAfterMergeHandler",
        config_key="cleanup_after_merge",
        display_name="cleanup-after-merge",
    )
    # Plan 00636 Task 2.3 (s5): a coordinator seat's gh CI output is read as
    # queued, stuck, pending or unknown, with the ask-the-seat rule.
    CI_STATE_READING = HandlerIDMeta(
        class_name="CiStateReadingHandler",
        config_key="ci_state_reading",
        display_name="ci-state-reading",
    )
    # Branch touch recorder (PostToolUse) -- Plan 00558 Task 4.2: writes each
    # branch's creator record and the sessions and agents that touched it.
    BRANCH_TOUCH_RECORDER = HandlerIDMeta(
        class_name="BranchTouchRecorderHandler",
        config_key="branch_touch_recorder",
        display_name="branch-touch-recorder",
    )
    # Evacuation recorder (PostToolUse) -- Plan 00558 Task 4.5: records each
    # evacuation under the current turn, for destructive_git's same-turn check.
    EVACUATION_RECORDER = HandlerIDMeta(
        class_name="EvacuationRecorderHandler",
        config_key="evacuation_recorder",
        display_name="evacuation-recorder",
    )
    # Evacuation turn marker (UserPromptSubmit) -- Plan 00558 Task 4.5: advances
    # the main thread's turn, which ends the turn's evacuation records.
    EVACUATION_TURN_MARKER = HandlerIDMeta(
        class_name="EvacuationTurnMarkerHandler",
        config_key="evacuation_turn_marker",
        display_name="evacuation-turn-marker",
    )
    # Branch creation guard (PreToolUse) -- Plan 00558 Task 4.2: a git command
    # or an isolated Agent dispatch that creates a branch while the open work
    # branches are past the cap plus grace, or a parked/merged pool is over its
    # cap, is denied; at the cap it warns, as it does for a likely duplicate.
    BRANCH_CREATION_GUARD = HandlerIDMeta(
        class_name="BranchCreationGuardHandler",
        config_key="branch_creation_guard",
        display_name="branch-creation-guard",
    )
    # Branch pool warning ladder (PreToolUse, UserPromptSubmit) -- Plan 00619: the
    # share of each pool's block point in use, said on every call at 90 percent.
    BRANCH_POOL_PRESSURE_ADVISOR = HandlerIDMeta(
        class_name="BranchPoolPressureAdvisorHandler",
        config_key="branch_pool_pressure_advisor",
        display_name="branch-pool-pressure-advisor",
    )
    BRANCH_POOL_PRESSURE_PROMPT = HandlerIDMeta(
        class_name="BranchPoolPressurePromptHandler",
        config_key="branch_pool_pressure_prompt",
        display_name="branch-pool-pressure-prompt",
    )
    # Branch stop guards (Stop, SubagentStop) -- Plan 00558 Task 4.4: a stop
    # that leaves a dirty worktree, unpushed commits or a merged branch behind.
    BRANCH_STOP_GUARD = HandlerIDMeta(
        class_name="BranchStopGuardHandler",
        config_key="branch_stop_guard",
        display_name="branch-stop-guard",
    )
    BRANCH_SUBAGENT_STOP_GUARD = HandlerIDMeta(
        class_name="BranchSubagentStopGuardHandler",
        config_key="branch_subagent_stop_guard",
        display_name="branch-subagent-stop-guard",
    )
    # Plan 00620: turns a branch-reject reviewer's final stop into a verdict.
    BRANCH_REJECT_VERDICT_RECORDER = HandlerIDMeta(
        class_name="BranchRejectVerdictRecorderHandler",
        config_key="branch_reject_verdict_recorder",
        display_name="branch-reject-verdict-recorder",
    )
    # Operator signal notice (PostToolUse) -- Plan 00508: the ccy supervisor
    # types a host reboot/shutdown warning only when the session is idle, so a
    # busy agent hears it late. This adds the same warning as hook context at
    # the next tool boundary, once per signal, leaving the file to the
    # supervisor.
    OPERATOR_SIGNAL_NOTICE = HandlerIDMeta(
        class_name="OperatorSignalNoticeHandler",
        config_key="operator_signal_notice",
        display_name="operator-signal-notice",
    )
    # Cron record keeper (PostToolUse) -- Plan 00470 Task 2.1: writes down when
    # each CronCreate happened and forgets each CronDelete, because
    # session_crons carries no creation time and the stop enforcers need an age
    # to refresh a job before the 7-day expiry kills it.
    CRON_RECORD_KEEPER = HandlerIDMeta(
        class_name="CronRecordKeeperHandler",
        config_key="cron_record_keeper",
        display_name="cron-record-keeper",
    )

    # Stop failure pair -- Plan 00470 Task 3.1: the recorder writes down a turn
    # that ended on a rate limit or a credential error (StopFailure), the
    # resolver marks it resolved once the session submits its next prompt, and
    # the usage indicator shows the unresolved one in the status line.
    STOP_FAILURE_RECORDER = HandlerIDMeta(
        class_name="StopFailureRecorderHandler",
        config_key="stop_failure_recorder",
        display_name="stop-failure-recorder",
    )
    STOP_FAILURE_RESOLVER = HandlerIDMeta(
        class_name="StopFailureResolverHandler",
        config_key="stop_failure_resolver",
        display_name="stop-failure-resolver",
    )

    # Usage-limit resume pair -- Plan 00470 Task 3.2: a Notification cannot inject
    # context, so the recorder writes down how a limit wait ended and the
    # UserPromptSubmit handler delivers the re-brief at the next prompt. The same
    # handler surfaces a background or teammate agent a limit killed.
    QUOTA_RESUME_RECORDER = HandlerIDMeta(
        class_name="QuotaResumeRecorderHandler",
        config_key="quota_resume_recorder",
        display_name="quota-resume-recorder",
    )
    LIMIT_REBRIEF = HandlerIDMeta(
        class_name="LimitRebriefHandler",
        config_key="limit_rebrief",
        display_name="limit-rebrief",
    )
    # Plan 00501 Task 3.1: `hooks-daemon focus <task>` / `focus off` at the
    # start of a human prompt turns the session's focus mode on or off.
    FOCUS_MODE_TRIGGER = HandlerIDMeta(
        class_name="FocusModeTriggerHandler",
        config_key="focus_mode_trigger",
        display_name="focus-mode-trigger",
    )

    # Advisory handlers (Priority: 55-60)
    CRITICAL_THINKING_ADVISORY = HandlerIDMeta(
        class_name="CriticalThinkingAdvisoryHandler",
        config_key="critical_thinking_advisory",
        display_name="critical-thinking-advisory",
    )
    IDLE_HOUSEKEEPING_ADVISORY = HandlerIDMeta(
        class_name="IdleHousekeepingAdvisoryHandler",
        config_key="idle_housekeeping_advisory",
        display_name="idle-housekeeping-advisory",
    )
    # Plan 00636 Task 2.2 (s3): the owner's recorded directives are replayed to a
    # coordinator seat so a directive given once is never re-asked.
    OWNER_DIRECTIVES_REGISTER = HandlerIDMeta(
        class_name="OwnerDirectivesRegisterHandler",
        config_key="owner_directives_register",
        display_name="owner-directives-register",
    )
    STANDING_AUTHORISATIONS = HandlerIDMeta(
        class_name="StandingAuthorisationsHandler",
        config_key="standing_authorisations",
        display_name="standing-authorisations",
    )
    # Plan 00395: notices when the INSTALLED daemon version has changed
    # underneath a running process (a different session/process upgraded
    # this project's installation while this one kept serving what it
    # loaded at startup). Dormant in self-install mode.
    DAEMON_UPGRADE_DETECTOR = HandlerIDMeta(
        class_name="DaemonUpgradeDetectorHandler",
        config_key="daemon_upgrade_detector",
        display_name="daemon-upgrade-detector",
    )
    BRITISH_ENGLISH = HandlerIDMeta(
        class_name="BritishEnglishHandler",
        config_key="british_english",
        display_name="enforce-british-english",
    )

    # Status line handlers (varied priorities)
    ACCOUNT_DISPLAY = HandlerIDMeta(
        class_name="AccountDisplayHandler",
        config_key="account_display",
        display_name="status-account-display",
    )
    MODEL_CONTEXT = HandlerIDMeta(
        class_name="ModelContextHandler",
        config_key="model_context",
        display_name="status-model-context",
    )
    DOWNGRADE_INDICATOR = HandlerIDMeta(
        class_name="DowngradeIndicatorHandler",
        config_key="downgrade_indicator",
        display_name="status-downgrade-indicator",
    )
    CONTEXT_SIDECAR = HandlerIDMeta(
        class_name="ContextSidecarHandler",
        config_key="context_sidecar",
        display_name="status-context-sidecar",
    )
    SUPERVISOR_INDICATOR = HandlerIDMeta(
        class_name="SupervisorIndicatorHandler",
        config_key="supervisor_indicator",
        display_name="status-supervisor-indicator",
    )
    UPGRADE_NOTIFIER = HandlerIDMeta(
        class_name="UpgradeNotifierHandler",
        config_key="upgrade_notifier",
        display_name="status-upgrade-notifier",
    )

    # Working directory status (status line)
    WORKING_DIRECTORY = HandlerIDMeta(
        class_name="WorkingDirectoryHandler",
        config_key="working_directory",
        display_name="status-working-directory",
    )

    # Startup cleanup status (status line)
    STARTUP_CLEANUP = HandlerIDMeta(
        class_name="StartupCleanupHandler",
        config_key="startup_cleanup",
        display_name="status-startup-cleanup",
    )

    # Optimal config checker (SessionStart handler)
    OPTIMAL_CONFIG_CHECKER = HandlerIDMeta(
        class_name="OptimalConfigCheckerHandler",
        config_key="optimal_config_checker",
        display_name="optimal-config-checker",
    )

    # Git filemode checker (SessionStart handler)
    GIT_FILEMODE_CHECKER = HandlerIDMeta(
        class_name="GitFilemodeCheckerHandler",
        config_key="git_filemode_checker",
        display_name="git-filemode-checker",
    )

    # Pre-push hook gap checker (SessionStart handler, issue 919)
    PRE_PUSH_HOOK_GAP_CHECKER = HandlerIDMeta(
        class_name="PrePushHookGapCheckerHandler",
        config_key="pre_push_hook_gap_checker",
        display_name="pre-push-hook-gap-checker",
    )

    # Plan 00116 Phase 4: resets DisclosureTracker state for the firing agent
    # on SessionStart (Decision E -- clear/new session has no memory of any
    # verbose block already shown, so the next fire must be verbose again).
    # Fires on every SessionStart, not only new sessions -- resetting an
    # already-empty entry on a resume is a cheap no-op.
    DISCLOSURE_RESET_SESSION_START = HandlerIDMeta(
        class_name="DisclosureResetSessionStartHandler",
        config_key="disclosure_reset_session_start",
        display_name="disclosure-reset-session-start",
    )

    # Gitignore safety checker (SessionStart handler)
    GITIGNORE_SAFETY_CHECKER = HandlerIDMeta(
        class_name="GitignoreSafetyCheckerHandler",
        config_key="gitignore_safety_checker",
        display_name="gitignore-safety-checker",
    )

    # Git upstream sync checker (SessionStart handler) — Plan 00178: on new
    # sessions run a full ``git fetch --all --prune`` and, if the branch is
    # behind upstream, apply a configurable mode (warn / agent-pull / auto-pull)
    GIT_UPSTREAM_CHECKER = HandlerIDMeta(
        class_name="GitUpstreamCheckerHandler",
        config_key="git_upstream_checker",
        display_name="git-upstream-checker",
    )

    # Branch sweep (SessionStart handler) — Plan 00558 Task 2.3: summarise the
    # branch inventory (contained nowhere, merged, dormant, count vs cap).
    # Advisory only. Its old key `branch_count_advisor` is an alias
    # (HANDLER_KEY_ALIASES).
    BRANCH_SWEEP = HandlerIDMeta(
        class_name="BranchSweepHandler",
        config_key="branch_sweep",
        display_name="branch-sweep",
    )

    # Scratch sweep (SessionStart handler) — Plan 00627: creates and announces
    # the session's scratch directory (DESIGN.md section 7).
    SCRATCH_SWEEP = HandlerIDMeta(
        class_name="ScratchSweepHandler",
        config_key="scratch_sweep",
        display_name="scratch-sweep",
    )

    # Reference-repo freshness sweep (SessionStart handler) — Plan 00401: fetch
    # every governed reference clone under the configured roots, fast-forward
    # the ones that are provably safe, cache the readings for the PreToolUse
    # backstop, and report what it could not make fresh.
    REFERENCE_REPO_SWEEP = HandlerIDMeta(
        class_name="ReferenceRepoSweepHandler",
        config_key="reference_repo_sweep",
        display_name="reference-repo-sweep",
    )
    # Plan 00416 Task 2.3: the sensor half of the supervisor directive -- it
    # writes a signal the ccy supervisor types, and says NOTHING in the
    # SessionStart block itself. Adding a line there would be "saying it
    # louder", which this plan's Non-Goals rule out by construction.
    SESSION_ACTIONS_DIRECTIVE = HandlerIDMeta(
        class_name="SessionActionsDirectiveHandler",
        config_key="session_actions_directive",
        display_name="session-actions-directive",
    )
    REFERENCE_REPO_FRESHNESS = HandlerIDMeta(
        class_name="ReferenceRepoFreshnessHandler",
        config_key="reference_repo_freshness",
        display_name="reference-repo-freshness",
    )

    # Plan 00403 Phase 4: the one ENFORCED rule in the upstream issue-reporting
    # SOP. Everything else in that plan is advice a reporter can route around by
    # typing the issue body by hand; this gate is where the redaction guarantee
    # stops being a suggestion. It stands down in self-install, where the
    # project files its own issues.
    ISSUE_FILING_GATE = HandlerIDMeta(
        class_name="IssueFilingGateHandler",
        config_key="issue_filing_gate",
        display_name="issue-filing-gate",
    )

    # GitHub issue assignment guard (PreToolUse handler) -- Plan 00490: work tied
    # to a GitHub issue (a plan whose header names one, or a commit citing it)
    # needs the issue assigned to the signed-in account and opened by an approved
    # author. A thin consumer of utils/github_issue_validity.
    GITHUB_ISSUE_ASSIGNMENT_GUARD = HandlerIDMeta(
        class_name="GithubIssueAssignmentGuardHandler",
        config_key="github_issue_assignment_guard",
        display_name="github-issue-assignment-guard",
    )

    # ccy supervisor integrity checker (SessionStart handler) — Plan 00148:
    # warn when the ccy supervisor is armed but its files are missing, not
    # executable, or git-ignored (a brick risk for teammates)
    # Plan workflow asset checker (SessionStart handler) — Plan 00185: when the
    # plan workflow is enabled but the daemon-owned mkplan.bash is missing from
    # the plan dir, advise running `deploy-plan-workflow` to (re)seed the assets.
    PLAN_WORKFLOW_ASSET_CHECKER = HandlerIDMeta(
        class_name="PlanWorkflowAssetCheckerHandler",
        config_key="plan_workflow_asset_checker",
        display_name="plan-workflow-asset-checker",
    )

    # A deployed daemon-owned file (agent, core doc, plan tooling) no longer
    # matches its template. Sibling of plan_workflow_asset_checker, which
    # reports ABSENCE; this one reports DIFFERENCE.
    DEPLOYED_ARTEFACT_DRIFT = HandlerIDMeta(
        class_name="DeployedArtefactDriftHandler",
        config_key="deployed_artefact_drift",
        display_name="deployed-artefact-drift",
    )

    CCY_SUPERVISOR_INTEGRITY = HandlerIDMeta(
        class_name="CcySupervisorIntegrityHandler",
        config_key="ccy_supervisor_integrity",
        display_name="ccy-supervisor-integrity",
    )

    # Hook registration checker (SessionStart handler)
    HOOK_REGISTRATION_CHECKER = HandlerIDMeta(
        class_name="HookRegistrationCheckerHandler",
        config_key="hook_registration_checker",
        display_name="hook-registration-checker",
    )

    # Plugin hooks advisor (SessionStart handler) — Plan 00468 G1, G2: name
    # each enabled Claude Code plugin that ships hooks, singling out
    # PreToolUse. Never blocks.
    PLUGIN_HOOKS_ADVISOR = HandlerIDMeta(
        class_name="PluginHooksAdvisorHandler",
        config_key="plugin_hooks_advisor",
        display_name="plugin-hooks-advisor",
    )

    # Guard config drift (SessionStart handler) — Plan 00412 class 2: report a
    # working-tree hooks-daemon.yaml that weakens the guards relative to the
    # committed one. Nothing judges such an edit and nothing records it.
    GUARD_CONFIG_DRIFT = HandlerIDMeta(
        class_name="GuardConfigDriftHandler",
        config_key="guard_config_drift",
        display_name="guard-config-drift",
    )

    # Plan 00645: refuses a commit whose config sets a key the release in its own
    # `daemon.expected_version` does not start with.
    EXPECTED_VERSION_COMMIT_GATE = HandlerIDMeta(
        class_name="ExpectedVersionCommitGateHandler",
        config_key="expected_version_commit_gate",
        display_name="expected-version-commit-gate",
    )

    # Guard config commit gate (PreToolUse handler) — Plan 00412 class 2(a):
    # name a guard weakening at the moment it enters history, where the drift
    # report's sibling names one already in the working tree. Reports, never
    # denies: two message-content gate designs were measured against this
    # repository's history and both misfired on commits that were already
    # explaining themselves.
    GUARD_CONFIG_COMMIT_GATE = HandlerIDMeta(
        class_name="GuardConfigCommitGateHandler",
        config_key="guard_config_commit_gate",
        display_name="guard-config-commit-gate",
    )

    # Project handler load checker (SessionStart handler) — Plan 00143:
    # loudly alert when project handlers failed to load (protection degraded)
    PROJECT_HANDLER_LOAD_CHECKER = HandlerIDMeta(
        class_name="ProjectHandlerLoadCheckerHandler",
        config_key="project_handler_load_checker",
        display_name="project-handler-load-checker",
    )

    # Plan QA sweep (SessionStart handler) — Plan 00144: whole-tree plan
    # drift report at session start (advisory, silent when clean)
    PLAN_QA_SWEEP = HandlerIDMeta(
        class_name="PlanQaSweepHandler",
        config_key="plan_qa_sweep",
        display_name="plan-qa-sweep",
    )

    # Docs QA sweep (SessionStart handler) — Plan 00284: whole-corpus docs
    # drift report at session start (advisory, silent when clean). Also
    # where the doc corpus index is built/refreshed explicitly, per the
    # cold-index rule — never lazily inside a PreToolUse budget.
    DOCS_QA_SWEEP = HandlerIDMeta(
        class_name="DocsQaSweepHandler",
        config_key="docs_qa_sweep",
        display_name="docs-qa-sweep",
    )
    # Routine QA sweep (SessionStart handler) — Plan 00412 Task 2.5: the
    # dead-man's switch. A run that never happened leaves NO record, so the
    # absence is not observable from the records themselves and something
    # outside them has to assert it. Opt-in; silent when the tree is clean.
    ROUTINE_QA_SWEEP = HandlerIDMeta(
        class_name="RoutineQaSweepHandler",
        config_key="routine_qa_sweep",
        display_name="routine-qa-sweep",
    )
    # Tool-disable advisory (Plan 00293): when a project declares a tool in
    # tool_policy.never_want, advise at session start if its source-level
    # disable is not actually in place. Opt-in; report-only, never edits.
    TOOL_DISABLE_ADVISOR = HandlerIDMeta(
        class_name="ToolDisableAdvisorHandler",
        config_key="tool_disable_advisor",
        display_name="tool-disable-advisor",
    )
    # Unproven-venv advisor (SessionStart handler) -- Plan 00517 Task 4.2: a venv
    # the code cannot prove stale (missing or unreadable metadata, another view's
    # slug) is shown to the running agent with evidence and the removal command.
    UNPROVEN_VENV_ADVISOR = HandlerIDMeta(
        class_name="UnprovenVenvAdvisorHandler",
        config_key="unproven_venv_advisor",
        display_name="unproven-venv-advisor",
    )
    # Workflow linter advisor (SessionStart handler) -- Plan 00621 Task 2.2: the
    # one place actions-qa-ci is suggested, since lint_on_edit is silent when the
    # optional linter is missing.
    # Forge settings advisor (SessionStart handler) -- issue #629: names GitHub
    # settings that let the forge land work without a merge commit.
    FORGE_SETTINGS_ADVISOR = HandlerIDMeta(
        class_name="ForgeSettingsAdvisorHandler",
        config_key="forge_settings_advisor",
        display_name="forge-settings-advisor",
    )
    WORKFLOW_LINTER_ADVISOR = HandlerIDMeta(
        class_name="WorkflowLinterAdvisorHandler",
        config_key="workflow_linter_advisor",
        display_name="workflow-linter-advisor",
    )
    # Relay binary checker (SessionStart handler) -- Plan 00474 N523: an enabled
    # relay whose binary is missing or not executable is named at session start
    # with the path and the fix, instead of hooks quietly using the fallback.
    RELAY_BINARY_CHECKER = HandlerIDMeta(
        class_name="RelayBinaryCheckerHandler",
        config_key="relay_binary_checker",
        display_name="relay-binary-checker",
    )
    # Persistent-cron assertor (SessionStart handler) -- Plan 00384: Claude
    # Code crons are session-only (durable has no effect, recurring jobs expire
    # after 7 days), so a cron a project wants ALWAYS present has to be
    # re-established each session. Declares, never verifies: the daemon cannot
    # read session memory, so it instructs a CronList reconcile.
    PERSISTENT_CRON_ASSERTOR = HandlerIDMeta(
        class_name="PersistentCronAssertorHandler",
        config_key="persistent_cron_assertor",
        display_name="persistent-cron-assertor",
    )
    # Plan 00394 option 2: the failsafe recovery cron's SessionStart
    # counterpart, so a session is covered from its start rather than from its
    # first plan write. Follows recovery_cron_advisor's switch.
    FAILSAFE_CRON_SESSION_ADVISOR = HandlerIDMeta(
        class_name="FailsafeCronSessionAdvisorHandler",
        config_key="failsafe_cron_session_advisor",
        display_name="failsafe-cron-session-advisor",
    )
    # Plan 00498: SessionStart says plainly when the project's `autonomy:` config
    # turns the work-driving machinery off for this environment, and why.
    AUTONOMY_NOTICE = HandlerIDMeta(
        class_name="AutonomyNoticeHandler",
        config_key="autonomy_notice",
        display_name="autonomy-notice",
    )
    # Plan 00636 Task 2.5 (s7, B5): a coordinator seat is told where peers'
    # state comes from (`teamchat status`) and that an unreadable seat is unknown.
    COORDINATOR_BOARD = HandlerIDMeta(
        class_name="CoordinatorBoardHandler",
        config_key="coordinator_board",
        display_name="coordinator-board",
    )
    # Plan 00636 Task 2.6 (B1, B4, B6, s11): a coordinator seat is told its bus
    # conduct each session, and what to re-read after a resume or compaction.
    COORDINATOR_CONDUCT = HandlerIDMeta(
        class_name="CoordinatorConductHandler",
        config_key="coordinator_conduct",
        display_name="coordinator-conduct",
    )
    # Plan 00470 Task 3.3: on a resumed or compacted session, list the agents the
    # durable work queue records as still running, with their respawn facts.
    WORK_QUEUE_REBRIEF = HandlerIDMeta(
        class_name="WorkQueueRebriefHandler",
        config_key="work_queue_rebrief",
        display_name="work-queue-rebrief",
    )
    # Cron Stop enforcer (Stop handler) -- Plan 00416 Task 1.1: the teeth
    # PERSISTENT_CRON_ASSERTOR cannot have. session_crons reaches Stop (unlike
    # SessionStart), so this VERIFIES declared persistent_crons jobs against
    # actual session state and blocks the stop, naming the exact CronCreate
    # to run, when one was never created.
    CRON_STOP_ENFORCER = HandlerIDMeta(
        class_name="CronStopEnforcerHandler",
        config_key="cron_stop_enforcer",
        display_name="cron-stop-enforcer",
    )
    # SubagentStop sibling of CRON_STOP_ENFORCER (Plan 00416 Task 1.1):
    # session_crons is also conditional here. Scoped to the main thread
    # (issue #62): a subagent is never told to create the coordinator's crons.
    CRON_SUBAGENT_STOP_ENFORCER = HandlerIDMeta(
        class_name="CronSubagentStopEnforcerHandler",
        config_key="cron_subagent_stop_enforcer",
        display_name="cron-subagent-stop-enforcer",
    )
    # Plan 00636 Task 2.1a: a coordinator seat's stop that waits on a human is
    # refused until each open owner-facing thread got a recent notifying post.
    OWNER_WAIT_STOP_GUARD = HandlerIDMeta(
        class_name="OwnerWaitStopGuardHandler",
        config_key="owner_wait_stop_guard",
        display_name="owner-wait-stop-guard",
    )
    # Plan 00470 Phase 7: an idle stop that defers workable issues to the next
    # cron tick is refused on facts (work queue, cached workable issues).
    IDLE_WORKABLE_ISSUE_STOP_GATE = HandlerIDMeta(
        class_name="IdleWorkableIssueStopGateHandler",
        config_key="idle_workable_issue_stop_gate",
        display_name="idle-workable-issue-stop-gate",
    )
    # Usage pause gates (Plan 00479 Phase 4). A session whose host usage
    # ceiling is reached is PAUSED, not ended: the prompt gate records the pause
    # and directs the model to replace its crons with one resume cron; the tool
    # gate allows only the three cron tools meanwhile; the stop gate lets the
    # session stop only once exactly that one cron remains.
    USAGE_PAUSE_GATE = HandlerIDMeta(
        class_name="UsagePauseGateHandler",
        config_key="usage_pause_gate",
        display_name="usage-pause-gate",
    )
    USAGE_PAUSE_TOOL_GATE = HandlerIDMeta(
        class_name="UsagePauseToolGateHandler",
        config_key="usage_pause_tool_gate",
        display_name="usage-pause-tool-gate",
    )
    USAGE_PAUSE_STOP_GATE = HandlerIDMeta(
        class_name="UsagePauseStopGateHandler",
        config_key="usage_pause_stop_gate",
        display_name="usage-pause-stop-gate",
    )
    # Spawn cutoff (Plan 00479 Task 7.1, #104): a softer tier below the pause.
    # Near the account usage limit the main thread starts no new sub-agent,
    # workflow or background Bash; it winds up instead.
    USAGE_SPAWN_CUTOFF = HandlerIDMeta(
        class_name="UsageSpawnCutoffHandler",
        config_key="usage_spawn_cutoff",
        display_name="usage-spawn-cutoff",
    )
    # Goal-loop detector (Stop handler) -- Plan 00501 Phase 6.
    GOAL_LOOP_DETECTOR = HandlerIDMeta(
        class_name="GoalLoopDetectorHandler",
        config_key="goal_loop_detector",
        display_name="goal-loop-detector",
    )
    # Subagent cron-delete blocker (PreToolUse handler) -- Plan 00423 Task 3.2,
    # issue #40's reported incident: a finished subagent deleted the session's
    # single failsafe recovery cron on its own initiative to stop the nudges,
    # leaving the coordinator's still-live session with no recovery coverage.
    # scope=SUB carries the role test, so the handler itself never reads
    # agent_id.
    SUBAGENT_CRON_DELETE_BLOCKER = HandlerIDMeta(
        class_name="SubagentCronDeleteBlockerHandler",
        config_key="subagent_cron_delete_blocker",
        display_name="subagent-cron-delete-blocker",
    )
    # Subagent worktree write guard (PreToolUse handler) -- ledger 00474 N264: a
    # sub-agent's edits landed, uncommitted, in a SIBLING branch's worktree.
    # scope=SUB; denies a Write/Edit/NotebookEdit from inside a linked worktree
    # into any other checkout of the same repository.
    SUBAGENT_WORKTREE_WRITE_GUARD = HandlerIDMeta(
        class_name="SubagentWorktreeWriteGuardHandler",
        config_key="subagent_worktree_write_guard",
        display_name="subagent-worktree-write-guard",
    )
    # Subagent full-QA blocker (PreToolUse handler) -- Plan 00463: the full QA
    # gate is the coordinator's, run once per delivery, so a sub-agent's
    # full-suite run is denied and pointed at the targeted form. scope=SUB,
    # opt-in, inert until the project declares its full_qa_patterns.
    SUBAGENT_FULL_QA_BLOCKER = HandlerIDMeta(
        class_name="SubagentFullQaBlockerHandler",
        config_key="subagent_full_qa_blocker",
        display_name="subagent-full-qa-blocker",
    )
    # Teammate reap advisor (Stop handler) -- Plan 00419 N5: Claude Code's own
    # /goal evaluator defers its judgement while any background work is
    # registered, and an in-process teammate that has finished and gone IDLE is
    # still registered. This reports the count the Stop payload carries and
    # names TaskStop. Advisory only -- it never denies.
    TEAMMATE_REAP_ADVISOR = HandlerIDMeta(
        class_name="TeammateReapAdvisorHandler",
        config_key="teammate_reap_advisor",
        display_name="teammate-reap-advisor",
    )
    # Monorepo detector (SessionStart handler) -- Plan 00296 Task 3.4: manifests
    # below the repo root with none at it is the signature of an unconfigured
    # monorepo. Advises only -- never resolves a boundary itself.
    MONOREPO_DETECTOR = HandlerIDMeta(
        class_name="MonorepoDetectorHandler",
        config_key="monorepo_detector",
        display_name="monorepo-detector",
    )

    # LSP noise checker (SessionStart handler) -- Plan 00368: for every
    # supported language present (Python, TypeScript/JavaScript, Go, Rust,
    # PHP), that language's server must be told to exclude every tree the
    # daemon knows is not project code, and a language server older than
    # its check's anchor file is stale. Advises the exact fix; never
    # blocks.
    LSP_NOISE_CHECKER = HandlerIDMeta(
        class_name="LspNoiseCheckerHandler",
        config_key="lsp_noise_checker",
        display_name="lsp-noise-checker",
    )

    # Plan QA edit lint (PreToolUse handler) — Plan 00144: Stage 1 checks on
    # the would-be PLAN.md content at Write/Edit time
    PLAN_QA_EDIT = HandlerIDMeta(
        class_name="PlanQaEditHandler",
        config_key="plan_qa_edit",
        display_name="plan-qa-edit",
    )

    # Plan-close approval gate (PreToolUse handler) — Plan 00367: with
    # `plan_workflow.close_requires_human_approval` on, an agent's flip of a
    # PLAN.md to a terminal status is denied until a human records approval
    PLAN_CLOSE_APPROVAL = HandlerIDMeta(
        class_name="PlanCloseApprovalHandler",
        config_key="plan_close_approval",
        display_name="plan-close-approval",
    )

    # Plan QA commit gate (PreToolUse handler) — Plan 00144: Stage 2
    # cross-file checks over the staged tree on git commit (warn-first)
    PLAN_QA_COMMIT_GATE = HandlerIDMeta(
        class_name="PlanQaCommitGateHandler",
        config_key="plan_qa_commit_gate",
        display_name="plan-qa-commit-gate",
    )

    # Docs QA edit lint (PreToolUse handler) — Plan 00284: EDIT-stage checks
    # on the would-be content of a documentation-scoped file at Write/Edit
    # time. Its STAGED-stage commit-gate sibling is DOCS_QA_COMMIT_GATE below.
    DOCS_QA_EDIT = HandlerIDMeta(
        class_name="DocsQaEditHandler",
        config_key="docs_qa_edit",
        display_name="docs-qa-edit",
    )

    # Docs QA commit gate (PreToolUse handler) — Plan 00284 Task 3.1e: STAGED
    # cross-file checks over the staged tree on git commit (warn-first)
    DOCS_QA_COMMIT_GATE = HandlerIDMeta(
        class_name="DocsQaCommitGateHandler",
        config_key="docs_qa_commit_gate",
        display_name="docs-qa-commit-gate",
    )

    # Staged lint gate (PreToolUse handler) — Plan 00268 Task 3.2: cheap
    # syntax-check backstop over staged Added/Copied/Modified files on git
    # commit, so a file that reached the index by any route other than
    # Write/Edit is still caught before it lands (warn-first)
    STAGED_LINT_GATE = HandlerIDMeta(
        class_name="StagedLintGateHandler",
        config_key="staged_lint_gate",
        display_name="staged-lint-gate",
    )

    # Lint on edit (PostToolUse handler)
    LINT_ON_EDIT = HandlerIDMeta(
        class_name="LintOnEditHandler",
        config_key="lint_on_edit",
        display_name="lint-on-edit",
    )

    # Markdown table formatter (PostToolUse handler)
    MARKDOWN_TABLE_FORMATTER = HandlerIDMeta(
        class_name="MarkdownTableFormatterHandler",
        config_key="markdown_table_formatter",
        display_name="markdown-table-formatter",
    )

    # Nitpick pseudo-event handlers (transcript quality auditing)
    NITPICK_DISMISSIVE = HandlerIDMeta(
        class_name="DismissiveLanguageNitpickHandler",
        config_key="dismissive_language_nitpick",
        display_name="nitpick-dismissive-language",
    )
    NITPICK_HEDGING = HandlerIDMeta(
        class_name="HedgingLanguageNitpickHandler",
        config_key="hedging_language_nitpick",
        display_name="nitpick-hedging-language",
    )
    # Plan 00466 RV3-n5: PreToolUse sensor half of goal_injection's
    # ground-truth snapshot mechanism -- records a PLAN.md's pre-write
    # status, keyed by tool_use_id, for goal_injection (PostToolUse) to
    # consume in place of its old_string/new_string + git-HEAD inference.
    PLAN_STATUS_SNAPSHOT = HandlerIDMeta(
        class_name="PlanStatusSnapshotHandler",
        config_key="plan_status_snapshot",
        display_name="plan-status-snapshot",
    )


# Type-safe config key literal (for mypy/type checking)
HandlerKey = Literal[
    # Safety handlers
    "destructive_git",
    "daemon_location_guard",
    "sed_blocker",
    "pip_break_system",
    "sudo_pip",
    "curl_pipe_shell",
    "dangerous_permissions",
    "auto_approve_reads",
    "ask_user_question_blocker",
    "validate_eslint_on_write",
    "absolute_path",
    "tdd_enforcement",
    "auto_continue_stop",
    "worktree_file_copy",
    "git_context_injector",
    "git_branch",
    "current_time",
    "multithread_indicator",
    "pipe_blocker",
    "git_stash",
    "root_recursion_guard",
    "error_hiding_blocker",
    "security_antipattern",
    # QA enforcement handlers
    "qa_suppression",
    "plan_number_helper",
    "daemon_stats",
    "comment_changelog",
    "comment_size",
    "markdown_organization",
    "validate_instruction_content",
    # Lint on edit
    "lint_on_edit",
    # LSP enforcement
    "lsp_enforcement",
    # Workflow handlers
    "gh_issue_comments",
    "gh_pr_comments",
    "plan_time_estimates",
    "plan_workflow",
    "npm_command",
    "dismissive_language_nitpick",
    "hedging_language_nitpick",
    "optimal_config_checker",
    "git_filemode_checker",
    "pre_push_hook_gap_checker",
    "web_search_year",
    "suggest_status_line",
    "global_npm_advisor",
    # Advisory handlers
    "critical_thinking_advisory",
    "british_english",
    # Status line handlers
    "git_repo_name",
    "account_display",
    "model_context",
    "working_directory",
    "startup_cleanup",
    # Hook registration checker
    "hook_registration_checker",
    # Worktree lifecycle handlers (Plan 00188)
    "worktree_create",
    "worktree_remove",
]


# Config keys of handlers this daemon USED to ship and has deliberately removed.
#
# Why this exists (Plan 00233): a client's `.claude/hooks-daemon.yaml` is their
# file, not ours. Deleting a handler does not delete their config key, so on the
# next upgrade the validator saw a name it did not recognise and put the daemon
# into DEGRADED MODE — on every session, until a human hand-edited the file.
# That is wrong twice over: a handler removal is our decision rather than a user
# error, and the user cannot even know what to do until they read an upgrade
# note. Retired names are therefore ACCEPTED silently and surfaced through the
# upgrade manifests (`CLAUDE/UPGRADES/*/config-changes/`) instead.
#
# This is NOT a general escape hatch for unknown names: an entry must be added
# deliberately, in the same commit that removes the handler. Typos remain hard
# errors, which is the entire reason handler-name validation exists.
#
# Maps config key -> why it went, so a puzzled reader gets an answer here.
RETIRED_HANDLERS: dict[str, str] = {
    # Scratch is removed by its declared time limit (Plan 00665,
    # DESIGN-scratch-ttl.md section 7), so the three handlers that policed the old
    # judge, hold and cap machinery have nothing left to guard.
    "scratch_cap_guard": (
        "removed in Plan 00665 -- scratch is removed by its declared time limit, so "
        "there is no scratch cap to guard and no creation is refused for size. Safe to "
        "delete this key, and `scratch.caps`, from your config."
    ),
    "scratch_keep_marker_guard": (
        "removed in Plan 00665 -- `.scratch-keep` is retired: nothing in scratch is "
        "kept, so the marker means nothing. Safe to delete this key from your config."
    ),
    "scratch_inventory_refresher": (
        "removed in Plan 00665 -- the scratch inventory it refreshed is gone with the "
        "scratch judge. Safe to delete this key from your config."
    ),
    # The hello_world canaries, one per event type (Plan 00240). They injected
    # "✅ <event> hook system active" to prove the pipeline was alive. Dormant in
    # every project since v3.40.0, when Plan 00162 wired the
    # `enable_hello_world_handlers` flag that had been dead config and defaulted
    # it off — so removing them changes no observable behaviour. Their job is
    # done better by `scripts/qa/run_smoke_test.sh`, which probes the LIVE daemon
    # through the production hook scripts with real payloads and asserts the
    # decisions, rather than echoing that a handler ran.
    **{
        f"hello_world_{_event}": (
            "removed in v3.53.0 — the hello_world canaries proved the hook "
            "pipeline was alive, which the QA smoke test now does against the "
            "live daemon with real payloads. Dormant since v3.40.0 (the "
            "`enable_hello_world_handlers` flag defaults off), so nothing "
            "changes for you. Safe to delete this key, and the "
            "`daemon.enable_hello_world_handlers` key, from your config."
        )
        for _event in (
            "pre_tool_use",
            "post_tool_use",
            "session_start",
            "session_end",
            "stop",
            "subagent_stop",
            "user_prompt_submit",
            "pre_compact",
            "notification",
            "permission_request",
        )
    },
    # Retired BEFORE the registry existed (v2.9.0 / v2.11.0). Their config
    # keys were rejected as unknown for every release since — an unedited
    # v2.x config tipped the daemon into DEGRADED MODE with no way for the
    # user to know why. Surfaced by the manifest/registry guard added in
    # Plan 00237, not by hand: each was already documented as removed in a
    # config-changes manifest, and only the registry half was missing.
    "workflow_state_pre_compact": (
        "removed in v3.17.0 — the workflow-state-across-compaction subsystem "
        "was removed. Safe to delete this key from your config."
    ),
    "workflow_state_restoration": (
        "removed in v3.17.0 — the workflow-state-across-compaction subsystem "
        "was removed. Safe to delete this key from your config."
    ),
    "thinking_mode": (
        "removed in v3.31.0 — the status-line segment always showed the same "
        "On state, because the daemon enforces always-thinking elsewhere. "
        "Safe to delete this key from your config."
    ),
    "status_message": (
        "removed in v3.44.0 — the standalone status-line handler was folded "
        "into `supervisor_indicator`. Safe to delete this key from your config."
    ),
    "eslint_disable": (
        "removed in v2.9.0 — replaced by the qa_suppression handler with a "
        "JavaScript/TypeScript strategy. Safe to delete this key from your "
        "config; enable `qa_suppression` instead."
    ),
    "python_qa_suppression_blocker": (
        "removed in v2.9.0 — replaced by the qa_suppression handler with a "
        "Python strategy. Safe to delete this key from your config; enable "
        "`qa_suppression` instead."
    ),
    "php_qa_suppression_blocker": (
        "removed in v2.9.0 — replaced by the qa_suppression handler with a "
        "PHP strategy. Safe to delete this key from your config; enable "
        "`qa_suppression` instead."
    ),
    "go_qa_suppression_blocker": (
        "removed in v2.9.0 — replaced by the qa_suppression handler with a "
        "Go strategy. Safe to delete this key from your config; enable "
        "`qa_suppression` instead."
    ),
    "validate_sitemap": (
        "removed in v2.11.0 — a project-specific handler that did not belong "
        "in the shared library. Safe to delete this key from your config; if "
        "you still need it, reimplement it under "
        ".claude/project-handlers/post_tool_use/."
    ),
    "remind_validator": (
        "removed in v2.11.0 — a project-specific handler that did not belong "
        "in the shared library. Safe to delete this key from your config; if "
        "you still need it, reimplement it under "
        ".claude/project-handlers/subagent_stop/."
    ),
    "transcript_archiver": (
        "removed in Plan 00233 — it copied each session transcript into "
        "untracked/transcripts/ on every compaction, but compaction never "
        "deletes the original and the original already lives on the same "
        "persistent mount, so the copies protected nothing and nothing ever "
        "read them. Safe to delete this key from your config; delete "
        "`untracked/transcripts/` to reclaim the disk. Those archives are "
        "copies of transcripts you still have."
    ),
    "usage_tracking": (
        "removed in Plan 00237 — its matches() had returned a hardcoded False "
        "since commit 71593163, pending an 'architectural rework' that never "
        "came, so it rendered nothing in any install while its config said "
        "enabled: true. The verdict log confirms it: 0 of 44,180 retained "
        "records. Its hardcoded per-model token-limit table was doubly stale. "
        "Safe to delete this key from your config."
    ),
    "cleanup": (
        "removed in Plan 00237 — this SessionEnd handler deleted files from "
        "the daemon's untracked temp/hooks/ directory, which nothing in the "
        "codebase has ever written and which does not exist on disk. A reaper "
        "with no producer, the same shape as the transcript_archiver above. "
        "Nothing it deleted was created by the daemon, so removing it frees "
        "no disk and loses no cleanup. Safe to delete this key from your "
        "config."
    ),
    "yolo_container_detection": (
        "removed in Plan 00237 — its SessionStart banner was already turned "
        "off by default in Plan 00128, on the grounds that the container is "
        "surfaced better by the status-line icon (environment_indicator) and "
        "by `hooks-daemon check`. That left a handler whose nested "
        "show_on_session_start flag defaulted False independently of "
        "enabled: true, so it was silent in every default install. If you had "
        "deliberately set show_on_session_start: true you lose that banner — "
        "the status-line icon shows the same thing continuously. Safe to "
        "delete this key from your config."
    ),
    "notification_logger": (
        "removed in Plan 00237 — it appended every Notification event to "
        "notifications.jsonl, a file no code in the codebase has ever read "
        "and no documented diagnostic step ever names. A writer with no "
        "reader. Contrast the Stop-event log, which survived the same audit "
        "because documented workflows genuinely tell you to read it. Safe to "
        "delete this key from your config; the JSONL file it wrote can be "
        "deleted too."
    ),
    "hedging_language_detector": (
        "removed in Plan 00237 — this Stop-event handler sat at priority 30 "
        "behind auto_continue_stop (priority 10, terminal), which matches "
        "nearly every Stop and breaks the chain, so it never ran on an "
        "ordinary stop. Its live twin is the `hedging_language` handler on the "
        "nitpick pseudo-event, which fires on a stop:1/1 trigger and now owns "
        "the patterns and the CLAUDE.md guidance the Stop copy used to hold. "
        "Detection is UNCHANGED — only the leg that delivers it. Safe to "
        "delete this key from your config; keep `pseudo_events.nitpick` "
        "enabled to keep the behaviour."
    ),
    "dismissive_language_detector": (
        "removed in Plan 00237 — same story as hedging_language_detector "
        "above: priority 58, shadowed by the terminal auto_continue_stop, "
        "superseded by the `dismissive_language` nitpick handler. Detection "
        "is not merely preserved but IMPROVED: the nitpick handler had only "
        "ever imported four of the Stop handler's five pattern sets, so "
        "premature-halt phrasing ('natural checkpoint', 'pausing here', "
        "'awaiting your instruction') was defined but never detected "
        "anywhere. That fifth set is now wired in. Safe to delete this key "
        "from your config; keep `pseudo_events.nitpick` enabled."
    ),
    "bash_error_detector": (
        "removed in Plan 00237 — it substring-matched seven common words "
        "('error', 'failed', 'failure', 'fatal', 'warning', 'warn', "
        "'deprecated') in Bash output, echoed the whole command back, and "
        "asked you to re-read output you had just requested and could already "
        "see. Measured on the daemon's own verdict log it was the single most "
        "active behavioural handler — 274 fires, 45% of ALL behavioural "
        "handler activity, and allow=274: it never once restricted anything. "
        "Substring matching meant a filename containing 'error' in an `ls` "
        "listing tripped it. Safe to delete this key from your config; the "
        "actual exit status and stderr of a command are already in front of "
        "you."
    ),
    "task_tdd_advisor": (
        "removed in Plan 00237 — a 30-line TDD reminder injected on Task "
        "prompts matching 'implement|build|develop|…'. Its two reference "
        "targets are eagerly imported into CLAUDE.md, so their full text was "
        "already resident before it said anything, and its closing "
        "instruction told the agent to run a QA script that this project's "
        "own handler denies. Safe to delete this key from your config; if you "
        "want TDD guidance resident, put it in CLAUDE.md where it is read "
        "once rather than re-injected per Task call."
    ),
    "task_completion_checker": (
        "removed in Plan 00237 — a static Stop-time checklist with "
        "matches() == True. It sat at priority 20 behind auto_continue_stop "
        "(priority 10, terminal), which matches nearly every Stop and breaks "
        "the chain, so on an ordinary stop it never ran at all — confirmed by "
        "live dispatch, and by 3 fires in the whole retained verdict window. "
        "What it reminded you to do, auto_continue_stop actually enforces. "
        "Safe to delete this key from your config."
    ),
    "post_clear_auto_execute": (
        "removed in Plan 00237 — it injected 'you have just started a fresh "
        "session, execute the instruction immediately' on the first prompt of "
        "each session, tracking 'first' with a SINGLE last-session-id slot. "
        "Parallel sessions deliberately share one daemon, so two concurrent "
        "sessions flip that slot on every prompt and both are told they are "
        "fresh when they are not. Its originating plan was already cancelled "
        "as unachievable. Safe to delete this key from your config."
    ),
    "remind_prompt_library": (
        "removed in Plan 00237 — matches() was an unconditional True, and "
        "after every sub-agent completion it advised running "
        "`npm run llm:prompts` and reading `CLAUDE/PromptLibrary/README.md`. "
        "Neither the script nor the directory existed anywhere in this "
        "project, and there was no existence gating of any kind, so every one "
        "of its fires pointed at something that could not be run or read. "
        "Safe to delete this key from your config."
    ),
    "subagent_completion_logger": (
        "removed in Plan 00237 — the same shape as notification_logger: it "
        "appended every SubagentStop (and Stop) event to a JSONL file that "
        "nothing reads, growing without bound. Handler-decision auditing is "
        "served by the verdict log instead, which has a real reader in "
        "`hooks-daemon verdicts`. Safe to delete this key from your config; "
        "the JSONL file it wrote can be deleted too."
    ),
    "plan_completion_advisor": (
        "removed in Plan 00237 — folded into plan QA, which already ran the "
        "same check more completely on the same tool call. The "
        "`terminal-placement-hint` check fires on a PLAN.md write whose status "
        "is terminal while the folder is still in the active plan root, and "
        "gives the same three remediation steps (git mv to the archive, update "
        "the README row, recount the statistics) — plus it covers Cancelled "
        "and Superseded, routing Cancelled to the configured cancelled "
        "directory, which this handler got wrong by always naming Completed/. "
        "`terminal-state-atomic` then enforces the same thing at commit time. "
        "Safe to delete this key from your config; keep `plan_qa_edit` "
        "enabled to keep the behaviour."
    ),
    "validate_plan_number": (
        "removed in Plan 00237 — folded into plan QA. Its advisory said 'PLAN "
        "NUMBER INCORRECT, expected N' and then ALLOWED the write anyway; plan "
        "QA's `counter-sanity` check makes the same comparison against the "
        "same git counter at commit time and can actually stop it, and "
        "`plan_number_helper` already tells you the right number BEFORE you "
        "pick one. What was genuinely unique was its side effect — advancing "
        "`hooksdaemon.latestPlanNumber` when a plan folder was hand-created — "
        "and that moved to `plan_qa_edit`, which sees the same PLAN.md write. "
        "Safe to delete this key from your config; keep `plan_qa_edit` and "
        "`plan_number_helper` enabled to keep the behaviour."
    ),
    "daemon_restart_verifier": (
        "removed in Plan 00370 — owner ruling: this handler's `matches()` "
        "only ever fired inside the hooks-daemon repository itself, so every "
        "OTHER project shipped a handler that could do nothing for it. Pure "
        "self-dogfooding does not belong in the shared, cross-project "
        "library; it is now a project-level handler in the hooks-daemon "
        "repository's own .claude/project-handlers/pre_tool_use/, the same "
        "behaviour with no relevance-scoring bandage needed. Safe to delete "
        "this key from your config; it never mattered outside that one "
        "repository."
    ),
    "upgrade_approval_guard": (
        "removed in Plan 00503 — owner ruling: an upgrade no longer waits for "
        "the project owner's approval, so there is no `approve-upgrade` "
        "command, marker or exit code left for this guard to protect. What "
        "used to need that approval (a MAJOR bump, a `breaking: true` "
        "manifest, a critical pre-upgrade task, an unreadable installed "
        "version) is now listed first in the reading the upgrade already "
        "stops on. Safe to delete this key from your config."
    ),
}

# Retired handler options, keyed config key -> {option: why it went}.
#
# The same reasoning as RETIRED_HANDLERS: the client's config still loads, and a
# removed option must not be an error. Unlike a retired handler, though, an
# unknown option is otherwise accepted with no report at all, so each entry here
# is named by a WARNING at startup and by `config-validate` (see
# `config.validator.ConfigValidator.retired_option_messages`). An entry is added
# in the same commit that removes the option.
_AWAITING_HUMAN_IS_A_SESSION_MODE: Final[str] = (
    "removed in Plan 00501: the awaiting-human declaration is now a session mode "
    "with a fixed lifetime, held in the daemon's session-modes registry, so this "
    "option has no effect. Safe to delete this key from your config."
)
RETIRED_HANDLER_OPTIONS: dict[str, dict[str, str]] = {
    "failsafe_cron_blockage_suppressor": {"expiry_hours": _AWAITING_HUMAN_IS_A_SESSION_MODE},
    "idle_workable_issue_stop_gate": {"marker_expiry_hours": _AWAITING_HUMAN_IS_A_SESSION_MODE},
}

# A replaced handler's old config key that still configures its replacement:
# ``{event: {old_key: new_key}}``. Unlike a RETIRED_HANDLERS key, an alias has
# an effect: ``config.models.fold_handler_aliases`` folds the old block into the
# new one at load (either ``enabled: false`` disables it, options merge with the
# new key's winning), so a client's existing config keeps working.
HANDLER_KEY_ALIASES: dict[str, dict[str, str]] = {
    # Plan 00558 Task 2.3: branch_count_advisor became the branch sweep summary.
    "session_start": {"branch_count_advisor": "branch_sweep"},
}


@dataclass(frozen=True)
class HandlerRelocation:
    """Where a retired ``handlers.<event>.<key>`` entry lives now.

    Attributes:
        pseudo_event: Name under ``pseudo_events:`` that owns the handler now.
        config_key: The handler's key under ``pseudo_events.<name>.handlers``.
    """

    pseudo_event: str
    config_key: str

    @property
    def target_path(self) -> str:
        """Dotted config path of the live entry."""
        return f"pseudo_events.{self.pseudo_event}.handlers.{self.config_key}"


# Retired keys whose behaviour did NOT go away but moved to a pseudo-event.
#
# A key in RETIRED_HANDLERS is accepted silently at startup, which is right for
# a handler that is gone, and wrong for one that merely moved: a client who
# keeps `stop.hedging_language_detector` after the move still has a config that
# says the detector is on, while nothing runs it (Plan 00362, report §2). Every
# key here MUST also be in RETIRED_HANDLERS; the audit checks this map first so
# it can name the new home, and the upgrade merge moves the entry there.
RELOCATED_HANDLERS: dict[str, HandlerRelocation] = {
    "hedging_language_detector": HandlerRelocation(
        pseudo_event="nitpick", config_key="hedging_language"
    ),
    "dismissive_language_detector": HandlerRelocation(
        pseudo_event="nitpick", config_key="dismissive_language"
    ),
}
