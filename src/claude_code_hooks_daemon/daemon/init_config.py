"""Configuration initialization module.

Provides template generation for hooks-daemon.yaml configuration files.
Supports minimal and full configuration modes with helpful comments.
"""

from typing import Literal

from claude_code_hooks_daemon.utils.container_detection import is_container_environment


def _get_enforcement_line() -> str:
    """Generate enforcement config line based on container detection.

    Returns:
        Configuration line for enforce_single_daemon_process setting.
        Auto-enabled if container detected, commented out otherwise.
    """
    in_container = is_container_environment()
    if in_container:
        return "  enforce_single_daemon_process: true   # Auto-enabled (container detected)\n"
    else:
        return "  # enforce_single_daemon_process: false  # Enable to prevent multiple daemon instances (auto-enabled in containers)\n"


# daemon.omit_permission_surface (Plan 00474). Shipped commented out, so the
# generated settings stay as before.
_PERMISSION_SURFACE_LINE = (
    "  # omit_permission_surface: true  # No PermissionRequest hook, no permissions.deny rules\n"
    "  #   (keeps Claude Code's rm prompt off in bypass sessions; lowers defence in depth\n"
    "  #   elsewhere). `hooks-daemon permission-surface` prints the entries for user settings\n"
)

# daemon.chain (Plan 00242). Shipped OFF: a terminal deny short-circuits the
# chain. ON keeps running after a deny and merges every violation into one
# response — costs the extra handlers' time on the blocked path.
_CHAIN_BLOCK = (
    "  chain:\n"
    "    collect_all_violations: false  # true = report EVERY violation of a tool call in one response\n"
)

# daemon.transport (Plan 00529). relay_enabled is left to the TransportConfig
# model default, which is on where a relay binary can run (Linux x86_64 and
# aarch64) and off elsewhere; set it to false for the legacy bash transport.
# relay_source auto builds with a musl-capable rustc, else downloads the
# digest-verified release asset.
_TRANSPORT_BLOCK = (
    "  transport:\n"
    "    relay_source: auto    # build with rustc + musl target, else digest-verified download\n"
)


# claude_md.ownership (Plan 00599): the sentence that leads the injected CLAUDE.md
# block, and the hint drops that follow from it. Ships ON.
_CLAUDE_MD_BLOCK = (
    "\n"
    "# The injected CLAUDE.md block\n"
    "claude_md:\n"
    "  ownership: own   # own | off | custom. own: lead the block with 'This codebase is yours' and\n"
    "                   # drop short ownership hints. Costs: ~1.5x output tokens, unrequested tests/docs,\n"
    "                   # sometimes changed behaviour; review the diff, not the summary. Use off where\n"
    "                   # you own the code and want minimal change.\n"
    "  # ownership_text: 'This codebase is yours except vendor/ ...'  # required with ownership: custom\n"
)


# branches (Plan 00558): one block for the branch inventory, guards and CLI.
# Written out at the model defaults so a project sees every key it can set.
_BRANCHES_BLOCK = (
    "\n"
    "# Branch WIP limit and hygiene (one block read by the sweep, the guards and the CLI)\n"
    "branches:\n"
    "  default: auto              # auto = origin/HEAD, then local main, then master; or a name\n"
    "  remote: origin             # the remote whose refs count and whose deletes are judged\n"
    "  integration_lines: []      # globs, e.g. ['release/*']: merge targets, never counted\n"
    "  exempt: []                 # globs: never counted, judged or deleted by an agent\n"
    "  protected_names: [main, master, develop, trunk]\n"
    "  wip:\n"
    "    cap: 10                  # open work branches allowed, repository-wide\n"
    "    mode: block              # block | warn | off\n"
    "    count_remote: true       # remote-only branches count; identical tips count once\n"
    "    creation_grace: 2        # creation is denied only at cap + this; below it warns\n"
    "    stack_max_depth: 2       # a stack of dependent branches counts 1 up to this depth\n"
    "  parked:                    # branch-park'd branches: their own pool, not wip.cap\n"
    "    cap: null                # null = wip.cap\n"
    "    max_age_days: null       # null = the dormancy preset's block_days\n"
    "    mode: block              # block | warn | off\n"
    "  park:                      # what branch-park does by default\n"
    "    commit: false            # true = also write a park commit on the branch tip\n"
    "    push: false              # true = push the branch after parking it\n"
    "  merged:                    # merged but not deleted: branch-sweep --clean --apply clears them\n"
    "    cap: null                # null = wip.cap\n"
    "    max_age_days: null       # how long a branch-keep lasts; null = block_days\n"
    "    mode: block              # block | warn | off\n"
    "  bot_owned: ['dependabot/*'] # globs: in no pool, never counted or cleaned\n"
    "  duplicates:\n"
    "    mode: warn               # warn | off\n"
    "  dormancy:\n"
    "    preset: standard         # standard (7/14/30 days) | strict (3/3/7)\n"
    "    advisory_days: null      # null = the preset's value\n"
    "    noisy_days: null\n"
    "    block_days: null\n"
    "    mode: block              # block | warn | off\n"
    "  stop_guard:\n"
    "    mode: block              # block | warn | off\n"
    "    unpushed_subagent: block # block | advise | off\n"
    "    include_default: false\n"
    "  force_removal:\n"
    "    mode: block              # block | off\n"
    "  evacuation:\n"
    "    mode: block              # block | warn | off\n"
    "  cleanup_after_merge:\n"
    "    mode: act                # act | advise | off (set `mode: advise` to opt out of deleting)\n"
    "    # regenerable: [...]     # ignored stores branch-sweep --clean may lose\n"
    "  sweep:\n"
    "    budget_ms: 3000          # wall-clock budget for the per-branch inventory steps\n"
    "    behind_threshold: 50     # commits behind the default branch that earn a warning\n"
)


class ConfigTemplate:
    """Generate configuration templates for hooks-daemon.yaml.

    Provides two modes:
    - minimal: Essential configuration with no examples
    - full: Complete configuration with all hook events and example handlers
    """

    @staticmethod
    def generate_minimal() -> str:
        """Generate minimal configuration template.

        Returns:
            YAML configuration string with essential fields only
        """
        enforcement_line = _get_enforcement_line()
        return (
            'version: "1.0"\n'
            "\n"
            "# Daemon Settings\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600  # Auto-shutdown after 10 minutes\n"
            "  log_level: INFO            # DEBUG, INFO, WARNING, ERROR\n"
            + enforcement_line
            + _PERMISSION_SURFACE_LINE
            + _CHAIN_BLOCK
            + _TRANSPORT_BLOCK
            + "\n"
            "# Handler Configuration\n"
            "# Enable/disable handlers per event type\n"
            "# Priority: lower numbers run first (5-60 range)\n"
            "\n"
            "handlers:\n"
            "  # PreToolUse - Before tool execution\n"
            "  pre_tool_use: {}\n"
            "\n"
            "  # PostToolUse - After tool execution\n"
            "  post_tool_use: {}\n"
            "\n"
            "  # PostToolUseFailure - After a tool call fails\n"
            "  post_tool_use_failure: {}\n"
            "\n"
            "  # PermissionRequest - Auto-approve decisions\n"
            "  permission_request: {}\n"
            "\n"
            "  # Notification - Custom notification handling\n"
            "  notification: {}\n"
            "\n"
            "  # UserPromptSubmit - Context injection before processing\n"
            "  user_prompt_submit: {}\n"
            "\n"
            "  # SessionStart - Initialize environment\n"
            "  session_start: {}\n"
            "\n"
            "  # SessionEnd - Cleanup on exit\n"
            "  session_end: {}\n"
            "\n"
            "  # Stop - Control agent continuation\n"
            "  stop: {}\n"
            "\n"
            "  # SubagentStop - Control subagent continuation\n"
            "  subagent_stop: {}\n"
            "\n"
            "  # PreCompact - Before conversation compaction\n"
            "  pre_compact: {}\n"
            "\n"
            "  # Status - Status line generation\n"
            "  status_line: {}\n"
            "\n"
            "# Daemon plugins: custom handler modules (not Claude Code plugins)\n"
            "plugins:\n"
            "  paths: []\n"
            "  plugins: []\n" + _CLAUDE_MD_BLOCK
        )

    @staticmethod
    def generate_full() -> str:
        """Generate full configuration template with examples.

        Returns:
            YAML configuration string with all hook events and example handlers
        """
        enforcement_line = _get_enforcement_line()
        return (
            'version: "1.0"\n'
            "\n"
            "# Daemon Settings\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600  # Auto-shutdown after 10 minutes\n"
            "  log_level: INFO            # DEBUG, INFO, WARNING, ERROR\n"
            + enforcement_line
            + _PERMISSION_SURFACE_LINE
            + _CHAIN_BLOCK
            + _TRANSPORT_BLOCK
            + "\n"
            "# Handler Configuration\n"
            "# Enable/disable handlers per event type\n"
            "# Priority: lower numbers run first (5-60 range)\n"
            "\n"
            "handlers:\n"
            "  # PreToolUse - Before tool execution\n"
            "  pre_tool_use:\n"
            "    usage_pause_tool_gate: {enabled: true, priority: 9}  # A usage-paused session may use only the cron and wind-up tools. Inert unless a usage pause is recorded\n"
            "    # SAFETY HANDLERS (Priority 10-20)\n"
            "    usage_spawn_cutoff: {enabled: true, priority: 10}  # Near the usage limit (97% default) no new Agent/Task, Workflow or background Bash\n"
            "    destructive_git: {enabled: true, priority: 10}   # Block git reset --hard, clean -f\n"
            "    daemon_location_guard: {enabled: true, priority: 11}  # Prevent cd into .claude/hooks-daemon\n"
            "    sed_blocker: {enabled: true, priority: 10}       # Block sed (use Edit tool instead)\n"
            "    pip_break_system: {enabled: true, priority: 10}  # Block pip --break-system-packages\n"
            "    sudo_pip: {enabled: true, priority: 10}          # Block sudo pip\n"
            "    host_command_guard: {enabled: true, priority: 10}  # Block docker host-root mounts, gh auth token; human only: non-PyPI pip index, crontab -r\n"
            "    curl_pipe_shell: {enabled: true, priority: 10}   # Block curl | bash patterns\n"
            "    lock_file_edit_blocker: {enabled: true, priority: 10}  # Block direct editing of package manager lock files\n"
            "    scratch_keep_marker_guard: {enabled: true, priority: 18}  # Only a human writes .scratch-keep (pins a scratch entry for ever)\n"
            "    scratch_cap_guard: {enabled: true, priority: 19}  # Deny new directory trees in scratch at the block cap (scratch.caps)\n"
            "    scratch_unowned_entry: {enabled: true, priority: 46}  # Advise on a new entry made directly in a scratch root (scratch.sweep.unowned_entry)\n"
            # Plan 00499: opt-in; does nothing until `paths` lists repository-relative globs.
            "    write_protected_paths: {enabled: false, priority: 18, options: {paths: []}}  # Paths agents may read but never write, move onto or delete\n"
            # On by default (Plan 00117): prefix-positive gate on AskUserQuestion
            # (Plan 00108) -- pausing the session is a privilege that must carry
            # a declared reason. Disable via enabled: false for fully unattended
            # workflows that need every question auto-dismissed.
            "    ask_user_question_blocker: {enabled: true, priority: 10}  "
            "# Block AskUserQuestion unless every question is `ASKING BECAUSE:`-prefixed\n"
            "    absolute_path: {enabled: true, priority: 12}     # Require absolute paths\n"
            "    error_hiding_blocker: {enabled: true, priority: 13}  # Block error-hiding patterns (|| true, except: pass, catch(e){})\n"
            "    security_antipattern: {enabled: true, priority: 14}  # Block hardcoded secrets and injection patterns\n"
            # Inert until configured: public_patterns defaults to empty and the
            # secret word list defaults to a gitignored path that does not exist
            # in a fresh project. Registered enabled anyway so that adding terms
            # is a one-line config edit rather than also discovering the handler
            # exists -- a guard nobody knows about protects nobody.
            "    sensitive_content: {enabled: true, priority: 14}  # Block configured public patterns + gitignored secret word list\n"
            # On by default (Plan 00259): publishing mints a claude.ai URL for a
            # locally-rendered page, and that is the one disclosure path with no
            # guard. Read-only `action: "list"` stays allowed. Only a human may
            # lift this -- the handler deliberately has no agent-side hatch.
            "    artifact_publish_blocker: {enabled: true, priority: 14}  # Block publishing artefacts outside the project\n"
            # Plan 00403: the hooks-daemon tracker is PUBLIC and an issue cannot
            # be retracted, so an upstream report's body must come from
            # `hooks-daemon issue-report` rather than being typed by hand. Only
            # `gh issue create` against THIS daemon's repo is judged -- a
            # project's own issues, and every comment/list/view, are untouched.
            "    issue_filing_gate: {enabled: true, priority: 14}  # Upstream issue bodies must come from the generator\n"
            # Plan 00423: a session cron belongs to the session that declared it,
            # and a subagent cannot know why it exists. SUB-scoped, so the main
            # thread's own CronDelete is untouched.
            "    subagent_cron_delete_blocker: {enabled: true, priority: 14}  # A subagent deletes no session cron\n"
            # Ledger 00474 N264: a subagent's edits landed in a SIBLING branch's
            # worktree. SUB-scoped; judges only a subagent whose cwd is a linked
            # worktree, and only a write into another checkout of that repository.
            "    subagent_worktree_write_guard: {enabled: true, priority: 14}  # A subagent writes only in its own worktree\n"
            # Plan 00272: protected files (vault passwords, *.secret*, SSH keys)
            # must never have their CONTENTS read into context by any route.
            # Presence/metadata stay available via `hooks-daemon secret-meta`.
            # No agent escape hatch — a human edits this block to lift it.
            "    secret_file_guard: {enabled: true, priority: 14}  # Deny reads of protected secret files (contents never enter context)\n"
            # Opt-in (Plan 00278 Phase 3d.1): closes the git/grep channel that
            # flaggable_work_advisor can only advise about. Inert until
            # flaggable_path_globs is configured.
            "    flaggable_content_channel_guard: {enabled: false, priority: 14}  "
            "# Deny content-revealing git/grep over configured flaggable paths (opt-in)\n"
            # Opt-in (Plan 00278 Phase 3d.2): pre-seeded with the DETAIL
            # marker glob, so enabling it needs no further configuration.
            "    quarantine_artefact_read_guard: {enabled: false, priority: 14}  "
            "# Deny reading a *-opus-security-DETAIL* artefact from the main context (opt-in)\n"
            # On by default (Plan 00261): Write replaces a file wholesale, and the
            # harness does not enforce its own documented read-before-overwrite
            # contract under bypassPermissions. New files are never blocked.
            "    write_clobber_guard: {enabled: true, priority: 16}  # Block Write to an existing file not read this session\n"
            "    root_recursion_guard: {enabled: true, priority: 13}  # Block recursive scans (grep -r, find, rg) rooted at / /proc /sys ~ $HOME\n"
            # Plan 00363: the Bash tool runs every command through
            # `bash -c "<command>"`, so a `pgrep -f` pattern is always in the
            # calling shell's own argv and the probe finds itself. A reported
            # waiter idled a whole night on exactly that. Denies rather than
            # advises -- an advisory in a background waiter is read by nobody.
            "    self_matching_process_probe: {enabled: true, priority: 17}  "
            "# Block a pgrep/pkill/ps|grep probe that matches the calling shell's own argv\n"
            "    pipe_blocker: {enabled: true, priority: 15}      # Block dangerous pipe patterns\n"
            "    worktree_file_copy: {enabled: true, priority: 15}  # Prevent worktree file copies\n"
            # Plan 00333: an out-of-root path escapes every other path rule at
            # once, because they are all expressed in repo-relative coordinates.
            "    project_containment: {enabled: true, priority: 14}  # No writes outside the repo\n"
            "    dangerous_permissions: {enabled: true, priority: 15}  # Block chmod 777, chown root\n"
            "    git_stash: {enabled: true, priority: 20}         # Warn about git stash\n"
            # On by default (Plan 00275): "Fixes #123" auto-closes the issue on
            # the default branch, cannot be disabled repo-side, and is written
            # accidentally. No agent-side hatch: a project that wants
            # auto-close disables the handler instead.
            "    github_auto_close_keywords: {enabled: true, priority: 18}  "
            "# Block GitHub auto-closing keyword refs (Fixes #N) in git messages\n"
            "    git_message_backtick: {enabled: true, priority: 20}  "
            "# Block backticks in a double-quoted git -m (bash executes them)\n"
            "    ancestry_preserving_merge: {enabled: true, priority: 19}  "
            "# Landings are merge commits: squash routes, ff landings, direct pushes\n"
            "    merge_to_main_approval: {enabled: true, priority: 20}  "
            "# A human approves a parent-to-main merge when worktree.merge_to_main_requires_human_approval is true\n"
            "    human_approval_check: {enabled: false, priority: 21, options: {mode: advise, coordinator_seats_only: true}}  "
            "# A coordinator team seat's push/delete/chmod/merge-to-main cites a human's questions-room line (advise only annotates)\n"
            "    host_seat_lane_guard: {enabled: true, priority: 21, options: {mode: advise}}  "
            "# A teamchat seat with duty host runs no test/build/lint/QA command\n"
            "    seat_terminal_wait_guard: {enabled: true, priority: 21}  "
            "# A teamchat seat opens no plan-mode dialog (EnterPlanMode; ExitPlanMode allowed): nobody watches its terminal\n"
            "\n"
            "    # CODE QUALITY HANDLERS (Priority 25-35)\n"
            "    qa_suppression: {enabled: true, priority: 30}  # Unified multi-language QA suppression blocker (11 languages)\n"
            "    comment_changelog: {enabled: true, priority: 31}  # Block changelog narrative in code comments (12 languages)\n"
            "    comment_size: {enabled: true, priority: 33}  # Cap comment length; only growing an over-limit comment is blocked\n"
            # Plan 00463: opt-in, and inert until the project declares its own
            # full_qa_patterns -- a client's full-QA commands cannot be known here.
            "    subagent_full_qa_blocker: {enabled: false, priority: 32}  "
            "# Opt-in: a sub-agent may not run the full QA suite (declare full_qa_patterns)\n"
            "    verification_result_gate: {enabled: true, priority: 34}  # Advise when a verifier's result is never consumed before a mutator\n"
            "    bash_safe_mode: {enabled: true, priority: 36, options: {only_with_mutator: true}}  "
            "# Require a set safety prelude (or && chaining) on sequenced Bash that contains a mutator\n"
            "    plan_number_helper: {enabled: true, priority: 30}  # Provide correct next plan number\n"
            "    plan_journal_guard: {enabled: true, priority: 31}  # Journal entries only via mkplan.bash --journal\n"
            "    plan_status_snapshot: {enabled: true, priority: 30}  "
            "# Record a PLAN.md's pre-write status for goal_injection (post_tool_use) to consume as ground truth\n"
            "    markdown_organization:  # Plan tracking and markdown organization\n"
            "      enabled: true\n"
            "      priority: 35\n"
            "      # Docs: docs/guides/handlers/markdown_organization.md\n"
            "      options:\n"
            '        track_plans_in_project: "CLAUDE/Plan"           # Path to plan folder\n'
            '        plan_workflow_docs: "CLAUDE/PlanWorkflow.md"    # Path to workflow doc\n'
            "        # extra_allowed_markdown_paths: ADDS locations on top of built-ins (preferred).\n"
            '        #   - "^\\\\.github/.*\\\\.md$"\n'
            "        # allowed_markdown_paths: OVERRIDES built-in path rules (legacy). See HANDLER_REFERENCE.md.\n"
            '        #   - "^CLAUDE/.*\\\\.md$"\n'
            '        #   - "^docs/.*\\\\.md$"\n'
            "\n"
            "    lsp_enforcement: {enabled: false, priority: 38}  # Steer toward LSP tools instead of Grep\n"
            "    reference_repo_freshness: {enabled: true, priority: 39}  # Gate reads of a stale reference clone (see reference_repos below)\n"
            "\n"
            "    # WORKFLOW HANDLERS (Priority 36-55)\n"
            "    # Vendored remote docs must declare their source. Inert until the\n"
            "    # remote-docs tree exists, so it is safe to ship on.\n"
            "    remote_docs_provenance: {enabled: true, priority: 36}\n"
            "    remote_docs_routing: {enabled: true, priority: 37}  # Route a WebFetch to the vendored copy\n"
            "    remote_docs_commit_gate: {enabled: true, priority: 38}  # Staged backstop for bash-written remote docs\n"
            "\n"
            "    tdd_enforcement:  # Enforce test-first development\n"
            "      enabled: true\n"
            "      priority: 15\n"
            "      # options:\n"
            "      #   # Restrict TDD enforcement to specific languages (default: ALL languages)\n"
            "      #   # Uncomment and list only the languages you want enforced.\n"
            "      #   # If omitted or empty, ALL 11 languages are enforced.\n"
            "      #   languages:\n"
            "      #     - Python\n"
            "      #     - Go\n"
            "      #     - JavaScript/TypeScript\n"
            "      #     - PHP\n"
            "      #     - Rust\n"
            "      #     - Java\n"
            "      #     - C#\n"
            "      #     - Kotlin\n"
            "      #     - Ruby\n"
            "      #     - Swift\n"
            "      #     - Dart\n"
            "    gh_issue_comments: {enabled: true, priority: 40}  # Require --json with body and comments on gh issue view\n"
            "    branch_creation_guard: {enabled: true, priority: 40}  # Warn at branches.wip.cap, deny a new branch past it plus creation_grace (Plan 00558)\n"
            "    branch_pool_pressure_advisor: {enabled: true, priority: 20}  # Warn as a branch pool fills; every tool call at 90 percent (Plan 00619)\n"
            "    gh_pr_comments: {enabled: true, priority: 40}    # Require --json with body and comments on gh pr view\n"
            # Plan 00602: opt-in; a project that runs suites in the foreground on purpose keeps it off.
            "    long_running_command_guard: {enabled: false, priority: 40, options: {mode: deny, threshold_seconds: 30}}  # Deny a long foreground Bash call in the main thread; use run_in_background (Plan 00602)\n"
            # Plan 00490: opt-in until it has run in the daemon's own repository for a while.
            "    github_issue_assignment_guard: {enabled: false, priority: 53}  # Issue-tied work needs the issue assigned to you and an approved author\n"
            "    plan_time_estimates: {enabled: true, priority: 40}  # Block time estimates in plans\n"
            "    conflict_marker_commit_gate: {enabled: true, priority: 42, options: {exclude_paths: []}}  # Deny a commit whose added lines carry a merge-conflict marker, raw or formatter-disguised; exclude_paths for documented examples\n"
            "    staged_lint_gate: {enabled: true, priority: 43}  # Cheap syntax-check backstop over staged files on git commit (warn-first)\n"
            "    plan_close_approval: {enabled: true, priority: 43}  # A human closes a plan when plan_workflow.close_requires_human_approval is true\n"
            "    plan_qa_edit: {enabled: true, priority: 44}      # Plan QA lint on PLAN.md writes\n"
            "    plan_qa_commit_gate: {enabled: true, priority: 44}  # Cross-file plan checks on git commit (warn-first)\n"
            "    global_npm_advisor: {enabled: true, priority: 40}  # Advise on npm install -g (non-blocking)\n"
            "    plan_workflow: {enabled: true, priority: 45}     # Guidance when creating plans\n"
            "    agent_isolation_advisor: {enabled: true, priority: 46}  # Advise worktree isolation for concurrent agents (non-blocking)\n"
            "    agent_dispatch_recorder: {enabled: true, priority: 46}  # Record name -> subagent_type of a named Agent dispatch (silent)\n"
            # Plan 00471 L2: advisory at the soft band; the hard band ships off.
            "    subagent_context_budget: {enabled: true, priority: 39, options: {soft_tokens: 300000, hard_tokens: null}}  # Tell a subagent past its context budget to hand off\n"
            "    resume_guard: {enabled: true, priority: 39, options: {mode: advise, max_resume_tokens: 250000}}  # Advise against cold-resuming a large stopped agent\n"
            "    spawn_rate_advisor: {enabled: true, priority: 60, options: {max_concurrent: null, advise_pct: 80}}  # Advise near the five-hour limit on a spawn (concurrency cap off)\n"
            "    review_round_advisor: {enabled: false, priority: 60}  # From review round 4 on one plan/branch, advise comparing findings (opt-in)\n"
            # Plan 00472: advisory only; empty ceiling and floor tables for clients.
            "    subagent_tier_advisor: {enabled: true, priority: 60, options: {mode: advise, default_ceiling: null, types: {}, role_floors: {}}}  # Name a cheaper tier on an inherited top tier or an explicit up-override\n"
            "    workflow_fanout_advisor: {enabled: true, priority: 60}  # Name a Workflow script's agent count, model-less sites and per-family ceiling\n"
            "    installed_plugin_edit_advisor: {enabled: true, priority: 42}  # Advise when a write lands in an installed Claude Code plugin's files (non-blocking)\n"
            "    dispatch_declaration: {enabled: true, priority: 48}  # Advise/enforce a file-handoff declaration on Task dispatch\n"
            "    detached_head_commit_guard: {enabled: true, priority: 20}  # Refuse git commit on a detached HEAD\n"
            "    branch_reject_dispatch_gate: {enabled: true, priority: 59}  # Admit a branch-reject reviewer only on the daemon's exact prompt\n"
            "    docs_qa_edit: {enabled: true, priority: 47}      # Docs QA lint on documentation writes (fires only when documentation.enabled)\n"
            "    docs_qa_commit_gate: {enabled: true, priority: 47}  # STAGED docs QA gate on git commit (fires only when documentation.enabled; warn-first)\n"
            "    guard_config_commit_gate: {enabled: true, priority: 49}  # Report a commit whose hooks-daemon.yaml weakens a guard; reports only, never denies\n"
            "    npm_command: {enabled: true, priority: 50}       # Restrict npm commands to approved list\n"
            "    validate_instruction_content: {enabled: true, priority: 50}  # Block ephemeral content in CLAUDE.md/README.md\n"
            "    web_search_year: {enabled: true, priority: 55}   # Fix outdated years in searches\n"
            "\n"
            "    # ADVISORY HANDLERS (Priority 56-60)\n"
            "    merge_qa_advisor: {enabled: true, priority: 59}  # Advise the static checks when a merged work branch has no recorded green llm_qa.py changed run (non-blocking)\n"
            "    daemon_docs_guard: {enabled: true, priority: 57}  # Warn when reading from daemon internal CLAUDE/ docs\n"
            "    flaggable_work_advisor: {enabled: false, priority: 58}  # Delegate-first advisory for safeguard-flaggable work (opt-in; Plan 00278)\n"
            "    british_english: {enabled: true, priority: 60}   # Warn about American English\n"
            "\n"
            "  # PostToolUse - After tool execution\n"
            "  post_tool_use:\n"
            "    git_hooks_executable_fixer: {enabled: true, priority: 26}  # Auto-fix non-executable git hooks\n"
            "    lint_on_edit: {enabled: true, priority: 25}  # Language-aware lint validation after Write/Edit\n"
            "    validate_eslint_on_write: {enabled: true, priority: 10}  # Run ESLint after file writes\n"
            "    background_process_tracker: {enabled: true, priority: 27}  # Track backgrounded processes; advise harvest-background (never kills)\n"
            "    command_hints: {enabled: true, priority: 28}  # Config-driven advisory reminder after a configured command\n"
            "    recovery_cron_advisor: {enabled: true, priority: 29}    # Advise on failsafe recovery cron lifecycle (opt-out)\n"
            "    goal_injection: {enabled: false, priority: 30}  # Write <session>.goal-intent for the ccy supervisor on plan flip to In Progress (opt-in). Ledger 00466 RV6-M1: MUST stay below markdown_table_formatter's priority\n"
            "    markdown_table_formatter: {enabled: true, priority: 31}  # Auto-format markdown tables via mdformat. Ledger 00466 RV6-M1: MUST stay above goal_injection's priority\n"
            "    budget_exhaustion_detector: {enabled: true, priority: 32}  # Advisory on a WebSearch budget-refusal or a sub-agent usage-limit termination (channel-scoped, opt-out)\n"
            "    model_downgrade_recorder: {enabled: true, priority: 33}  # Publish <session>.model-downgrade so the ccy supervisor can tell a machine downgrade from your own /model (opt-out)\n"
            "    dispatch_model_recorder: {enabled: true, priority: 33}  # Record the model an Agent dispatch resolved to, for hooks-daemon tiers (silent)\n"
            "    branch_reject_agent_binder: {enabled: true, priority: 33}  # Bind a branch-reject reviewer dispatch to its agentId (silent)\n"
            "    merge_qa_report: {enabled: true, priority: 34}  # Post-hoc plan/docs QA report on what a git merge/pull/rebase introduced (fires only when plan/docs QA sweeps are active)\n"
            "    daemon_sync_after_merge: {enabled: true, priority: 35}  # A merge/pull/rebase that changed daemon config or handler code leaves the running daemon stale -- advises a restart, naming the paths\n"
            "    cleanup_after_merge: {enabled: true, priority: 39}  # After a merge into the default branch, delete or advise deleting the merged branch per branches.cleanup_after_merge.mode (Plan 00558)\n"
            "    ci_state_reading: {enabled: true, priority: 44}  # On a coordinator seat, read gh run list / run view --json / pr checks output as queued, stuck, pending or unknown; advisory (Plan 00636)\n"
            "    evacuation_recorder: {enabled: true, priority: 41}  # Remember this turn's evacuated worktrees and branches so destroying them later in the turn is denied (Plan 00558)\n"
            "    branch_touch_recorder: {enabled: true, priority: 40}  # Record each branch's creator and the sessions/agents that touched it in git config (Plan 00558)\n"
            "    scratch_inventory_refresher: {enabled: true, priority: 42}  # Refresh untracked/scratch-inventory.json in the background after a Bash command creates a directory under scratch (silent, Plan 00627)\n"
            "    cron_record_keeper: {enabled: true, priority: 36}  # Record each CronCreate/CronDelete so cron_stop_enforcer can refresh a job before the 7-day cron expiry (silent bookkeeping, opt-out)\n"
            "    plan_fact_check_feed: {enabled: false, priority: 37}  # Debounce plan edits; the next tool call asks the session to dispatch hooks-daemon-plan-fact-checker on the diff (opt-in, never blocks, Plan 00480)\n"
            "    operator_signal_notice: {enabled: true, priority: 38}  # Add a pending host reboot/shutdown warning as context at the next tool call, once per signal; never touches the signal file (opt-out, Plan 00508)\n"
            "\n"
            "  # PostToolUseFailure - After a tool call fails\n"
            "  post_tool_use_failure:\n"
            "    agent_terminated_early_failure_detector: {enabled: true, priority: 10}  # A foreground Agent/Task dispatch killed by a usage limit surfaces here (its error field), never on PostToolUse (opt-out)\n"
            "    branch_reject_dispatch_releaser: {enabled: true, priority: 20}  # Release a branch-reject dispatch whose Agent call the harness rejected, so its prompt can run again; silent (opt-out)\n"
            "\n"
            "  # PermissionRequest - Auto-approve decisions\n"
            "  permission_request:\n"
            "    auto_approve_reads: {enabled: true, priority: 10}  # Auto-approve read-only operations\n"
            "    seat_permission_prompt_guard: {enabled: true, priority: 20}  "
            "# A teamchat seat's permission prompt is denied with a bus route: nobody watches its terminal\n"
            "\n"
            "  # Notification - A usage-limit wait ended (the handler records it; limit_rebrief answers at the next prompt)\n"
            "  notification:\n"
            "    quota_resume_recorder: {enabled: true, priority: 50}  # Record a quota_auto_resume_* notification\n"
            "\n"
            "  # StopFailure - A turn that ended on an API error\n"
            "  stop_failure:\n"
            "    stop_failure_recorder: {enabled: true, priority: 50}  # Record a rate_limit / authentication_failed / cloud_credential_error turn; the usage indicator shows it\n"
            "\n"
            "  # UserPromptSubmit - Context injection before processing\n"
            "  user_prompt_submit:\n"
            "    branch_pool_pressure_prompt: {enabled: true, priority: 44}  # Warn as a branch pool fills; every prompt at 90 percent (Plan 00619)\n"
            "    usage_pause_gate: {enabled: true, priority: 9}  # Pause the session at its host usage ceiling and resume it. Inert unless `hosts:` gives this host a usage_ceiling\n"
            "    git_context_injector: {enabled: true, priority: 20}  # Inject git context into prompts\n"
            "    failsafe_cron_blockage_suppressor: {enabled: true, priority: 37}  # Suppress a delivered failsafe-cron tick while the session is blocked only on human input\n"
            "    stop_failure_resolver: {enabled: true, priority: 38}  # A later prompt resolves the session's recorded StopFailure, so the status line drops its chip\n"
            "    limit_rebrief: {enabled: true, priority: 39}  # One-shot re-brief after a usage-limit resume; names a background/teammate agent a limit killed\n"
            "    evacuation_turn_marker: {enabled: true, priority: 43}  # Advance the main thread's turn so evacuation records expire (Plan 00558)\n"
            "    focus_mode_trigger: {enabled: true, priority: 41}  # `hooks-daemon focus <task>` / `focus off` at the start of a prompt turns the session's focus mode on or off\n"
            "    idle_housekeeping_advisory: {enabled: false, priority: 56}  # Report-first idle housekeeping (beta, opt-in)\n"
            "    owner_directives_register: {enabled: true, priority: 54}  # Replay the owner's recorded directives to a coordinator seat. Silent until options.directives lists one\n"
            "\n"
            "  # SessionStart - Initialize environment\n"
            "  session_start:\n"
            "    disclosure_reset_session_start: {enabled: true, priority: 15}  # Reset per-agent rule-disclosure state on every SessionStart\n"
            "    project_handler_load_checker: {enabled: true, priority: 50}  # Loud alert when project handlers fail to load\n"
            "    hook_registration_checker: {enabled: true, priority: 51}  # Validate hook registrations in settings.json\n"
            "    plugin_hooks_advisor: {enabled: true, priority: 51}  # Name enabled Claude Code plugins that ship hooks (non-blocking)\n"
            "    optimal_config_checker: {enabled: true, priority: 52}  # Check Claude Code env for optimal settings\n"
            "    git_filemode_checker: {enabled: true, priority: 53}  # Warn when git core.fileMode=false\n"
            "    pre_push_hook_gap_checker: {enabled: true, priority: 53}  # Warn when core.hooksPath leaves the pre-push landing hook unable to run\n"
            "    gitignore_safety_checker: {enabled: true, priority: 54}  # Warn when required .claude/ paths are not gitignored\n"
            "    git_upstream_checker: {enabled: true, priority: 56, options: {auto_fetch: true}}  # Full fetch + advise pull when behind upstream; mode unset = warn (auto-pull in single-branch mode)\n"
            "    branch_sweep: {enabled: true, priority: 56}  # Summarise branches contained nowhere, merged, dormant or over branches.wip.cap (non-blocking)\n"
            "    scratch_sweep: {enabled: true, priority: 56}  # Create and announce this session's scratch directory (non-blocking)\n"
            "    reference_repo_sweep: {enabled: true, priority: 71}  # Fetch governed reference clones; silent when all are current\n"
            "    routine_qa_sweep: {enabled: false, priority: 72}  # Report recurring work that has stopped recurring; silent when the Routine tree is clean (opt-in)\n"
            "    session_actions_directive: {enabled: false, priority: 73}  # Write <session>.session-actions so the ccy supervisor types one directive when a SessionStart verifier is failing (opt-in)\n"
            "    autonomy_notice: {enabled: true, priority: 47}  # Say once that autonomy is off in this environment (silent while the top-level autonomy block allows it)\n"
            "    work_queue_rebrief: {enabled: true, priority: 48}  # On resume/compact, list the agents the durable work queue records as running; silent when none\n"
            "    coordinator_board: {enabled: true, priority: 48}  # On a team coordinator seat, name `teamchat status` as the board for peers' state; silent off one (Plan 00636)\n"
            "    coordinator_conduct: {enabled: true, priority: 48}  # On a team coordinator seat, the bus conduct note; on resume/compact, what to re-read; silent off one (Plan 00636)\n"
            "    guard_config_drift: {enabled: true, priority: 49}  # Report a working-tree hooks-daemon.yaml that weakens a guard relative to the committed one; silent when they agree\n"
            "    suggest_status_line: {enabled: true, priority: 55}  # Suggest status line setup\n"
            "    version_check: {enabled: true, priority: 55}  # Check for daemon updates on new sessions\n"
            "    plan_qa_sweep: {enabled: true, priority: 57}  # Plan-tree drift report (silent when clean)\n"
            "    ccy_supervisor_integrity: {enabled: true, priority: 58}  # Warn when the ccy supervisor is armed but its files are unsafe\n"
            "    plan_workflow_asset_checker: {enabled: true, priority: 59}  # Advise when plan_workflow is enabled but its assets are missing\n"
            "    deployed_artefact_drift: {enabled: true, priority: 59}  # Report a deployed daemon-owned file that differs from its template\n"
            "    contract_staleness: {enabled: true, priority: 60}  # Advise a hooks-contract refresh when Claude Code outruns the vendored audit\n"
            "    remote_docs_staleness: {enabled: true, priority: 68}  # Report vendored remote docs past their stale_after date\n"
            "    skill_opportunity_detector: {enabled: false, priority: 61}  # TTL-gated advisory to run `skill-scan` (opt-in; reads transcripts)\n"
            "    secret_file_hygiene_checker: {enabled: true, priority: 62}  # On-disk hygiene (gitignore/tracked/permissions) for protected paths\n"
            "    model_fallback_detector: {enabled: false, priority: 63}  # Opt-in (Plan 00278): loud SessionStart alert on a recorded model fallback. Probably leave OFF — it reports a fallback that already happened and is noisy; the downgrade_indicator status line shows a LIVE downgrade instead. Enable only to capture diagnostic snapshots for tuning delegation config.\n"
            "    docs_qa_sweep: {enabled: true, priority: 64}  # Whole-corpus docs drift report (fires only when documentation.enabled); silent when clean\n"
            "    unproven_venv_advisor: {enabled: true, priority: 72}  # List venvs the code cannot prove stale (missing or unreadable metadata, another view's slug) with evidence and the removal command; silent when there are none\n"
            "    forge_settings_advisor: {enabled: true, priority: 72}  # Name GitHub settings that undo merge-commit landings (squash/rebase merges, required linear history, force pushes on the default branch); new sessions only, gh api cached daily, fail-open\n"
            "    workflow_linter_advisor: {enabled: true, priority: 72}  # Suggest the actions-qa-ci workflow linter (release link, no install command) when .github/workflows/ has workflows and none uses it; new sessions only\n"
            "    relay_binary_checker: {enabled: true, priority: 72}  # Warn when daemon.transport.relay_enabled is true but the relay binary is missing or not executable, naming the path and the fix; silent otherwise\n"
            "    tool_disable_advisor: {enabled: false, priority: 65}  # Opt-in (Plan 00293): advise when a tool_policy.never_want tool is not disabled in project settings (never edits)\n"
            "    monorepo_detector: {enabled: true, priority: 66}  # Advise on an unconfigured monorepo shape (manifests found below the repo root, none at it)\n"
            "    config_optimisation_reminder: {enabled: true, priority: 67}  # Remind to re-run the config-optimisation review after an upgrade; silent once a run is recorded against the current version\n"
            "    lsp_noise_checker: {enabled: true, priority: 69}  # Every supported language (Python, TypeScript/JavaScript, Go, Rust, PHP): advise when its server isn't told to exclude a tree that is not project code, or its process predates that check\n"
            "    persistent_cron_assertor: {enabled: true, priority: 70}  # Re-state crons declared under persistent_crons so a new session can re-create them (Claude Code crons are session-only: durable has no effect and recurring jobs expire after 7 days). Inert until persistent_crons.enabled is true AND a job is declared, so this ships silent\n"
            "    failsafe_cron_session_advisor: {enabled: true, priority: 70}  # New sessions: reconcile the failsafe recovery cron from the start, not from the first plan write. Follows recovery_cron_advisor's switch; silent when the failsafe is declared under persistent_crons\n"
            "\n"
            "  # SessionEnd - no handlers ship today (cleanup removed in Plan 00237)\n"
            "  session_end: {}\n"
            "\n"
            "  # Stop - Control agent continuation. auto_continue_stop is terminal and\n"
            "  # matches nearly every stop; when it BLOCKS a stop nothing registered above\n"
            "  # (a greater priority number) runs (Plan 00237/00242) — put message-auditing\n"
            "  # handlers on nitpick. cron_stop_enforcer sits BELOW it (priority 7)\n"
            "  # deliberately, so it is not shadowed.\n"
            "  stop:\n"
            "    owner_wait_stop_guard: {enabled: true, priority: 3}  # Refuse a coordinator seat's waiting stop until each open owner thread got a notifying bus post. Inert unless this seat probes as a team coordinator\n"
            "    idle_workable_issue_stop_gate: {enabled: true, priority: 4}  # Refuse an idle stop while a workable issue is cached and nothing is in flight. Inert unless the project declares an issue-sdlc persistent cron\n"
            "    goal_loop_detector: {enabled: true, priority: 5}  # Detect a session looping on an unmet goal: goal-blocks it and clears the goal (mode: act, the default; observe only logs); never blocks a Stop\n"
            "    usage_pause_stop_gate: {enabled: true, priority: 6}  # A usage-paused session stops only once its crons are exactly the one resume cron. Inert unless a pause is recorded\n"
            "    cron_stop_enforcer: {enabled: true, priority: 7}  # Block a stop while a declared persistent_crons job is verified missing. Inert until persistent_crons.enabled is true AND a job is declared\n"
            "    branch_stop_guard: {enabled: true, priority: 9}  # Deny (three times at most) a stop that leaves a dirty worktree, unpushed commits or a merged branch; hourly noisy-dormancy line (Plan 00558)\n"
            "    teammate_reap_advisor: {enabled: true, priority: 9}  # Report the Stop payload's background_tasks count and name TaskStop. Advisory only, rate-limited; silent when the list is absent or empty\n"
            "    background_task_recorder: {enabled: true, priority: 9}  # Sensor: record finished agent tasks for spawn_rate_advisor's live count\n"
            "    auto_continue_stop: {enabled: true, priority: 15}  # Auto-continue after stop events\n"
            "\n"
            "  # SubagentStop - Plan 00237 removed the only two handlers; Plan 00307\n"
            "  # Task 3.1 adds the first live handler back; Plan 00416 adds the\n"
            "  # SubagentStop twin of cron_stop_enforcer, sitting BELOW\n"
            "  # subagent_report_size_blocker for the same shadowing reason.\n"
            "  subagent_stop:\n"
            "    cron_subagent_stop_enforcer: {enabled: true, priority: 7}  # SubagentStop twin of cron_stop_enforcer. Inert until persistent_crons.enabled is true AND a job is declared\n"
            "    subagent_report_path_verifier: {enabled: true, priority: 8}  # Block a stop whose final message claims a report file that is not on disk\n"
            "    subagent_cache_aggregator: {enabled: true, priority: 9}  # Sensor: record this agent's prompt-cache totals so the coordinator's status line can show SUB alongside MAIN\n"
            "    branch_subagent_stop_guard: {enabled: true, priority: 12}  # SubagentStop twin of branch_stop_guard: judge the branches this agent touched (Plan 00558)\n"
            "    branch_reject_verdict_recorder: {enabled: true, priority: 13}  # Record a branch-reject reviewer's verdict from its final stop (silent)\n"
            "    subagent_handoff_gate: {enabled: true, priority: 11}  # An agent past subagent_context_budget's hard_tokens writes its handoff before it stops\n"
            "    subagent_report_persistence: {enabled: true, priority: 10}  # Sensor: auto-save every sub-agent's final reply to a gitignored file, before the terminal size blocker below looks it up\n"
            "    subagent_report_size_blocker: {enabled: true, priority: 15}  # Block an oversized subagent final message\n"
            "\n"
            "  # PreCompact - Before conversation compaction\n"
            "  pre_compact:\n"
            "    disclosure_reset_pre_compact: {enabled: true, priority: 15}  # Reset per-agent rule-disclosure state before compaction\n"
            "    compaction_signal: {enabled: false, priority: 20}  # Drop compaction signal for PTY supervisor (opt-in)\n"
            "\n"
            "  # Status - Status line generation\n"
            "  status_line:\n"
            "    git_repo_name: {enabled: true, priority: 3}      # Git repository name\n"
            "    account_display: {enabled: true, priority: 5}    # Account information\n"
            "    host_hostname: {enabled: false, priority: 6}    # Which MACHINE this session is on (opt-in)\n"
            "    model_context: {enabled: true, priority: 10}    # Model name and context tokens\n"
            "    downgrade_indicator: {enabled: true, priority: 11}  # Warn on a silent model-family downgrade\n"
            "    context_sidecar: {enabled: false, priority: 12}  # Observe-only context sidecar for PTY supervisor (opt-in)\n"
            "    spend_meter: {enabled: true, priority: 17}      # Running subagents and unmeasured gate calls\n"
            "    session_mode_indicator: {enabled: true, priority: 18}  # This session's session modes\n"
            "    git_branch: {enabled: true, priority: 20}       # Current git branch\n"
            "    startup_cleanup: {enabled: true, priority: 28}  # Stale file cleanup indicator\n"
            "    daemon_stats: {enabled: false, priority: 30}    # Daemon health metrics (opt-in; dev diagnostics)\n"
            "\n"
            "# Daemon plugins: custom handler modules (not Claude Code plugins)\n"
            "plugins:\n"
            "  paths: []\n"
            "  plugins: []\n" + _CLAUDE_MD_BLOCK + _BRANCHES_BLOCK
        )


def generate_config(mode: Literal["minimal", "full"] = "full") -> str:
    """Generate configuration template.

    Args:
        mode: Configuration mode - "minimal" or "full" (default: "full")

    Returns:
        YAML configuration string
    """
    if mode == "minimal":
        return ConfigTemplate.generate_minimal()
    else:
        return ConfigTemplate.generate_full()
