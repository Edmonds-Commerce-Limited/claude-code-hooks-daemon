"""Handler priority constants - Single source of truth for all handler priorities.

This module defines the execution priority for all handlers.
Lower priority values execute first.

Priority Ranges (see the ``PriorityRange`` class below, the authoritative
boundaries; documented in CLAUDE/HANDLER_DEVELOPMENT.md#priority-guide):
- 0-9: Test fixtures (``Priority.TEST_HANDLER``), plus the Stop-family handlers
  that must run before a terminal Stop catch-all: ``cron_stop_enforcer``,
  ``cron_subagent_stop_enforcer``, ``teammate_reap_advisor``,
  ``subagent_report_path_verifier``, and the usage pause gates
  (``usage_pause_gate``, ``usage_pause_tool_gate``, ``usage_pause_stop_gate``)
- 10-21: Safety and critical handlers (destructive operations, auto-approval)
- 25-35: Code quality and QA enforcement
- 36-55: Workflow and process enforcement
- 56-65: Advisory and suggestions
- 100-199: Logging, metrics, and cleanup (reserved)

Usage:
    from claude_code_hooks_daemon.constants import Priority

    class MyHandler(Handler):
        def __init__(self) -> None:
            super().__init__(
                priority=Priority.DESTRUCTIVE_GIT,  # Not magic number 10!
            )
"""


class Priority:
    """Handler priority constants with semantic meaning.

    Each constant is named after a handler and defines its execution priority.
    This ensures priorities are never magic numbers and makes refactoring safe.
    """

    # Default priority for handlers that don't specify one (matches Handler.__init__ default)
    DEFAULT = 50

    # Test handlers (Priority: 5). Named for the ROLE, not for a handler: the
    # hello_world canaries it was named after are gone, but the test suite uses
    # this throughout for purpose-built handlers that must sort before every real
    # one.
    TEST_HANDLER = 5

    # Safety handlers (Priority: 10-21)
    DESTRUCTIVE_GIT = 10
    SED_BLOCKER = 10
    PIP_BREAK_SYSTEM = 10
    SUDO_PIP = 10
    HOST_COMMAND_GUARD = 10
    CURL_PIPE_SHELL = 10
    ASK_USER_QUESTION_BLOCKER = 10
    LOCK_FILE_EDIT_BLOCKER = 10
    WRITE_PROTECTED_PATHS = 18  # Safety band: a PreToolUse write blocker
    SCRATCH_KEEP_MARKER_GUARD = 18  # Plan 00627: a write blocker on one file name
    SCRATCH_CAP_GUARD = 19  # Plan 00627 Task 5.4: directory creation into scratch at the block cap
    AUTO_APPROVE_READS = 10
    VALIDATE_ESLINT_ON_WRITE = 10
    COMPACTION_SIGNAL = 20  # PreCompact: drop compaction signal for the PTY supervisor
    # Plan 00116 Phase 4: resets DisclosureTracker state (verbose-first/terse-after
    # rule disclosure) for the firing agent. Runs before COMPACTION_SIGNAL so the
    # tracker is clean before anything else on PreCompact runs.
    DISCLOSURE_RESET_PRE_COMPACT = 15

    DAEMON_LOCATION_GUARD = 11

    ABSOLUTE_PATH = 12

    ERROR_HIDING_BLOCKER = 13

    SECURITY_ANTIPATTERN = 14
    SENSITIVE_CONTENT = 14
    # Same band as the two above, and for the same reason: all three guard
    # content leaving the project rather than a workflow preference.
    ARTIFACT_PUBLISH_BLOCKER = 14
    # Read-direction sibling of SENSITIVE_CONTENT (Plan 00272): keeps secret
    # FILE contents out of context, so it belongs in the same safety band.
    SECRET_FILE_GUARD = 14
    # Plan 00278 Phase 3d: same band as SECRET_FILE_GUARD -- both close a
    # content-into-context channel by command shape / path pattern rather
    # than a workflow preference. Relative order does not change any verdict
    # since all four in this band match disjoint hazards.
    FLAGGABLE_CONTENT_CHANNEL_GUARD = 14
    QUARANTINE_ARTEFACT_READ_GUARD = 14
    # Plan 00333: same band, same premise as the four above -- content leaving
    # the project, judged by path rather than by workflow preference. It must
    # also precede every repo-relative path rule (markdown_organization is 35),
    # because for an out-of-root target those rules have nothing to say: the
    # path left the coordinate system they are defined in.
    PROJECT_CONTAINMENT = 14
    # Plan 00403 Task 4.1: the same band, and the same premise as the five
    # above -- content leaving the project, into a PUBLIC tracker where no
    # history rewrite reaches it. Beside SENSITIVE_CONTENT rather than after
    # it because the two judge disjoint things about the same command: that
    # one scans a body for known terms, this one asks whether anything
    # checked the body at all.
    ISSUE_FILING_GATE = 14
    # Plan 00423 Task 3.2: the same band, one premise removed -- this one
    # guards the session's own recovery coverage rather than its content, but
    # it shares the property that makes the band what it is: what it prevents
    # cannot be undone afterwards. A deleted session cron is not recoverable
    # from inside the session that lost it, which is precisely how issue #40's
    # incident went unnoticed until the coordinator next stalled.
    SUBAGENT_CRON_DELETE_BLOCKER = 14
    # Ledger 00474 N264: the same band and the same premise as the cron-delete
    # blocker above -- what it prevents (another branch's worktree carrying
    # edits no one there made) is found only when a landing agent commits them
    # under the wrong branch's name.
    SUBAGENT_WORKTREE_WRITE_GUARD = 14

    # Runs BEFORE SECRET_FILE_GUARD (14) on purpose: it judges the command text
    # alone, whereas the secret guard walks the search root of a recursive scan.
    # A catastrophic root (/, ~, $HOME) is therefore denied with no tree walk,
    # and with this guard's better guidance. Shares 13 with ERROR_HIDING_BLOCKER,
    # which only sees Write/Edit, so the two never match the same call.
    ROOT_RECURSION_GUARD = 13

    # Runs after the blocking safety handlers on purpose: a Read they DENY never
    # happened, so it must not be recorded as knowledge of the file.
    WRITE_CLOBBER_GUARD = 16

    # Plan 00363: safety band, beside root_recursion_guard (13) -- both deny a
    # Bash command shape that costs the session unbounded time rather than
    # breaking anything. Sits one slot later so a probe inside a catastrophic
    # recursive scan is reported as the scan first, which is the larger hazard.
    SELF_MATCHING_PROCESS_PROBE = 17

    # Plan 00416 Task 1.1: deliberately BELOW (numerically less than)
    # AUTO_CONTINUE_STOP/SUBAGENT_REPORT_SIZE_BLOCKER (15; this project
    # overrides AUTO_CONTINUE_STOP to 10). Both are terminal and match nearly
    # every ordinary stop, so a handler registered AFTER either is shadowed on
    # every stop that lacks a `STOPPING BECAUSE:` line -- the common case, not
    # the exception -- which `tests/integration/test_stop_chain_terminal_shadowing.py`
    # denies outright rather than accepting as "still reachable eventually".
    # 7, not 8: the `release_blocker` project handler already occupies 8 on
    # this event (named in that test's own docstring), and a shared priority
    # produces a logged collision plus an undefined tie order. Both new
    # handlers here are also `terminal=False` -- unlike release_blocker and
    # auto_continue_stop, whose own DENY is meant to short-circuit everything
    # after it, cron_stop_enforcer's DENY must not shadow THEM in turn; running
    # first and non-terminal lets its DENY still win the response
    # (most-restrictive-wins) while every handler behind it still runs too.
    CRON_STOP_ENFORCER = 7
    CRON_SUBAGENT_STOP_ENFORCER = 7

    # Plan 00479 Phase 4: the usage pause gates run FIRST on their events, for
    # the same reason as the cron enforcers above -- a paused session must be
    # judged before anything else gets a say. 9 on UserPromptSubmit and
    # PreToolUse (a deny there must beat every side-effecting handler, and the
    # halting deny must not be pre-empted by a terminal deny later in the
    # band), 6 on Stop (below the cron enforcers and auto_continue_stop, all of
    # which stand down while paused).
    USAGE_PAUSE_GATE = 9
    USAGE_PAUSE_TOOL_GATE = 9
    USAGE_PAUSE_STOP_GATE = 6
    # Plan 00479 Task 7.1: the spawn cutoff is the softer tier below the pause, so
    # it runs straight after the pause tool gate (9), whose halting deny comes first.
    USAGE_SPAWN_CUTOFF = 10

    # Plan 00470 Phase 7: judged before the usage pause gate (6) and the cron
    # enforcers (7); it stands down on a usage pause itself, and is
    # non-terminal so auto_continue_stop still runs behind it.
    IDLE_WORKABLE_ISSUE_STOP_GATE = 4

    # Plan 00636 Task 2.1a: ahead of the idle gate (4) and the terminal
    # auto_continue_stop (10); non-terminal, so both still run behind it.
    OWNER_WAIT_STOP_GUARD = 3

    # Plan 00501 Phase 6: an observer that must see every main-thread stop, so
    # it runs ahead of the terminal auto_continue_stop (10); non-terminal.
    GOAL_LOOP_DETECTOR = 5

    # Stop failure pair (Plan 00470 Task 3.1). The recorder is alone on
    # StopFailure, so 50 is free. The resolver is a UserPromptSubmit handler
    # and runs after usage_pause_gate (9), whose terminal deny ends the chain:
    # a held prompt continues nothing and so never reaches it.
    STOP_FAILURE_RECORDER = 50
    STOP_FAILURE_RESOLVER = 38

    # Usage-limit resume pair (Plan 00470 Task 3.2). The recorder is alone on
    # Notification, so 50 is free. The re-brief reads the stop-failure records
    # without relying on the resolver (38) having run, so its slot only has to
    # sit after usage_pause_gate (9): a held prompt continues nothing and must
    # not spend a one-shot re-brief.
    QUOTA_RESUME_RECORDER = 50
    LIMIT_REBRIEF = 39

    # Plan 00501 Task 3.1: the focus command. After usage_pause_gate (9), whose
    # terminal deny holds a paused session's prompt; never terminal itself.
    FOCUS_MODE_TRIGGER = 41

    # Plan 00619: the branch pool warning ladder, said on a prompt. Context only and
    # never terminal, so it sits after every gate that can hold the prompt.
    BRANCH_POOL_PRESSURE_PROMPT = 44

    # Plan 00419 Task 1.7: the last free slot BELOW AUTO_CONTINUE_STOP's 10 in
    # this project's config, for the same shadowing reason as the pair above.
    # 9 rather than 6: this handler never denies, so it has no claim to run
    # ahead of the two guards that do (cron_stop_enforcer at 7, the
    # release_blocker project handler at 8) -- it only has to reach the chain
    # before the terminal catch-all.
    TEAMMATE_REAP_ADVISOR = 9
    # Plan 00471 L4: a silent sensor beside the reap advisor, ahead of the
    # terminal auto_continue_stop (10), so every Stop's background_tasks lands.
    BACKGROUND_TASK_RECORDER = 9

    # Plan 00446 (ledger 00422 N15): BELOW SUBAGENT_REPORT_PATH_VERIFIER's
    # sibling SUBAGENT_REPORT_SIZE_BLOCKER (15), which is terminal and matches
    # nearly every SubagentStop — anything registered after it is shadowed on
    # the ordinary case, which `test_stop_chain_terminal_shadowing.py` denies
    # outright. 8 is free on THIS event: the `release_blocker` project handler
    # that holds 8 is registered under `project-handlers/stop/`, so it never
    # reaches a SubagentStop chain. Deliberately `terminal=False` for the same
    # reason `cron_subagent_stop_enforcer` is: running first with a DENY that
    # still wins by most-restrictive-wins, without shadowing the size blocker
    # in turn — a report can be both unwritten and oversized, and an agent
    # should be told about both in one stop rather than one per round trip.
    SUBAGENT_REPORT_PATH_VERIFIER = 8
    # Plan 00452: runs ahead of the terminal size blocker (15) so a sub-agent
    # whose report is rejected still has its cache cost counted — the figure
    # describes the agent's whole run, not the fate of its final message.
    SUBAGENT_CACHE_AGGREGATOR = 9
    # Plan 00471 L2: ahead of the terminal size blocker (15) for the reason the
    # path verifier is, and non-terminal like it, so one stop reports both.
    SUBAGENT_HANDOFF_GATE = 11
    # Plan 00558 Task 4.4: non-terminal, so it sits below the terminal size
    # blocker (15) and the handoff gate (11) and one stop reports all of them.
    BRANCH_SUBAGENT_STOP_GUARD = 12
    # Plan 00620: records a branch-reject reviewer's verdict; never blocks. 13,
    # not after the terminal size blocker (15): test_stop_chain_terminal_shadowing.py
    # forbids that. Order does not matter: a re-entry stop withdraws the verdict.
    BRANCH_REJECT_VERDICT_RECORDER = 13
    # Plan 00558 Task 4.4: Stop twin; ahead of the terminal auto_continue_stop.
    BRANCH_STOP_GUARD = 9
    # Plan 00460 Task 1.6: runs ahead of the terminal size blocker (15) so a
    # persisted report EXISTS on disk before the size blocker's glob lookup
    # (subagent_report_paths.find_persisted_report) runs — there is no
    # in-memory hand-off between the two, only this ordering plus the file
    # the persister already wrote. 10, not 8 or 9: both are taken on this
    # event (path_verifier, cache_aggregator) and this handler has no claim
    # to run ahead of either — it never denies, and its own write is
    # independent of what they find.
    SUBAGENT_REPORT_PERSISTENCE = 10

    TDD_ENFORCEMENT = 15
    DANGEROUS_PERMISSIONS = 15
    AUTO_CONTINUE_STOP = 15
    WORKTREE_FILE_COPY = 15
    PIPE_BLOCKER = 15
    # Plan 00307 Task 3.1: SubagentStop size blocker -- same safety band as
    # its Stop-event sibling AUTO_CONTINUE_STOP, the only other handler
    # currently registered on the blocking Stop-family events.
    SUBAGENT_REPORT_SIZE_BLOCKER = 15

    GIT_CONTEXT_INJECTOR = 20
    GIT_BRANCH = 20
    GIT_STASH = 20
    # Plan 00207: sits beside GIT_STASH -- both are safety-band git-workflow
    # opinions with a mode option and a MUST_..._BECAUSE escape hatch. Relative
    # order does not change any verdict since the two match disjoint command
    # sets (merge/gh-pr-merge vs stash).
    ANCESTRY_PRESERVING_MERGE = 19
    # Plan 00367 Phase 4: beside the ancestry guard, after it, so a squash
    # merge is refused for its own reason before the approval gate speaks.
    # Shares 20 with GIT_BRANCH/GIT_STASH the way those two share it: the
    # command sets are disjoint.
    MERGE_TO_MAIN_APPROVAL = 20
    # Plan 00634: after the safety guards (destructive_git 10,
    # dangerous_permissions 15) and the merge approval gate (20), so a
    # coordinator seat's act reaches it only when nothing denied it first.
    HUMAN_APPROVAL_CHECK = 21
    # Plan 00635: in the Safety band and well before long_running_command_guard
    # (40), so a host seat's test run is told its lane, not to background it.
    # Shares 21 with human_approval_check: the command sets are disjoint.
    HOST_SEAT_LANE_GUARD = 21
    # GitHub #843: EnterPlanMode only, so it shares no tool with
    # any other handler here. The PermissionRequest guard sits AFTER
    # auto_approve_reads (10), so a read that handler approves is never denied.
    SEAT_TERMINAL_WAIT_GUARD = 21
    SEAT_PERMISSION_PROMPT_GUARD = 20

    # Plan 00275: safety-band guard on git messages, beside git_message_backtick
    # (20) and the git-workflow opinions at 19-20. Matches a disjoint hazard
    # (auto-closing keyword references), so relative order changes no verdict.
    GITHUB_AUTO_CLOSE_KEYWORDS = 18

    # Plan 00219: deliberately BELOW destructive_git (10) and the other
    # full-string matchers. When a backticked span holds a dangerous command,
    # those deny first and their reason is the more useful one -- naming the
    # destructive operation rather than the quoting. This handler exists for
    # the remaining case: a BENIGN backticked span that would be silently
    # eaten by command substitution, which nothing else watches.
    GIT_MESSAGE_BACKTICK = 20

    # Lint on edit (Priority: 25 - code quality range)
    LINT_ON_EDIT = 25

    # Git hooks executable fixer (Priority: 26 - adjacent to other PostToolUse fixers)
    GIT_HOOKS_EXECUTABLE_FIXER = 26

    # Background-process tracker (Priority: 27 - PostToolUse advisory)
    BACKGROUND_PROCESS_TRACKER = 27

    # Command hints (Priority: 28 - PostToolUse advisory reminders after
    # specific commands; sits between background_process_tracker and
    # recovery_cron_advisor)
    COMMAND_HINTS = 28

    # PostToolUse advisory handlers (Priority: 29)
    RECOVERY_CRON_ADVISOR = 29

    # Goal injection (Priority: 30 - PostToolUse plan-execution-start sensor;
    # sits after recovery_cron_advisor, which watches the same PLAN.md
    # writes). Ledger 00466 RV6-M1: MUST run BEFORE markdown_table_formatter
    # (below) -- it hashes the file it reads here against a PREDICTED
    # post-image computed from the tool's own pre-write text
    # (`_snapshot_is_fresh`), never against anything a later formatter
    # rewrites the file into. A guard test
    # (test_goal_injection_precedes_markdown_table_formatter) pins this
    # ordering so a future priority shuffle cannot silently reintroduce the
    # STALE-on-every-non-canonical-write regression RV6-M1 found.
    GOAL_INJECTION = 30

    # Markdown table formatter (Priority: 31 - adjacent to goal_injection,
    # which it must run AFTER; see the ordering note on GOAL_INJECTION above)
    MARKDOWN_TABLE_FORMATTER = 31

    # Budget-exhaustion detector (Priority: 32 - PostToolUse advisory; Plan
    # 00315, sits after goal_injection in the same PostToolUse advisory band)
    BUDGET_EXHAUSTION_DETECTOR = 32

    # Agent-terminated-early failure detector (Priority: 10 - PostToolUseFailure
    # advisory; Plan 00466 N46 review 2's follow-up, the first and only handler
    # on this event today, so its own numbering starts fresh rather than
    # sharing PostToolUse's band)
    AGENT_TERMINATED_EARLY_FAILURE_DETECTOR = 10

    # Branch-reject dispatch releaser (Priority: 20 - PostToolUseFailure
    # sensor; GitHub #753): releases a review dispatch whose Agent call the
    # harness rejected, so no agent ever ran for it.
    BRANCH_REJECT_DISPATCH_RELEASER = 20

    # Model-downgrade recorder (Priority: 33 - PostToolUse sensor; Plan 00328,
    # next to goal_injection because it is the same kind of thing: a silent
    # writer of a per-session signal file the ccy supervisor consumes)
    MODEL_DOWNGRADE_RECORDER = 33
    # Plan 00472 T1: a silent sensor of the same kind beside it, joining the
    # model an Agent dispatch resolved to onto its PreToolUse tier row.
    DISPATCH_MODEL_RECORDER = 33
    # Plan 00620: another silent sensor on the same Agent result, filling a
    # branch-reject dispatch record's agent id. It never denies.
    BRANCH_REJECT_AGENT_BINDER = 33

    # Merge QA report (Priority: 34 - PostToolUse advisory; Plan 00373 Phase
    # 3, next free slot in the PostToolUse advisory band after
    # model_downgrade_recorder. Shares 34 with the PreToolUse
    # verification_result_gate the way staged_lint_gate/plan_qa_commit_gate
    # share 43-44 -- disjoint events, so the slot never collides in practice)
    MERGE_QA_REPORT = 34

    # Daemon sync after merge (Priority: 35 - PostToolUse advisory; Plan 00389,
    # the next free slot after merge_qa_report and deliberately adjacent to it:
    # both fire on the same merge/pull/rebase and share utils/merge_scope, so a
    # reader finding one should find the other. merge_qa_report reports what the
    # operation did to the PLAN/DOCS trees; this reports what it did to the
    # daemon's own config and version.
    DAEMON_SYNC_AFTER_MERGE = 35

    # Cron record keeper (Priority: 36 - PostToolUse sensor; Plan 00470 Task
    # 2.1, the next free PostToolUse slot. A silent writer of a per-project
    # state file, like model_downgrade_recorder (33), so order among the
    # PostToolUse advisories is not load-bearing.)
    CRON_RECORD_KEEPER = 36

    # Plan fact-check feed (Priority: 37 - PostToolUse sensor; Plan 00480 Task
    # 4.1, the next free slot in the PostToolUse band after CRON_RECORD_KEEPER.
    # Silent: it only feeds the debouncer, so its order against the advisories
    # is not load-bearing)
    PLAN_FACT_CHECK_FEED = 37

    # Operator signal notice (Priority: 38 - PostToolUse advisory; Plan 00508,
    # the next free slot in the PostToolUse band after PLAN_FACT_CHECK_FEED.
    # Reads a per-session file and adds context; no other PostToolUse handler
    # depends on its order.)
    OPERATOR_SIGNAL_NOTICE = 38

    # Cleanup after merge (Priority: 39 - PostToolUse actor; Plan 00558 Task
    # 3.1, the next free slot in the PostToolUse band after
    # OPERATOR_SIGNAL_NOTICE. It deletes only branches already merged, so its
    # order against the merge advisories above is not load-bearing.)
    CLEANUP_AFTER_MERGE = 39

    # Branch touch recorder (Priority: 40 - PostToolUse sensor; Plan 00558 Task
    # 4.2, the next free slot after CLEANUP_AFTER_MERGE. A silent git config
    # writer; no other PostToolUse handler depends on its order.)
    BRANCH_TOUCH_RECORDER = 40

    # Evacuation recorder (Priority: 41 - PostToolUse sensor; Plan 00558 Task 4.5,
    # the slot after BRANCH_TOUCH_RECORDER. A silent ledger writer; nothing
    # depends on its order.)
    EVACUATION_RECORDER = 41

    # Scratch inventory refresher (Priority: 42 - PostToolUse sensor; Plan 00627
    # Task 5.1. Starts a background inventory refresh; nothing depends on its order.)
    SCRATCH_INVENTORY_REFRESHER = 42
    # CI state reading (Priority: 44 - PostToolUse advisory; Plan 00636 Task 2.3.
    # Reads gh output already printed; no other PostToolUse handler reads it.)
    CI_STATE_READING = 44

    # Evacuation turn marker (Priority: 43 - UserPromptSubmit bookkeeping; Plan
    # 00558 Task 4.5. Advances the main thread's turn counter; never terminal.)
    EVACUATION_TURN_MARKER = 43

    # QA enforcement handlers (Priority: 30-35)
    QA_SUPPRESSION = 30
    PLAN_NUMBER_HELPER = 30
    DAEMON_STATS = 30
    # Plan 00466 RV3-n5: PreToolUse sensor for goal_injection's ground-truth
    # snapshot mechanism. Same band as its PostToolUse counterpart
    # (GOAL_INJECTION = 30) -- both are workflow-support infrastructure for
    # the same feature, never blocking, so their relative order among
    # other PreToolUse handlers is not load-bearing.
    PLAN_STATUS_SNAPSHOT = 30
    # Extracted from DAEMON_STATS (Plan 00167) so the upgrade prompt reaches
    # every client on-by-default, independent of the off-by-default dev health
    # line. Sits right after it so the arrow renders in the same trailing area.
    UPGRADE_NOTIFIER = 32

    # Plan 00208: comment_changelog is "the valuable half" (history-shaped
    # narrative in a comment); comment_size is the secondary, symptom-level
    # size cap. Both content-quality, both sit in the same band as
    # qa_suppression/markdown_organization.
    COMMENT_CHANGELOG = 31
    COMMENT_SIZE = 33

    # Plan 00461: beside plan_number_helper, the other guard that redirects a
    # hand-rolled plan-tree write to `mkplan.bash`. Ahead of plan_qa_edit (44),
    # whose journal advisories are moot for an entry that is denied here.
    PLAN_JOURNAL_GUARD = 31

    # Plan 00463: QA enforcement band, in the one free PreToolUse slot between
    # the two comment guards (Write/Edit only, so no shared command). It must
    # run BEFORE this project's `enforce_llm_qa` (41), whose deny of a direct
    # `run_all.sh` recommends `llm_qa.py all` -- exactly the wrong advice to a
    # sub-agent, which should hear "targeted QA; the coordinator runs the full
    # gate" and nothing else.
    SUBAGENT_FULL_QA_BLOCKER = 32

    # Plan 00268: "a verification result must be consumed" is QA enforcement,
    # so it sits in this band rather than with the safety blockers. Advisory by
    # default, and non-terminal either way, so its exact slot only decides the
    # order its context appears in.
    VERIFICATION_RESULT_GATE = 34

    MARKDOWN_ORGANIZATION = 35

    # Plan 00326: sits immediately after markdown_organization, which decides
    # whether the file may exist at that path at all. Location first, then
    # content — a wrong-location message is more useful than a provenance one
    # for a file that should not be there in the first place.
    REMOTE_DOCS_PROVENANCE = 36
    # Plan 00326 Task 5.1: routes a WebFetch to the vendored copy. Sits just
    # after the provenance gate; both are remote-docs concerns and neither
    # can fire on the same call as the other.
    REMOTE_DOCS_ROUTING = 37
    # Plan 00326: the staged backstop. Sits with the other commit gates
    # rather than with the write-time handlers, since it judges an index.
    REMOTE_DOCS_COMMIT_GATE = 38

    # Plan 00270: the opt-in safe-prelude forcer opens the 36-55 workflow
    # band, right after its sibling verification_result_gate (34) so the
    # sibling speaks first — a specific verifier→mutator finding appears
    # before the generic prelude advisory.
    BASH_SAFE_MODE = 36

    # Plan 00298: must run early in the workflow band -- it BLOCKS a
    # delivered failsafe-cron tick before the model ever sees it, so it needs
    # to decide ahead of the advisory handlers (idle_housekeeping_advisory,
    # standing_authorisations) that also key off the same canonical prompt.
    # A non-terminal DENY survives later handlers regardless of ordering
    # (core/router.py), so this priority is about clarity, not correctness.
    FAILSAFE_CRON_BLOCKAGE_SUPPRESSOR = 37

    # LSP enforcement (Priority: 38)
    LSP_ENFORCEMENT = 38

    # Plan 00401 Task 4.1: gates a READ on whether the data being read is
    # trustworthy, so it decides before the workflow handlers at 40 that judge
    # how the work is being done. It stays well after SECRET_FILE_GUARD (14):
    # a path that must never be read at all outranks one that is merely stale.
    REFERENCE_REPO_FRESHNESS = 39

    # Workflow handlers (Priority: 35-55)
    GH_ISSUE_COMMENTS = 40
    GH_PR_COMMENTS = 40
    PLAN_TIME_ESTIMATES = 40
    GLOBAL_NPM_ADVISOR = 40

    # Plan 00558 Task 4.2: the branch cap judges only branch-creating commands
    # and isolated Agent dispatches, after the safety handlers. Not 41: this
    # project's enforce-llm-qa handler holds that slot.
    BRANCH_CREATION_GUARD = 40

    # Plan 00619: the branch pool warning ladder, said on every tool call. Context
    # only and never terminal; it sits early because a terminal DENY ends the
    # chain, so a later slot would lose the warning on every denied call (an
    # ALLOW never ends the chain).
    BRANCH_POOL_PRESSURE_ADVISOR = 20

    # Plan 00665: a commit on a detached HEAD is refused (a terminal deny). A
    # safety-band git-workflow guard, so it shares 20 with GIT_BRANCH/GIT_STASH and
    # runs after destructive_git (10): a destructive command is refused for its own,
    # more specific reason first.
    DETACHED_HEAD_COMMIT_GUARD = 20

    # Plan 00602: judges a foreground Bash call's length by shape. Same band
    # as the other Bash workflow guards; it shares no shapes with them.
    LONG_RUNNING_COMMAND_GUARD = 40

    # Plan 00490: judges issue-tied work only, after the cheap safety handlers
    # have had their say. A workflow guard, so it sits in the workflow band.
    GITHUB_ISSUE_ASSIGNMENT_GUARD = 53

    # Plan 00466 N211: the one staged-tree gate that denies by default, so it
    # speaks before the warn-first staged_lint_gate at 43 on the same commit.
    # Not 41: this project's own enforce-llm-qa handler holds that slot. The
    # two advisors at 42 fire on disjoint tool shapes, so sharing is safe.
    CONFLICT_MARKER_COMMIT_GATE = 42

    # Plan 00268 Task 3.2: sits between the workflow-40s entries and the plan
    # QA pair at 44 -- a sibling gate on the same `git commit` trigger, not an
    # extension of either.
    STAGED_LINT_GATE = 43
    # Plan 00468 G16: an advisory on writes into an installed Claude Code
    # plugin's files. It only adds context, so it sits in the workflow band
    # after the gates at 40 that can decide something.
    INSTALLED_PLUGIN_EDIT_ADVISOR = 42
    # Plan 00367: shares 43 with staged_lint_gate the way the docs QA pair
    # shares 47 -- disjoint tool shapes (PLAN.md Write/Edit vs git-commit
    # Bash), so the slot never collides in practice. Sits BEFORE the plan QA
    # lint at 44: a flip a human has not approved is denied before it is
    # linted, so the deny names the gate and not a status-coherence finding.
    PLAN_CLOSE_APPROVAL = 43

    PLAN_QA_EDIT = 44
    PLAN_QA_COMMIT_GATE = 44
    PLAN_WORKFLOW = 45
    AGENT_ISOLATION_ADVISOR = 46
    # Plan 00627 Task 4.5: workflow band; advises (or, configured, blocks) a write.
    SCRATCH_UNOWNED_ENTRY = 46
    # Plan 00518: a silent sensor that never decides; its slot only orders it
    # among the workflow handlers that see the same dispatch.
    AGENT_DISPATCH_RECORDER = 46
    # Plan 00471 L2: a cost control, not a safety guard, so it sits in the
    # workflow band; a safety deny earlier in the chain owns the response.
    SUBAGENT_CONTEXT_BUDGET = 39
    # Plan 00471 L3: same band and slot logic; it only ever sees SendMessage.
    RESUME_GUARD = 39
    # Plan 00471 L4/L5: advisory only, so it sits in the advisory band.
    SPAWN_RATE_ADVISOR = 60
    # Plan 00471 L9: advisory only, beside the spawn advisory on the same tool.
    REVIEW_ROUND_ADVISOR = 60
    # Plan 00472 T3: advisory only, beside the other spend advisories on Agent.
    SUBAGENT_TIER_ADVISOR = 60
    # Plan 00472 Workflow: advisory only; the only handler on the Workflow tool.
    WORKFLOW_FANOUT_ADVISOR = 60
    # Plan 00284: sibling gate at the same edit-time layer as plan_qa_edit,
    # deliberately a different check id/domain so priority collision with 44
    # is avoided while staying in the same workflow band.
    DOCS_QA_EDIT = 47
    # Same slot as DOCS_QA_EDIT, mirroring plan_qa_edit/plan_qa_commit_gate
    # sharing priority 44 -- both trigger on disjoint tool shapes (Write/Edit
    # vs git-commit Bash), so a shared priority never collides in practice.
    DOCS_QA_COMMIT_GATE = 47

    # Plan 00307 Task 2.1: workflow-band advisory/strict gate on Agent/Task
    # dispatch prompts -- sits after the docs_qa pair (47) and before
    # npm_command (50), a sibling gate on a disjoint tool shape (Task).
    DISPATCH_DECLARATION = 48

    # Plan 00620: its ALLOW records the nonce's dispatch, and an allow never ends
    # the chain, so a later deny would burn the nonce. It runs after every handler
    # that can deny an Agent call (39, 40, 48); only advisories (60) follow it.
    BRANCH_REJECT_DISPATCH_GATE = 59

    # Plan 00412 class 2a: the guard-config half of the commit gate. Shares the
    # band with the other staged-tree gates and sits last among them -- it only
    # ever adds context, so a gate that can DENY should have had its say first.
    GUARD_CONFIG_COMMIT_GATE = 49

    NPM_COMMAND = 50
    VALIDATE_INSTRUCTION_CONTENT = 50

    # Plan 00116 Phase 4: resets DisclosureTracker state for the firing agent on
    # every SessionStart (Decision E). Runs ahead of the SessionStart advisory
    # ladder below -- it is state hygiene, not an advisory.
    DISCLOSURE_RESET_SESSION_START = 15

    WEB_SEARCH_YEAR = 55
    # Ahead of the whole SessionStart advisory ladder (Plan 00412 class 2): a
    # report that the guards themselves were weakened is the one every other
    # advisory's value depends on, so it is read first and cannot be buried.
    GUARD_CONFIG_DRIFT = 49
    # Plan 00470 Task 3.3: the work queue is the first thing a resumed or compacted
    # session needs (it names the agents to re-brief), so it speaks ahead of the
    # guard-drift report, which only fires on a new session in practice.
    WORK_QUEUE_REBRIEF = 48
    # Plan 00636 Task 2.5: shares the slot above. Both re-brief a coordinator
    # on a new, resumed or compacted session; this one names where peers'
    # state comes from. Cheap, and silent off a coordinator seat.
    COORDINATOR_BOARD = 48
    # Plan 00636 Task 2.6: same slot and reason; this one carries the conduct
    # note and, on resume or compact, what to re-read before acting.
    COORDINATOR_CONDUCT = 48
    # Plan 00498: the first SessionStart advisory. Every cron, goal and recovery
    # advisory below is silent where autonomy is off, so this one line is what
    # tells the session the quiet is deliberate; it must not be read last.
    AUTONOMY_NOTICE = 47
    PROJECT_HANDLER_LOAD_CHECKER = 50
    HOOK_REGISTRATION_CHECKER = 51
    # Plan 00468 G1: same slot as hook_registration_checker. That one reports
    # hooks registered outside the daemon in settings; this one reports hooks a
    # plugin brings. Both are hooks the daemon never sees.
    PLUGIN_HOOKS_ADVISOR = 51
    OPTIMAL_CONFIG_CHECKER = 52
    GIT_FILEMODE_CHECKER = 53
    # Same slot as git_filemode_checker: both report a git setting that defeats a hook.
    PRE_PUSH_HOOK_GAP_CHECKER = 53
    GITIGNORE_SAFETY_CHECKER = 54
    SUGGEST_STATUSLINE = 55
    VERSION_CHECK = 55
    GIT_UPSTREAM_CHECKER = 56
    # Same slot as git_upstream_checker: both read the repository's branches.
    BRANCH_SWEEP = 56
    # Plan 00627 DESIGN.md section 10: printed directly after the branch sweep.
    SCRATCH_SWEEP = 56
    PLAN_QA_SWEEP = 57
    CCY_SUPERVISOR_INTEGRITY = 58
    PLAN_WORKFLOW_ASSET_CHECKER = 59
    # Same band as its sibling above: that one reports an artefact that is
    # ABSENT, this one an artefact that is PRESENT but no longer matches its
    # template. A reader meeting both at once is meeting one story.
    DEPLOYED_ARTEFACT_DRIFT = 59
    CONTRACT_STALENESS = 60
    SKILL_OPPORTUNITY_DETECTOR = 61
    SECRET_FILE_HYGIENE_CHECKER = 62
    MODEL_FALLBACK_DETECTOR = 63
    # Plan 00284: whole-corpus docs drift report, same slot pattern as
    # PLAN_QA_SWEEP -- next free SessionStart priority after the existing
    # sequential allocation above.
    DOCS_QA_SWEEP = 64
    TOOL_DISABLE_ADVISOR = 65
    # Plan 00296 Task 3.4: monorepo detector advisory -- next free SessionStart
    # priority after tool_disable_advisor (65), so ADVISORY_MAX widens by one.
    MONOREPO_DETECTOR = 66
    # Plan 00308: post-upgrade config-optimisation reminder -- next free
    # SessionStart priority after monorepo_detector (66), so ADVISORY_MAX
    # widens by one again.
    CONFIG_OPTIMISATION_REMINDER = 67
    # Plan 00326 Task 4.3: vendored remote-docs staleness report -- next free
    # SessionStart priority after config_optimisation_reminder (67), so
    # ADVISORY_MAX widens by one again.
    REMOTE_DOCS_STALENESS = 68
    # Plan 00368 Task 2.2: LSP noise checker -- next free SessionStart
    # priority after remote_docs_staleness (68), so ADVISORY_MAX widens by
    # one again.
    LSP_NOISE_CHECKER = 69
    # Plan 00384 Task 1.3: persistent-cron assertion -- next free SessionStart
    # priority after lsp_noise_checker (69), so ADVISORY_MAX widens by one
    # again. Deliberately last: re-establishing crons is session housekeeping,
    # and it must not push a finding about the code ahead of it off the top.
    PERSISTENT_CRON_ASSERTOR = 70
    # Plan 00394: same slot as its sibling above -- both re-establish a cron
    # at session start, and at most one of them speaks about the failsafe.
    FAILSAFE_CRON_SESSION_ADVISOR = 70
    # Plan 00401 Task 3.1: reference-repo freshness sweep -- next free
    # SessionStart priority after persistent_cron_assertor (70), so
    # ADVISORY_MAX widens by one again. Last deliberately: this is the only
    # SessionStart handler that fetches over the network for SEVERAL
    # repositories, so running it after the cheap advisories means a slow or
    # offline remote delays nothing else.
    REFERENCE_REPO_SWEEP = 71
    # Plan 00412 Task 2.5: the routine dead-man's switch -- next free
    # SessionStart priority after reference_repo_sweep (71). Placed BEFORE
    # session_actions_directive rather than after it, which is why that one
    # moves up a number: see its note below for why last is load-bearing
    # there and merely conventional here.
    ROUTINE_QA_SWEEP = 72
    # Plan 00517 Task 4.2: unproven-venv report. Shares the slot above: both are
    # cheap and silent when clean, and the band is full up to
    # session_actions_directive, which must stay last.
    UNPROVEN_VENV_ADVISOR = 72
    # Plan 00474 N523: enabled relay with an unusable binary. Shares slot 72 for
    # the same reason: cheap, silent when clean, and the band is full.
    RELAY_BINARY_CHECKER = 72
    # Plan 00621 Task 2.2: suggest the workflow linter. Shares slot 72 for the
    # same reason: cheap, silent when not applicable, and the band is full.
    WORKFLOW_LINTER_ADVISOR = 72
    # Issue #629: forge settings that undo merge-commit landings. Slot 72 for the
    # same reason: cached, silent when clean, and the band is full.
    FORGE_SETTINGS_ADVISOR = 72
    # Plan 00416 Task 2.3: the supervisor directive sensor -- so ADVISORY_MAX
    # widens by one again. Last is REQUIRED here, not merely tidy: it counts
    # what is still ACTION_REQUIRED after every other handler has run, and
    # hook_registration_checker SELF-HEALS in its handle(). Counting first
    # would nudge the agent about a problem the session had already fixed.
    # Anything added to this band goes BEFORE it, never after.
    SESSION_ACTIONS_DIRECTIVE = 73

    # Advisory handlers (Priority: 55-65)
    CRITICAL_THINKING_ADVISORY = 55
    IDLE_HOUSEKEEPING_ADVISORY = 56
    # Deliberately high among the UserPromptSubmit advisories (Plan 00223):
    # the injected context block sits AFTER the user's prompt, so a higher
    # number is the recency position within it.
    STANDING_AUTHORISATIONS = 57
    # Plan 00636 Task 2.2: just before the standing authorisations, so the
    # owner's recorded directives sit next to them at the recency end of the
    # injected block; silent unless a coordinator seat has a register.
    OWNER_DIRECTIVES_REGISTER = 54
    # Plan 00395, placed after standing_authorisations even though Plan 00223
    # chose that recency slot deliberately. Safe because this handler is
    # SILENT whenever the versions match, so on almost every turn it adds
    # nothing to the block and 00223's position is preserved in practice. On
    # the rare turn it speaks, a stale-daemon notice is what is worth reading
    # closest to the prompt.
    DAEMON_UPGRADE_DETECTOR = 58
    NITPICK_DISMISSIVE = 10
    NITPICK_HEDGING = 20
    # Plan 00475 Task 4.2: an advisory on a Bash `git merge`, in the advisory
    # band after the other PreToolUse advisories at 57-58. Not 56: this
    # repository's `orchestrator-simulate` project handler holds that slot
    # (tests/integration/test_project_handler_priority_collisions.py).
    MERGE_QA_ADVISOR = 59
    DAEMON_DOCS_GUARD = 57
    FLAGGABLE_WORK_ADVISOR = 58
    BRITISH_ENGLISH = 60

    # Status line handlers (varied priorities)
    MULTITHREAD_INDICATOR = 2  # "🧵 Y/X" — first segment; this thread's rank among live threads
    GIT_REPO_NAME = 3
    ENVIRONMENT_INDICATOR = 4  # After repo name, before account display
    ACCOUNT_DISPLAY = 5
    # Plan 00411: in the environment cluster after the environment indicator,
    # which says WHAT kind of environment this is — this says WHICH machine it
    # is on (opt-in).
    HOST_HOSTNAME = 6
    MODEL_CONTEXT = 10
    # Plan 00278: sits immediately after model_context so the downgrade marker
    # renders right next to the model name it qualifies.
    DOWNGRADE_INDICATOR = 11
    CONTEXT_SIDECAR = 12  # Observe-only context sidecar for the PTY supervisor (opt-in)
    SUPERVISOR_INDICATOR = 13  # ccy PTY supervisor armed/dryrun/inactive shield (opt-in)
    CURRENT_TIME = 14
    # Plan 00452: the cache figure qualifies the context figure (how much of
    # this prefix is being re-read cheaply), so it renders in the same cluster
    # rather than out by the working directory.
    PROMPT_CACHE_INDICATOR = 15
    # Plan 00479: subscription usage sits with the other account-level segments,
    # straight after the cache figure, ahead of the working directory.
    USAGE_INDICATOR = 16
    # Plan 00471 L7: subagent spend reads next to the usage it drives.
    SPEND_METER = 17
    # Plan 00501 Task 4.1: the session's modes read beside the usage and agent
    # spend that they gate.
    SESSION_MODE_INDICATOR = 18
    WORKING_DIRECTORY = 25
    STARTUP_CLEANUP = 28  # Between working_directory (25) and daemon_stats (30)


# Priority range constants (for validation and documentation)
class PriorityRange:
    """Priority range definitions for different handler categories."""

    TEST_MIN = 0
    TEST_MAX = 9

    SAFETY_MIN = 10
    # Plan 00634: 21 so human_approval_check runs after the merge gate (20)
    # and still sits in the Safety band; a tie at 20 would sort it first.
    SAFETY_MAX = 21

    QUALITY_MIN = 25
    QUALITY_MAX = 35

    WORKFLOW_MIN = 36
    WORKFLOW_MAX = 55

    ADVISORY_MIN = 56
    # Widened from 60 for skill_opportunity_detector (Plan 00274): 56-60 was
    # fully occupied by the SessionStart advisory ladder ending at
    # contract_staleness (60). Widened again to 66 for monorepo_detector
    # (Plan 00296 Task 3.4), and to 67 for config_optimisation_reminder
    # (Plan 00308), 68 for remote_docs_staleness (Plan 00326) and 69 for
    # lsp_noise_checker (Plan 00368), 71 for reference_repo_sweep (Plan 00401),
    # 72 for routine_qa_sweep (Plan 00412) and 73 for session_actions_directive
    # (Plan 00416). Documented in root CLAUDE.md's Priority Ranges.
    ADVISORY_MAX = 73

    LOGGING_MIN = 100
    LOGGING_MAX = 199
