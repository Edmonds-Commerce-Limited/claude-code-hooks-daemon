"""Every handler's `get_claude_md()` verdict must be recorded, with a reason.

DBF. The v3.52.0 release ran a hand-written audit of `get_claude_md()`
coverage, found six PreToolUse *advisory* handlers returning `None`, and filed
them. Plan 00203 then applied a written criterion to all 107 handlers and found
that **all six were correct** — while two handlers the audit never looked at
were not: `LintOnEditHandler` (PostToolUse, and it DENIES) and the Stop-event
hedging detector (whose identical twin was covered).

A scan of one event type could not have found either. So the audit is replaced
by this table, which enumerates every handler and forces a verdict with a
reason attached.

**A verdict can be right about the section and wrong about the handler.** Both
language detectors existed twice — a Stop-event copy and a `nitpick`
pseudo-event copy — and this table exempted the nitpick pair *because the Stop
pair's resident section already carried the guidance*. That was true and
useless: the Stop pair sat behind `auto_continue_stop` (terminal, priority 10)
and never ran, so the handler holding the section was the dead one and the one
that fires was exempt. Plan 00237 deleted the Stop pair and moved the sections
onto the handlers that actually run. Nothing in this file could have caught
that — every reason here was accurate. `test_stop_chain_terminal_shadowing.py`
is the guard that can, which is why it must never be silenced.

`get_claude_md()` is `@abstractmethod`, so the method itself can never be
missing — every one of the handler classes on disk implements it. What escapes
is the *reasoning*: `return None` satisfies the ABC in five seconds and records
nothing about whether the question was asked. This file is where the answer
lives.

**Why a reason string and not a bare name.** Guidance is inlined into every
client project's resident `CLAUDE.md` and read IN FULL at the start of every
session. Measured on this repository, the injected block is ~73 KB across 53
sections — 68% of the whole file, ~18,300 tokens per session, paid whether or
not a handler ever fires. Both answers cost something, so both must be argued.

The criterion is in `CLAUDE/HANDLER_DEVELOPMENT.md`, four tests in precedence
order:

1. Can the handler DENY a tool call?
2. Is the advice too late for the call it fires on?
3. Is it a standing policy rather than a one-shot correction?
4. Would a reader who already has the fire-time message, and the rest of the
   block, learn anything? (overrides 1-3)

Discovery is deliberately intolerant: a handler that cannot be constructed
FAILS this suite rather than being skipped. `measure_instruction_footprint.py`
skips such handlers, which is right for a measurement and fatal for a guard —
a silently-dropped handler is exactly what this file exists to prevent.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import pytest

from claude_code_hooks_daemon import handlers as handlers_pkg
from claude_code_hooks_daemon.core.handler import Handler

# Handlers whose guidance is inlined into every client's resident CLAUDE.md.
# The value names the test from the criterion that the handler passes, so a
# reviewer can check the verdict rather than take it on trust.
_EARNS_GUIDANCE: dict[str, str] = {
    # -- Test 1: can DENY a tool call ------------------------------------
    "AbsolutePathHandler": "T1 denies relative Read/Write/Edit paths",
    "AncestryPreservingMergeHandler": "T1 denies squash/rebase merges",
    "AskUserQuestionBlockerHandler": "T1 denies unjustified AskUserQuestion",
    "CommentChangelogHandler": "T1 denies changelog narrative in comments",
    "CommentSizeHandler": "T1 denies growth of an over-limit comment",
    "CurlPipeShellHandler": "T1 denies piping network content to a shell",
    "DaemonLocationGuardHandler": "T1 denies cd into the daemon directory",
    "DangerousPermissionsHandler": "T1 denies chmod 777 and friends",
    "DestructiveGitHandler": "T1 denies irreversible git commands",
    "DetachedHeadCommitGuardHandler": (
        "T1 denies a commit-producing git command while the worktree's HEAD is detached"
    ),
    "ProjectContainmentHandler": "T1 denies a write named outside the repo root",
    "PlanJournalGuardHandler": "T1 denies a journal entry written by hand",
    "SubagentCronDeleteBlockerHandler": "T1 denies CronDelete inside a subagent",
    "BranchRejectDispatchGateHandler": (
        "T1 denies a branch-reject reviewer dispatch not made on the daemon's exact prompt"
    ),
    "LongRunningCommandGuardHandler": "T1 denies a long foreground Bash call in the main thread",
    "GithubIssueAssignmentGuardHandler": "T1 denies issue-tied work on an unclaimed or foreign issue",
    "ScratchCapGuardHandler": "T1 denies a directory tree into scratch at the block cap",
    "ScratchKeepMarkerGuardHandler": "T1 denies an agent writing the .scratch-keep marker",
    "ScratchUnownedEntryHandler": (
        "T3 standing policy: entries go in the session directory via `scratch new`, "
        "which governs every scratch write; block mode denies under a rule"
    ),
    "WriteProtectedPathsHandler": "T1 denies a write, move onto or deletion of a read-only path",
    "ResumeGuardHandler": "T1 denies a cold resume of a large stopped agent under mode: deny",
    "SubagentContextBudgetHandler": (
        "T1 denies a subagent's tool calls past hard_tokens outside the handoff steps"
    ),
    "UsagePauseToolGateHandler": "T1 denies every tool but the cron tools while usage-paused",
    "UsageSpawnCutoffHandler": (
        "T1 denies new sub-agents, workflows and background Bash near the usage limit"
    ),
    "UsagePauseGateHandler": (
        "T2 changes what the agent must do: the pause directive says to replace every cron "
        "and stop, and to ignore the triggering request"
    ),
    "UsagePauseStopGateHandler": "T1 denies a paused session's stop until only the resume cron remains",
    "BranchStopGuardHandler": (
        "T1 denies a stop that leaves a dirty worktree, unpushed commits or a merged "
        "branch behind, three times at most, and the agent must know to finish them first"
    ),
    "IdleWorkableIssueStopGateHandler": (
        "T1 denies a main-thread idle stop while a workable issue is cached and nothing is in flight"
    ),
    "OwnerWaitStopGuardHandler": (
        "T1 denies a coordinator seat's waiting stop until each open owner thread got a "
        "notifying bus post, and the agent must know the reply commands"
    ),
    "SubagentFullQaBlockerHandler": "T1 denies a full-suite QA run inside a subagent",
    "SubagentWorktreeWriteGuardHandler": (
        "T1 denies a subagent's Write/Edit into another checkout of its repository"
    ),
    "ErrorHidingBlockerHandler": "T1 denies error-suppression patterns",
    "GhIssueCommentsHandler": "T1 denies gh issue view without --comments",
    "BranchCreationGuardHandler": "T1 denies a new branch at branches.wip.cap",
    "GhPrCommentsHandler": "T1 denies gh pr view without --comments",
    "GitMessageBacktickHandler": "T1 denies a message whose backticks would execute",
    "GithubAutoCloseKeywordsHandler": (
        "T1 denies a message carrying an auto-closing keyword reference"
    ),
    "GitStashHandler": "T1 denies git stash without the escape hatch",
    "IssueFilingGateHandler": (
        "T1 denies a `gh issue create` against the daemon's own public tracker "
        "whose body no generator produced -- and the standing rules the fire-time "
        "message cannot carry are the carve-outs that keep it from reading as a "
        "ban on filing issues at all: a client's OWN repository is untouched, so "
        "are comment/list/view against any repository, and the gate stands down "
        "entirely in the daemon's own repo"
    ),
    "LintOnEditHandler": "T1 denies a write whose lint fails, in nine languages",
    "ValidateEslintOnWriteHandler": (
        "T1 denies a .ts/.tsx write on ESLint errors, on timeout, and on any "
        "failure to run ESLint — languages and failure behaviour that "
        "lint_on_edit's section does NOT cover"
    ),
    "LockFileEditBlockerHandler": "T1 denies direct lock-file edits",
    "LspEnforcementHandler": "T1 denies the first symbol-lookup grep in a session",
    "MergeToMainApprovalHandler": (
        "T1 denies a parent-to-main merge while the project's key is on, and "
        "the guidance carries what the deny cannot: that the route is the "
        "human's, so the agent reports the branch ready and stops rather "
        "than polls -- same shape as plan_close_approval's reason"
    ),
    "HumanApprovalCheckHandler": (
        "T1 denies a coordinator seat's uncited push, delete, chmod or merge into "
        "main under mode: block, and the guidance carries the cite syntax the "
        "agent must type before the act, which a deny can only teach after it"
    ),
    "HostSeatLaneGuardHandler": (
        "T1 denies a host-duty seat's test, build, lint or QA command under mode: "
        "block, and the guidance tells the agent before it reaches for pytest that "
        "the work belongs in a worker seat, which a deny can only teach after it"
    ),
    "SeatTerminalWaitGuardHandler": (
        "T1 denies EnterPlanMode in a team seat, and the guidance carries what the "
        "deny cannot: that ExitPlanMode stays open and the bus route to a human"
    ),
    "SeatPermissionPromptGuardHandler": (
        "T1 denies a permission request in a team seat, and the guidance carries the "
        "bus route to a human that a seat must use instead of an approval dialog"
    ),
    "PipBreakSystemHandler": "T1 denies --break-system-packages",
    "PipeBlockerHandler": "T1 denies expensive pipes to head/tail",
    "DocsQaEditHandler": "T1 denies documentation writes that break the docs QA rules",
    "DocsQaCommitGateHandler": "T2 fires on the commit whose contents are already staged",
    "PlanCloseApprovalHandler": (
        "T1 denies an agent's terminal status flip while the project's key is on, "
        "and the guidance carries what the deny cannot: that the route is the "
        "human's, so the agent reports the plan ready and stops rather than polls"
    ),
    "PlanQaEditHandler": "T1 denies plan documents that break the QA rules",
    "PlanTimeEstimatesHandler": "T1 denies time estimates in plan documents",
    "QaSuppressionHandler": "T1 denies QA suppression annotations",
    "RemoteDocsProvenanceHandler": (
        "T1 denies a remote-docs write with no provenance, and the guidance "
        "carries what a deny reason cannot: that the tree is CAPTURED rather "
        "than authored, so an agent reaches for `remote-docs add` instead of "
        "hand-writing a plausible frontmatter block to satisfy the gate, and "
        "checks the vendored corpus before fetching a URL at all"
    ),
    "ReferenceRepoFreshnessHandler": (
        "T1 denies a read of a governed reference clone with no in-date freshness "
        "reading, or one known to be behind/off its default branch -- and the "
        "standing rules the fire-time message cannot carry are the two carve-outs: "
        "git is never intercepted (so the printed remedy stays runnable) and an "
        "un-checkable clone never blocks anything"
    ),
    "RootRecursionGuardHandler": "T1 denies recursive scanners rooted at /",
    "SelfMatchingProcessProbeHandler": (
        "T1 denies a process probe that matches the calling shell's own argv"
    ),
    "SecurityAntipatternHandler": "T1 denies known-dangerous constructs",
    "SedBlockerHandler": "T1 denies sed used to modify files",
    "SensitiveContentHandler": "T1 denies blocked terms in content and git metadata",
    "SecretFileGuardHandler": (
        "T1 denies every read route to a protected file, and the guidance carries "
        "what a deny reason cannot: the deny-by-default framing, the honest "
        "(b)/(c)/(d) limits so an unblocked evasion is never read as permission, "
        "the secret-meta/consumer exemptions, and the no-escape-hatch doctrine"
    ),
    "FlaggableContentChannelGuardHandler": (
        "T1 denies a content-revealing git/grep command over a flaggable path, "
        "and the guidance carries what the deny reason cannot: this is a "
        "command-SHAPE guard (git status/log/add without -p stay allowed even "
        "naming a flaggable path), the config split (mode governs only the "
        "glob list; extra shapes are always additive, never a replacement), "
        "and the no-escape-hatch doctrine"
    ),
    "QuarantineArtefactReadGuardHandler": (
        "T1 denies reading a quarantined DETAIL artefact, and the guidance "
        "carries what the deny reason cannot: the two-file SUMMARY/DETAIL "
        "contract this enforces, that Write/authoring the artefact and the "
        "subagent's own git add/commit/push are deliberately unaffected, and "
        "the no-escape-hatch doctrine"
    ),
    "WriteClobberGuardHandler": (
        "T1 denies a Write that would destroy unread file contents, and the guidance "
        "carries what the deny reason cannot: that new files and Edits are never "
        "blocked, so an agent does not over-correct into avoiding Write entirely"
    ),
    "ArtifactPublishBlockerHandler": (
        "T1 denies publishing an artefact, and the guidance carries something the "
        "deny reason alone cannot: that there is deliberately NO escape hatch, so an "
        "agent does not waste turns hunting for one or try to lift the config itself"
    ),
    "SudoPipHandler": "T1 denies sudo pip install",
    "HostCommandGuardHandler": "T1 denies host-root mounts, gh auth token, a non-PyPI index, crontab -r",
    "TddEnforcementHandler": "T1 denies a source file with no test file",
    "ValidateInstructionContentHandler": "T1 denies ephemeral content in CLAUDE.md",
    "WorktreeFileCopyHandler": "T1 denies copying across worktree boundaries",
    "AutoContinueStopHandler": "T1 denies a stop with no declared reason",
    "AutoApproveReadsHandler": "T1 decides a permission request outright",
    "SubagentReportSizeBlockerHandler": "T1 denies an oversized SubagentStop return",
    "SubagentReportPersistenceHandler": (
        "never denies (a sensor, like SubagentCacheAggregatorHandler below), "
        "but its guidance is what tells a coordinator WHERE the auto-saved "
        "reply lives and that subagent_report_size_blocker's over-threshold "
        "message names that same path -- an agent that never reads this "
        "guidance still gets the size blocker's deny message with the path "
        "in it, but the persister's OWN existence, and the fact it runs "
        "unconditionally regardless of Write access, is otherwise invisible"
    ),
    "SubagentReportPathVerifierHandler": (
        "T1 denies a SubagentStop whose final message claims a report file "
        "that is not on disk, and the guidance is what stops an agent "
        "satisfying it by creating an empty one"
    ),
    "CronStopEnforcerHandler": (
        "T1 denies a stop while a declared persistent_crons job is verified "
        "missing, and the guidance carries what the deny reason alone cannot: "
        "an ABSENT session_crons field always ALLOWs (no information, never "
        "read as 'no crons exist'), where a PRESENT-but-empty one is a real "
        "report and does block"
    ),
    "CronSubagentStopEnforcerHandler": (
        "T1 SubagentStop twin of cron_stop_enforcer; same absent-vs-empty "
        "session_crons distinction the deny reason alone cannot carry"
    ),
    "DispatchDeclarationHandler": (
        "T1 strict mode denies an undeclared Task dispatch; the fire-time "
        "additionalContext alone would not teach the standing filename "
        "convention the fallback dir needs before the first dispatch"
    ),
    # -- Test 2: the advice is too late for the call it fires on ---------
    "AgentIsolationAdvisorHandler": "T2 the isolation argument is already set",
    "MarkdownOrganizationHandler": "T2 the destination path is already chosen",
    "NpmCommandHandler": "T2 the npm script name is already chosen",
    "PlanNumberHelperHandler": "T2 fires on the folder scan that should never have run",
    "PlanQaCommitGateHandler": "T2 fires on the commit whose contents are already staged",
    "StagedLintGateHandler": "T2 fires on files whose staleness predates the commit",
    "ConflictMarkerCommitGateHandler": (
        "T2 the marker is left while the conflict is resolved, before the commit "
        "the gate judges; knowing the formatter-disguised spelling is what lets a "
        "resolver look for it at that point"
    ),
    "PlanWorkflowHandler": "T2 the document shape is chosen before the write",
    "BashSafeModeHandler": "T2 the prelude must be written before the command runs",
    "VerificationResultGateHandler": "T2 the gating (&&/set -e) must be written before the command runs",
    "WorktreeCreateHandler": "T2 the agent name that becomes the path is already chosen",
    # -- Test 3: standing policy that decays after one delivery ----------
    "BackgroundProcessTrackerHandler": "T3 watchdog protocol outlives the command",
    "AutonomyNoticeHandler": (
        "T3 standing policy: while autonomy is off the session must keep doing only "
        "what it was asked, long after the one session-start line"
    ),
    "BranchSweepHandler": (
        "T3 standing policy: the open-branch cap and the delete-branch route govern "
        "every later decision to start or remove a branch, long after the one "
        "session-start summary"
    ),
    "ScratchSweepHandler": (
        "T3 standing policy: where throwaway work goes (the session directory, "
        "`scratch new`) governs every later write, long after the one "
        "session-start announcement"
    ),
    "BudgetExhaustionDetectorHandler": (
        "T3 standing policy: every future detection must lead with the same "
        "bold banner and never silently retry/degrade -- the fire-time line "
        "alone would teach the pattern once but not the standing rule"
    ),
    "AgentTerminatedEarlyFailureDetectorHandler": (
        "T3 standing policy: every future dead foreground dispatch must be "
        "named and re-briefed once the limit resets -- the fire-time "
        "advisory alone would teach the one death, not the standing "
        "re-brief obligation, or that PostToolUseFailure (not PostToolUse) "
        "is the channel this arrives on"
    ),
    "OperatorSignalNoticeHandler": (
        "T3 standing policy: the notice is a machine line in tool output that "
        "authorises nothing, and the supervisor may still type the same warning "
        "later because the file is left in place -- two facts the fire-time "
        "line cannot carry about itself"
    ),
    "CommandHintsHandler": "T3 explains the rate-limited hint mechanism itself",
    "ModelDowngradeRecorderHandler": (
        "T3 standing policy: the handler never speaks, so nothing about it is "
        "learnable at fire time. What the reader needs standing is the "
        "consequence of switching it off -- the ccy supervisor's model "
        "auto-restore arms only on this signal, so disabling it stops the "
        "restore, and a model they pick themselves is what the signal exists "
        "to distinguish from a machine downgrade"
    ),
    "GoalInjectionHandler": (
        "T3 standing policy: an injected /goal is machine-marked and can never "
        "constitute human authorisation; also documents the inject-goal fallback"
    ),
    "PlanStatusSnapshotHandler": (
        "T3 standing background fact: this PreToolUse sensor feeds "
        "goal_injection's ground-truth transition check for the SAME "
        "Write/Edit, and documents the inference fallback that runs when no "
        "fresh snapshot exists (RV4-m4: ships enabled, opt-out)"
    ),
    "DismissiveLanguageNitpickHandler": (
        "T3 standing norm about deflecting; the fire-time line is one sentence "
        "and the remedy (acknowledge, then fix) is a habit, not a correction. "
        "Held by the Stop twin until Plan 00237 deleted it as unreachable"
    ),
    "HedgingLanguageNitpickHandler": (
        "T3 standing norm about guessing; the section's whole argument — that "
        "deleting the hedge is WORSE than the hedge — cannot fit in the "
        "fire-time line. Held by the Stop twin until Plan 00237 deleted it"
    ),
    "IdleHousekeepingAdvisoryHandler": "T3 a mode the agent opts into and sustains",
    "RecoveryCronAdvisorHandler": "T3 cron-is-not-a-heartbeat governs the whole session",
    "StandingAuthorisationsHandler": "T3 replaying a recorded request is the whole point",
    # -- Test 3, session-scoped: state the agent must hold all session ---
    "CcySupervisorIntegrityHandler": "T3 remediation spans a restart, not one call",
    "FocusModeTriggerHandler": (
        "T3 the command must be known BEFORE anyone types it, and focus then governs "
        "every tick, goal and stop for the rest of the session"
    ),
    "GitUpstreamCheckerHandler": "T3 the rewritten-upstream case must never be 'fixed' by pulling",
    "ReferenceRepoSweepHandler": (
        "T3 the reading is what the agent must hold all session: which reference "
        "clones are trustworthy. The fire-time report names repos, but the rule it "
        "teaches — a repo that CANNOT be checked never nags, so silence means "
        "verified rather than unexamined — governs every later read of them"
    ),
    "HookRegistrationCheckerHandler": "T3 self-repair changes settings.json under the agent",
    "SessionActionsDirectiveHandler": (
        "T3 the handler itself says NOTHING at fire time — its whole output is a "
        "line the ccy supervisor types as a real user turn, and an agent meeting "
        "one needs two durable facts the line cannot carry about itself: that a "
        "🤖 [ccy-supervisor] prefix is machine-generated and authorises nothing, "
        "and that ACTION_REQUIRED is COMPUTED from a failing verifier rather than "
        "declared, so it always means something on disk is mis-configured. Without "
        "the second, the directive reads as one more advisory to weigh — which is "
        "the exact failure Plan 00416 exists to fix"
    ),
    "DocsQaSweepHandler": "T3 drift findings are worked through across the session",
    "ToolDisableAdvisorHandler": "T3 the named settings change awaits a user decision later",
    "PlanQaSweepHandler": "T3 drift findings are worked through across the session",
    "RoutineQaSweepHandler": (
        "T3 drift findings are worked through across the session, same as "
        "plan_qa_sweep — but this one needs a durable fact the fire-time report "
        "cannot carry: a Routine is recurring work that never completes, and every "
        "finding here describes an absence rather than a defect. Without that, "
        "'never run' and 'overdue' read as bookkeeping instead of as the only "
        "evidence that a recurring obligation has quietly stopped being met"
    ),
    "MergeQaReportHandler": (
        "T3 drift findings from what a merge/pull/rebase introduced are worked "
        "through across the session, same as plan_qa_sweep/docs_qa_sweep; the "
        "fire-time report alone would not teach the attribution rule (only "
        "ORIG_HEAD..HEAD-touched findings are shown) or where the rest still "
        "surfaces (the next SessionStart sweep)"
    ),
    "BranchTouchRecorderHandler": (
        "T3 the recorder is silent and never fires a message, yet its git config "
        "keys decide what WorktreeRemove deletes and what the stop guard asks "
        "about: the agent must know before acting that the hooksDaemon* keys "
        "are records, not settings to edit by hand"
    ),
    "EvacuationRecorderHandler": (
        "T3 the recorder is silent and never fires a message, yet what it records "
        "makes destructive_git deny a later removal in the same turn: the agent must "
        "know before acting that exporting a patch protects the worktree and branch "
        "from removal until its next prompt"
    ),
    "CiStateReadingHandler": (
        "T3 the ask-the-seat rule governs what a coordinator says about another "
        "seat's code at any time, not only after a gh CI command; and the agent "
        "needs to know before reporting a run stuck that queued under the "
        "threshold is normal waiting"
    ),
    "CleanupAfterMergeHandler": (
        "T3 the deletion happens after the merge the agent already ran, so the "
        "fire-time report cannot change the merge: the agent needs to know BEFORE "
        "merging that a merged branch disappears (act) with only a restore line, "
        "that a worktree is never removed for it, and that the rest is "
        "branch-sweep --clean's job behind a bundle"
    ),
    "DaemonSyncAfterMergeHandler": (
        "T3 the remedy happens after the advisory — the agent runs the restart "
        "itself, because the handler runs INSIDE the daemon serving the hook and "
        "cannot restart it without dropping the in-flight response. The durable "
        "rule is the one the fire-time report cannot teach: a pulled config is "
        "not in force until a restart, so an unacted advisory leaves the project "
        "believing in protections the process is not applying"
    ),
    "DaemonUpgradeDetectorHandler": (
        "T3 same shape as daemon_sync_after_merge: the remedy happens after "
        "the advisory, because the handler runs INSIDE the daemon serving "
        "the hook and a self-restart would drop the response this session "
        "is waiting on. The trigger is different (another session's "
        "upgrade, checked on every turn, not just after a git operation "
        "this session ran), so the standing rule -- act on it now, nothing "
        "restarts itself -- must be resident rather than assumed already "
        "covered by that other section"
    ),
    "PlanWorkflowAssetCheckerHandler": "T3 names a provisioning command to run later",
    "FailsafeCronSessionAdvisorHandler": (
        "T3 the reconcile happens after the advisory — the agent runs CronList and "
        "CronCreate itself — and the rule that governs it holds for every session: the "
        "daemon cannot read session memory, so the advice says what to check, never that "
        "the failsafe cron is missing, and when it stays silent (resumed session, "
        "recovery_cron_advisor off, failsafe declared) is part of what a reader relies on"
    ),
    "PersistentCronAssertorHandler": (
        "T3 the reconcile happens after the advisory — the agent has to run CronList "
        "and CronCreate itself — and the rule that decides what to do with the report "
        "holds for every session: it lists what the project DECLARED, never what is "
        "absent, because the daemon cannot read Claude Code's session memory. Without "
        "that stated, an agent treats the list as a to-create list and stacks a "
        "duplicate job every session"
    ),
    "DeployedArtefactDriftHandler": (
        "T3 the redeploy that clears a drift happens later in the session, and the "
        "rule that decides WHICH side is wrong has to hold for every report: the "
        "template owns core docs and plan tooling (they are overwritten "
        "unconditionally, so deployed != template is always drift), while a "
        "deliberately CUSTOMISED agent is not drift at all"
    ),
    "ProjectHandlerLoadCheckerHandler": "T3 'your guardrails are OFF' must persist",
    "GitHooksExecutableFixerHandler": "T3 the daemon changed file permissions on your behalf",
    "LspNoiseCheckerHandler": (
        "T3 fix-the-noise-source is a standing rule for every diagnostic the "
        "language server reports for the rest of the session, not just the "
        "exclude gap this check happens to catch at session start"
    ),
    "MarkdownTableFormatterHandler": "T3 the daemon rewrites your .md files after every write",
    "MergeQaAdvisorHandler": (
        "T2 the green targeted run has to exist before the `git merge` this "
        "fires on; at fire time the only remedy left is the slower static "
        "check list"
    ),
    "SecretFileHygieneCheckerHandler": "T3 the remediation commands must survive to be actioned",
    "ModelFallbackDetectorHandler": (
        "T3 'your session runs a substituted model' must persist until the "
        "restart; the snapshot/tuning workflow outlives the fire-time alert"
    ),
    "FlaggableWorkAdvisorHandler": (
        "T2 the delegate-before-reading decision must be made before the tool "
        "call this fires on; the standing delegation discipline cannot fit in "
        "the once-per-path fire-time line"
    ),
    "FailsafeCronBlockageSuppressorHandler": (
        "T1 denies a delivered failsafe-cron tick while a still-valid "
        "'blocked only on human input' marker exists for the session"
    ),
}


@dataclass(frozen=True)
class _DormancyExemption:
    """A recorded claim: this repository's config holds the value that keeps
    a handler dormant, and if it drifts, the handler's guidance must reach
    CLAUDE.md.

    ``dormant_value`` is the boolean ``dotted_key`` must currently equal for
    the handler to STAY dormant here — not always ``False``. The first two
    exemptions below are dormant when their gate is OFF (``False``); Plan
    00395's is dormant when ``daemon.self_install_mode`` is ON (``True``),
    the inverted sense, because that handler exists to warn a CLIENT install
    about an upgrade racing a running daemon, and this repository IS the
    daemon rather than a client of it. Recording the polarity explicitly
    (rather than assuming "dormant means the flag reads False") is what lets
    one drift-check cover both shapes.
    """

    dotted_key: str
    dormant_value: bool


# Handlers that EARN resident guidance and produce it, but whose section is
# absent from this repository's CLAUDE.md on purpose: a config key leaves them
# unable to fire here, so the generator omits them rather than announcing a
# gate the project has switched off (Plan 00390 N2).
#
# The value names the dotted config key that governs it, plus the value that
# keeps it dormant. That is not decoration —
# `test_every_dormancy_exemption_is_still_true` reads the key out of this
# repository's own `.claude/hooks-daemon.yaml` and fails if it no longer
# matches, so an exemption cannot quietly outlive the reason for it.
_DORMANT_IN_THIS_PROJECT: dict[str, _DormancyExemption] = {
    "MergeToMainApprovalHandler": _DormancyExemption(
        "worktree.merge_to_main_requires_human_approval", dormant_value=False
    ),
    "PlanCloseApprovalHandler": _DormancyExemption(
        "plan_workflow.close_requires_human_approval", dormant_value=False
    ),
    "DaemonUpgradeDetectorHandler": _DormancyExemption(
        "daemon.self_install_mode", dormant_value=True
    ),
}

# Handlers that EARN resident guidance but are switched OFF in this repository's
# own config, so the injector never loads them and their section is absent. This
# is not dormancy: a dormant handler is enabled and reports is_dormant(); these are
# not loaded at all. The value is the dotted `enabled` key. The drift check below
# fails the moment that key reads anything but an explicit false, so the exemption
# cannot outlive the decision behind it. HumanApprovalCheckHandler ships disabled
# pending the owner's review of coordinator-level behaviours (#638).
_DISABLED_IN_THIS_PROJECT: dict[str, str] = {
    "HumanApprovalCheckHandler": "handlers.pre_tool_use.human_approval_check.enabled",
}


def _still_disabled(value: object) -> bool:
    """Whether a raw config read keeps a disabled exemption valid.

    Only an explicit false counts: an absent key falls back to the handler's
    default, which a raw YAML read cannot see, and any other value enables it.
    """
    return value is False


# Handlers that correctly return None. The reason is the point: it is what a
# future auditor reads instead of re-deriving the verdict by hand.
_EXEMPT_FROM_GUIDANCE: dict[str, str] = {
    # -- Emit nothing an agent acts on -----------------------------------
    "AccountDisplayHandler": "status-line renderer, no agent-facing action",
    "ScratchInventoryRefresherHandler": "silent background inventory refresh, never a result",
    "ContextSidecarHandler": "status-line renderer, no agent-facing action",
    "CurrentTimeHandler": "status-line renderer, no agent-facing action",
    "PromptCacheIndicatorHandler": "status-line renderer, no agent-facing action",
    "SpendMeterHandler": "status-line renderer, no agent-facing action",
    "SessionModeIndicatorHandler": "status-line renderer, no agent-facing action",
    "UsageIndicatorHandler": "status-line renderer, no agent-facing action",
    "SubagentCacheAggregatorHandler": "observe-only sensor, no agent-facing action",
    "BackgroundTaskRecorderHandler": "observe-only sensor, no agent-facing action",
    "GoalLoopDetectorHandler": "observe-only: logs goal-loop cycles to the transition log, never blocks",
    "SpawnRateAdvisorHandler": (
        "T2: the advice arrives with the spawn it is about and governs the NEXT one; "
        "it never denies and holds no standing policy"
    ),
    "ReviewRoundAdvisorHandler": (
        "T2: the advice arrives with the review dispatch and governs the next round; "
        "it never denies and holds no standing policy"
    ),
    "SubagentHandoffGateHandler": (
        "T4: subagent_context_budget's section states this gate's stop block and its "
        "three-block limit; a second section would bill the same fact twice"
    ),
    "BranchSubagentStopGuardHandler": (
        "T4: branch_stop_guard's section states the shared guard, its three-block "
        "limit and the sub-agent scope; a second section would bill the same fact twice"
    ),
    "OwnerDirectivesRegisterHandler": (
        "T4: the replay IS the whole message, delivered on the first prompt and re-delivered "
        "on a cadence; it never denies, so a resident section would bill the same fact twice"
    ),
    "DispatchModelRecorderHandler": "observe-only sensor, no agent-facing action",
    "BranchRejectAgentBinderHandler": "observe-only sensor, no agent-facing action",
    "BranchRejectDispatchReleaserHandler": "observe-only sensor, no agent-facing action",
    "BranchRejectVerdictRecorderHandler": "observe-only sensor, no agent-facing action",
    "SubagentTierAdvisorHandler": (
        "T2: the advice arrives with the dispatch it is about and governs the NEXT one; "
        "it never denies, and the tier: token it names is in the message itself"
    ),
    "WorkflowFanoutAdvisorHandler": (
        "T2: the advice arrives with the Workflow call and governs the next script; "
        "it never denies and holds no standing policy"
    ),
    "DaemonStatsHandler": "status-line renderer, no agent-facing action",
    "DowngradeIndicatorHandler": "status-line renderer, no agent-facing action",
    "EnvironmentIndicatorHandler": "status-line renderer, no agent-facing action",
    "GitBranchHandler": "status-line renderer, no agent-facing action",
    "GitRepoNameHandler": "status-line renderer, no agent-facing action",
    "HostHostnameHandler": "status-line renderer, no agent-facing action",
    "ModelContextHandler": "status-line renderer, no agent-facing action",
    "MultithreadIndicatorHandler": "status-line renderer, no agent-facing action",
    "StartupCleanupHandler": "status-line renderer, no agent-facing action",
    "SupervisorIndicatorHandler": "status-line renderer, no agent-facing action",
    "UpgradeNotifierHandler": "status-line renderer, no agent-facing action",
    "WorkingDirectoryHandler": "status-line renderer, no agent-facing action",
    "CompactionSignalHandler": "writes a signal file for the supervisor, not the agent",
    "AgentDispatchRecorderHandler": "silent sensor: writes a name -> subagent_type record for the full-QA blocker, no agent-facing action",
    "PlanFactCheckFeedHandler": "silent sensor: stores a pending record in daemon state, no agent-facing action",
    "CronRecordKeeperHandler": (
        "silent state-file writer, never denies and never speaks (T1 no, T3 no); "
        "the one thing an agent must do about the record, refresh through "
        "CronDelete + CronCreate, is in cron_stop_enforcer's guidance and in its "
        "deny reason, so a section here would only repeat them"
    ),
    "StopFailureRecorderHandler": (
        "silent state-file writer, never denies and never speaks (T1 no, T3 no); "
        "Claude Code ignores a StopFailure hook's output, and the failure it records "
        "is shown to the human by the usage indicator in the status line"
    ),
    "EvacuationTurnMarkerHandler": (
        "silent state-file writer, never denies and never speaks (T1 no, T3 no); "
        "it only advances the main thread's turn counter at each prompt"
    ),
    "StopFailureResolverHandler": (
        "silent state-file writer, never denies and never speaks (T1 no, T3 no); "
        "it only marks the recorded failure resolved when the session is prompted again"
    ),
    "QuotaResumeRecorderHandler": (
        "silent state-file writer, never denies and never speaks (T1 no, T3 no); "
        "a Notification hook cannot inject context, and limit_rebrief delivers the "
        "re-brief it feeds"
    ),
    "BranchPoolPressureAdvisorHandler": (
        "never denies (T1 no); the warning is delivered in full at fire time, naming the "
        "pool, its count and the branch to finish, and the standing branch policy is "
        "already carried by branch_creation_guard"
    ),
    "BranchPoolPressurePromptHandler": (
        "never denies (T1 no); the same fire-time warning as its PreToolUse twin, which "
        "needs no resident guidance either"
    ),
    "LimitRebriefHandler": (
        "never denies (T1 no); each message is a one-shot delivered in full at "
        "fire-time, naming the agent and the places to look, not a standing policy "
        "to hold across turns"
    ),
    "WorkQueueRebriefHandler": (
        "never denies (T1 no); the list of running agents is delivered in full at "
        "fire-time, with each agent's respawn facts, and is not a standing policy to "
        "hold across turns (T3 no)"
    ),
    "MonorepoDetectorHandler": (
        "never denies (T1 no); one-shot correction delivered fully at fire-time "
        "(paste-ready projects: block), not a standing policy to hold across "
        "later decisions (T3 no)"
    ),
    "DisclosureResetPreCompactHandler": "resets internal disclosure state, no agent-facing action",
    "DisclosureResetSessionStartHandler": "resets internal disclosure state, no agent-facing action",
    "WorktreeRemoveHandler": "prunes stale registrations; nothing to do differently",
    # -- Test 4: the fire-time message already says all of it ------------
    "BritishEnglishHandler": "T4 names the exact spelling and its replacement",
    "DaemonDocsGuardHandler": "T4 one sentence at fire time carries the whole advice",
    "GitContextInjectorHandler": "T4 the injected git status IS the content",
    "GlobalNpmAdvisorHandler": "T4 never denies; the fire-time note is the whole advice",
    "InstalledPluginEditAdvisorHandler": (
        "T4 never denies; the fire-time note names the file, the update that "
        "discards it, and the fork/upstream remedy"
    ),
    "WebSearchYearHandler": "T4 message already carries the year, query and alternatives",
    "GitFilemodeCheckerHandler": "T4 fires once at session start with the full remedy",
    "PrePushHookGapCheckerHandler": "T4 fires once at session start with the gap and the fix",
    "PluginHooksAdvisorHandler": (
        "T4 fires once at session start naming each plugin, its hook events and "
        "how to acknowledge it; nothing to hold across later decisions"
    ),
    "RelayBinaryCheckerHandler": (
        "T4 fires at session start naming the unusable relay binary and the one "
        "command that provisions it; the warning carries its own fix, so nothing "
        "needs to stay resident once it has been read"
    ),
    "UnprovenVenvAdvisorHandler": (
        "T4 fires at session start naming each venv the code cannot prove stale, "
        "its evidence and the exact removal command; the finding carries its own "
        "instructions and the agent clears it in one command per venv, so nothing "
        "needs to stay resident once it has been read"
    ),
    "ForgeSettingsAdvisorHandler": (
        "T4 fires once at a new session naming each forge setting that undoes "
        "merge-commit landings; it never denies anything, and the owner changes "
        "the settings, so nothing needs to stay resident once it has been read"
    ),
    "WorkflowLinterAdvisorHandler": (
        "T4 fires once at a new session naming the workflow linter, what it checks "
        "and its release page; it never denies anything, so there is no block to "
        "avoid and nothing needs to stay resident once it has been read"
    ),
    "GuardConfigDriftHandler": (
        "T4 fires once at session start naming each weakened guard and both "
        "remedies. Deliberately NOT grouped with ProjectHandlerLoadCheckerHandler, "
        "whose T3 'guardrails are OFF' must persist because the agent CANNOT clear "
        "it and must work around degraded protection all session; this condition is "
        "cleared by the agent in one command, so the fact need not be resident. The "
        "preventive half -- stopping the weakening rather than reporting it -- is "
        "Plan 00412 class 2(a)'s commit-time gate, not resident text here"
    ),
    "GuardConfigCommitGateHandler": (
        "T4 fires at the moment of the commit, naming each weakened guard and "
        "which version of the config it read. Resident text would be the WRONG "
        "shape for this one: it reports rather than denies, so there is no rule "
        "to learn in advance and nothing an agent could do differently having "
        "read it. Two designs that WOULD need resident guidance -- a required "
        "`RULE CHANGE:` marker, and a requirement to name the weakened handler "
        "-- were both measured against this repository's history and both "
        "misfired on the majority of commits that were already explaining "
        "themselves, which is why neither shipped"
    ),
    "GitignoreSafetyCheckerHandler": "T4 fires once at session start with the full remedy",
    "OptimalConfigCheckerHandler": "T4 fires once at session start with the full remedy",
    "SuggestStatusLineHandler": "T4 fires once at session start with the full remedy",
    "VersionCheckHandler": "T4 fires once at session start with the full remedy",
    "ContractStalenessHandler": "T4 fires once at session start with the full remedy",
    "CoordinatorBoardHandler": (
        "T4 the session-start pointer at the teamchat:coordinator skill (the source "
        "of truth) IS the content, repeated on every new, resumed or compacted "
        "session of a coordinator seat; resident text would reach every "
        "non-team project for nothing"
    ),
    "CoordinatorConductHandler": (
        "T4 the session-start conduct and return pointers at the teamchat:coordinator "
        "skill (the source of truth) ARE the content, given on every new, resumed "
        "or compacted session of a coordinator seat; resident text would reach "
        "every non-team project for nothing"
    ),
    "RemoteDocsCommitGateHandler": (
        "T4 the deny names every offending staged file, its specific problem "
        "and the capture command. The standing policy — that the tree is "
        "captured rather than authored, and that a Bash-authored file is "
        "caught here instead — is already in `remote_docs_provenance`'s "
        "resident section, which names this gate explicitly"
    ),
    "RemoteDocsRoutingHandler": (
        "T4 the deny names the local path, both dates and the refresh command, "
        "and the allow-with-hint names the exact capture command — the "
        "fire-time message carries the whole decision. The standing policy an "
        "agent needs BEFORE fetching (the corpus exists; check it first) is "
        "already in `remote_docs_provenance`'s resident section, and a second "
        "copy would be duplicated truth"
    ),
    "RemoteDocsStalenessHandler": (
        "T4 the report names each stale document and both refresh commands, "
        "and it is silent in the overwhelming majority of projects (no "
        "vendored tree at all) -- resident guidance would be permanent "
        "context for a corpus most projects do not have. The 'capture, do "
        "not author' policy that IS standing lives in the write-time gate's "
        "guidance instead"
    ),
    "SkillOpportunityDetectorHandler": "T4 fires once per cadence with the full remedy",
    "ConfigOptimisationReminderHandler": "T4 fires once at session start with the full remedy",
    "CriticalThinkingAdvisoryHandler": "T4 the injected advisory IS the content",
    "TeammateReapAdvisorHandler": (
        "T4 never denies (T1 no), and the fire-time message carries the whole "
        "of it: the count the payload reported, why an idle teammate still "
        "reads as running, and the exact remedy (ListAgents, then TaskStop). "
        "It also fires at precisely the moment the situation exists, so there "
        "is nothing to hold in advance. The standing half -- reap a teammate "
        "once its work is harvested -- is canonical in CLAUDE/AgentTeam.md "
        "(Plan 00419 N5); a resident copy would be duplicated truth paid for "
        "on every session by every project, most of which never register a "
        "background task at all"
    ),
    # -- Test handlers ---------------------------------------------------
}


def _project_root() -> Path:
    """Return the repository root (this file is tests/integration/<name>.py)."""
    return Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _project_context() -> None:
    """Initialise ProjectContext so handlers that read it can be constructed.

    Six handlers call ``project_root()`` from ``__init__`` and raise without
    it. They must be CONSTRUCTED, not skipped — a handler that drops out of
    discovery is precisely the silent escape this suite prevents.

    Function-scoped on purpose: the root ``conftest.py`` resets the singleton
    after EVERY test, so a module-scoped setup would serve the first test in
    this file and leave the rest to fail on a torn-down context.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    if not getattr(ProjectContext, "_initialized", False):
        ProjectContext.initialize(_project_root() / ".claude" / "hooks-daemon.yaml")


def _discover_handler_classes() -> dict[str, type[Handler]]:
    """Every concrete Handler subclass under the handlers package.

    Discovered, not hardcoded — a hardcoded list is blind to exactly the new
    handler this guard exists to catch.
    """
    found: dict[str, type[Handler]] = {}
    for _finder, module_name, _ispkg in pkgutil.walk_packages(
        handlers_pkg.__path__, prefix=handlers_pkg.__name__ + "."
    ):
        module = importlib.import_module(module_name)
        for attribute_name, attribute in vars(module).items():
            if (
                inspect.isclass(attribute)
                and issubclass(attribute, Handler)
                and attribute is not Handler
                and attribute.__module__ == module.__name__
                and not getattr(attribute, "__abstractmethods__", None)
            ):
                found[attribute_name] = attribute
    return found


def _guidance_of(class_name: str) -> str | None:
    """Construct the handler and return its guidance.

    Constructor failures are raised, never swallowed: an uninstantiable
    handler is a real defect and must fail loudly here.
    """
    handler: Any = _discover_handler_classes()[class_name]()
    guidance: str | None = handler.get_claude_md()
    return guidance


class TestEveryHandlerHasARecordedVerdict:
    """The completeness property. Everything else is detail."""

    def test_no_handler_is_unclassified(self) -> None:
        discovered = set(_discover_handler_classes())
        classified = set(_EARNS_GUIDANCE) | set(_EXEMPT_FROM_GUIDANCE)

        unclassified = sorted(discovered - classified)

        assert not unclassified, (
            "These handlers have no recorded get_claude_md() verdict:\n  "
            + "\n  ".join(unclassified)
            + "\n\nApply the four tests in CLAUDE/HANDLER_DEVELOPMENT.md and add each "
            "handler to _EARNS_GUIDANCE or _EXEMPT_FROM_GUIDANCE above, with a reason. "
            "`return None` is a decision that costs a future auditor real work to "
            "re-derive; the reason string is what makes it a decision rather than a "
            "deferral."
        )

    def test_no_classification_names_a_handler_that_no_longer_exists(self) -> None:
        """Also the vacuity guard for the whole suite.

        If discovery silently returned nothing — a broken import, a renamed
        package — the unclassified check above would pass on an empty set and
        the suite would be green while checking nothing. This test fails loudly
        in that case, because every classified name would look stale.
        """
        discovered = set(_discover_handler_classes())
        classified = set(_EARNS_GUIDANCE) | set(_EXEMPT_FROM_GUIDANCE)

        stale = sorted(classified - discovered)

        assert not stale, (
            f"Classified handlers that no longer exist: {stale}. Remove them — a "
            "stale entry makes the table look more complete than it is."
        )

    def test_the_two_classifications_are_disjoint(self) -> None:
        both = sorted(set(_EARNS_GUIDANCE) & set(_EXEMPT_FROM_GUIDANCE))

        assert not both, f"Handlers classified as both covered and exempt: {both}"

    @pytest.mark.parametrize(
        "class_name", sorted(set(_EARNS_GUIDANCE) | set(_EXEMPT_FROM_GUIDANCE))
    )
    def test_every_verdict_carries_a_reason(self, class_name: str) -> None:
        reason = _EARNS_GUIDANCE.get(class_name) or _EXEMPT_FROM_GUIDANCE.get(class_name) or ""

        assert reason.strip(), (
            f"{class_name} is classified with an empty reason. A bare name records "
            "that someone typed something, not that they decided anything."
        )


class TestAnExemptHandlerCannotQuietlyDeny:
    """Test 1 is the strongest test, so a `None` that defeats it needs argument.

    Added after this suite shipped, because the suite as first written could
    not have caught its own worst entry. `ValidateEslintOnWriteHandler` was
    recorded exempt on the reason that `lint_on_edit`'s section already covered
    it. Both handlers agreed with their table rows, so every check passed —
    while the exemption was wrong twice over: `lint_on_edit` lists nine
    languages and TypeScript is not one of them, and the two degrade in
    OPPOSITE directions (`lint_on_edit` ALLOWs a missing linter or a timeout;
    the ESLint handler DENIES both). The section claimed to cover it stated a
    guarantee that was false for the case it supposedly covered.

    Reading the reasons found nothing. Asking mechanically which exempt
    handlers contain a DENY path found it immediately — which is the whole
    argument for a guard over a review.

    A future handler may genuinely deny and still be exempt under Test 4. That
    is a real possibility, not an impossible one, so the remedy is an entry in
    `_EXEMPT_DESPITE_DENYING` naming the section that covers it — verified by
    reading that section, not assumed.
    """

    # Exempt handlers that CAN deny, each naming the resident section that
    # genuinely covers them. Deliberately empty: every deny-capable handler
    # currently earns its own section. An addition here should be argued.
    _EXEMPT_DESPITE_DENYING: ClassVar[dict[str, str]] = {
        "BranchSubagentStopGuardHandler": (
            "branch_stop_guard's section, which states that a stop (main thread or "
            "sub-agent) leaving branch work behind is denied up to three times and names "
            "the sub-agent scope. Verified by reading that section"
        ),
        "SubagentHandoffGateHandler": (
            "subagent_context_budget's section, which states that past hard_tokens this "
            "gate BLOCKS the agent's stop until the named handoff file exists, at most "
            "three times. Verified by reading that section"
        ),
        "RemoteDocsCommitGateHandler": (
            "remote_docs_provenance's section, which states the capture-not-"
            "authoring rule this gate enforces at a second moment. That section "
            "also warns that a Bash-authored file never reaches the write-time "
            "gate, which is exactly what this one exists to catch, so the "
            "standing policy an agent needs is already resident. Verified by "
            "reading that section"
        ),
        "RemoteDocsRoutingHandler": (
            "remote_docs_provenance's section, which states this handler's deny "
            "explicitly rather than implying it: that a WebFetch of an already-"
            "vendored, still-fresh URL is DENIED, that a STALE copy is never "
            "blocked because the fetch is the refresh, and that an unvendored "
            "URL is always allowed. Verified by reading that section, not "
            "assumed. One resident section for one subject: a second copy of "
            "the corpus policy would be duplicated truth, and the two would "
            "drift"
        ),
    }

    @staticmethod
    def _module_can_deny(handler_class: type[Handler]) -> bool:
        """Whether the handler's own module names a DENY decision.

        Deliberately a static check on the module source, not a call into
        ``handle()`` — constructing every handler with inputs that reach its
        deny branch is not tractable, and a guard that is hard to run is a
        guard that gets deleted.

        Its reach, measured rather than assumed: all 33 handlers currently
        recorded as passing Test 1 are detected, so there are no false
        negatives across the known deniers. It would miss a handler that denies
        via a helper in another module, or through a decision held in a
        variable. Neither shape exists today; if one appears, this returns
        False and the handler escapes the check — so a new deny path that does
        not read ``Decision.DENY`` in its own module needs the classification
        made by hand.
        """
        module = inspect.getmodule(handler_class)
        source = inspect.getsource(module) if module else ""
        return "Decision.DENY" in source

    def test_no_exempt_handler_has_an_unargued_deny_path(self) -> None:
        classes = _discover_handler_classes()

        offenders = sorted(
            name
            for name in _EXEMPT_FROM_GUIDANCE
            if name not in self._EXEMPT_DESPITE_DENYING and self._module_can_deny(classes[name])
        )

        assert not offenders, (
            "These handlers are recorded as exempt from resident guidance but can "
            f"DENY a tool call: {offenders}.\n\n"
            "Test 1 says a denial burns a turn and cancels every sibling tool call, "
            "so guidance that prevents one has already paid for itself. Either move "
            "the handler to _EARNS_GUIDANCE and write the section, or add it to "
            "_EXEMPT_DESPITE_DENYING naming the resident section that covers it — "
            "having READ that section and confirmed it covers this handler's "
            "languages AND its failure behaviour. That check is the one that was "
            "skipped last time."
        )

    def test_the_deny_exemption_list_names_real_handlers(self) -> None:
        discovered = set(_discover_handler_classes())

        stale = sorted(set(self._EXEMPT_DESPITE_DENYING) - discovered)

        assert not stale, f"_EXEMPT_DESPITE_DENYING names handlers that do not exist: {stale}"


class TestTheVerdictsMatchReality:
    """A table that drifts from the code is worse than no table."""

    @pytest.mark.parametrize("class_name", sorted(_EARNS_GUIDANCE))
    def test_a_covered_handler_actually_returns_guidance(self, class_name: str) -> None:
        guidance = _guidance_of(class_name)

        assert guidance is not None and guidance.strip(), (
            f"{class_name} is recorded as earning resident guidance "
            f"({_EARNS_GUIDANCE[class_name]}) but get_claude_md() returned nothing. "
            "Either implement it or move the handler to _EXEMPT_FROM_GUIDANCE with "
            "the reason it no longer earns a section."
        )

    @pytest.mark.parametrize("class_name", sorted(_EXEMPT_FROM_GUIDANCE))
    def test_an_exempt_handler_actually_returns_none(self, class_name: str) -> None:
        guidance = _guidance_of(class_name)

        assert guidance is None, (
            f"{class_name} is recorded as exempt ({_EXEMPT_FROM_GUIDANCE[class_name]}) "
            "but get_claude_md() now returns content. Every client project pays for "
            "that content on every session. Move it to _EARNS_GUIDANCE naming the test "
            "it passes, or remove the guidance."
        )


class TestGuidanceActuallyReachesClaudeMd:
    """Returning a section is not the same as the section arriving.

    Everything above this class checks what a handler RETURNS. Plan 00237
    proved that is only half the property: the language detectors' guidance was
    moved onto the `nitpick` handlers — live, enabled, returning a full section
    that `test_a_covered_handler_actually_returns_guidance` was perfectly happy
    with — and the next daemon restart DELETED both sections from CLAUDE.md and
    auto-committed the deletion. Pseudo-event handlers dispatch through
    `PseudoEventDispatcher`, and the injector walked only `EventRouter`'s
    chains, so it never saw them.

    Every check in this file passed throughout. So did the whole QA suite. The
    only visible symptom was a commit titled "Auto: hooks daemon regenerated
    CLAUDE.md handler guidance" whose diff was 37 deletions and no additions.

    `check_repo_hygiene.py`'s `orphaned-handler-guidance` rule covers the
    OPPOSITE direction — a section in CLAUDE.md with no handler behind it. This
    is the missing half: a handler with guidance and no section. Both
    directions are needed; neither implies the other.
    """

    def _markers_in_claude_md(self) -> set[str]:
        """Handler display names recorded in the repo's own CLAUDE.md.

        Read through the injector's own reader, never a local regex — a second
        copy of the marker format is the copy that silently stops matching.
        """
        from claude_code_hooks_daemon.core.claude_md_injector import handler_names_in_guidance

        claude_md = _project_root() / "CLAUDE.md"
        return set(handler_names_in_guidance(claude_md.read_text(encoding="utf-8")))

    def test_the_markers_are_readable_at_all(self) -> None:
        """Vacuity guard: an empty marker set would make the next test pass blind."""
        assert self._markers_in_claude_md(), (
            "No handler provenance markers found in CLAUDE.md. Either the guidance "
            "block is missing entirely or the marker format changed — in both cases "
            "the coverage check below would pass while checking nothing."
        )

    def test_every_earning_handler_has_a_section_in_claude_md(self) -> None:
        classes = _discover_handler_classes()
        present = self._markers_in_claude_md()

        # Promoted prose is marked by display name; a tiered handler or
        # advisory line names its handler by config key (Plan 00644).
        missing = sorted(
            f"{class_name} (name={classes[class_name]().name})"
            for class_name in _EARNS_GUIDANCE
            if class_name not in _DORMANT_IN_THIS_PROJECT
            and class_name not in _DISABLED_IN_THIS_PROJECT
            and classes[class_name]().name not in present
            and classes[class_name]().config_key not in present
        )

        assert not missing, (
            "These handlers are recorded as earning resident guidance, and their "
            "get_claude_md() returns it, but no section for them reached this "
            "repository's CLAUDE.md:\n  " + "\n  ".join(missing) + "\n\n"
            "The guidance is being produced and dropped. Check that the handler is "
            "reachable by ClaudeMdInjector — the injector is handed a list built in "
            "DaemonController.initialise(), and a handler registered anywhere other "
            "than an EventRouter chain (a pseudo-event, for instance) has to be added "
            "to that list explicitly. Restart the daemon after fixing, since the block "
            "is only regenerated on startup.\n"
            "If the handler is instead DISABLED in this project's config, that is "
            "worth fixing too: this repo dogfoods its own handlers, so an earning "
            "handler that is off here is untested guidance."
        )

    def test_the_cron_arming_vocabulary_reached_claude_md(self) -> None:
        """Plan 00337 Phase 2, Task 2.2: the phrasings arrive, not just exist.

        This is the same "returning is not arriving" property the class was
        built for, applied to the one section whose absence has a measured
        cost. Four consecutive hourly failsafe-cron ticks each burned a model
        turn because the agent did not know a phrasing existed that would stop
        them — while a matching phrase was, unlabelled, already resident.

        Asserted against the RENDERED CLAUDE.md rather than
        ``get_claude_md()``, because the suppressor handler is the cautionary
        case: its own guidance names the arming shape verbatim and the only
        line that survived into CLAUDE.md is a rules-table row explaining how
        to CLEAR the marker. Prose can be compressed away on the journey in.
        """
        from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import (
            _AWAITING_HUMAN_SENTINEL,
            _HUMAN_BLOCKED_EXAMPLES,
        )

        claude_md = (_project_root() / "CLAUDE.md").read_text(encoding="utf-8")
        advertised = (_AWAITING_HUMAN_SENTINEL, *_HUMAN_BLOCKED_EXAMPLES)
        missing = [example for example in advertised if example not in claude_md]

        assert not missing, (
            "These cron-suppression arming phrasings never reached CLAUDE.md: "
            f"{missing}\n\n"
            "auto_continue_stop.get_claude_md() renders them from "
            "_HUMAN_BLOCKED_EXAMPLES, so the likeliest cause is simply that "
            "the daemon has not been restarted since the guidance changed — "
            "the block is only regenerated on startup. Restart and re-run. If "
            "they are still missing after a restart, the guidance is being "
            "produced and dropped on the way in."
        )

    def test_the_handler_reference_quotes_real_arming_phrases(self) -> None:
        """The tuple's OTHER consumer, which nothing was checking.

        ``_HUMAN_BLOCKED_EXAMPLES`` feeds two documents. ``CLAUDE.md`` is
        GENERATED from it, so it cannot drift and the test above is really
        checking delivery. ``HANDLER_REFERENCE.md`` is hand-written, and it
        had drifted: it quoted "waiting on the owner's decision", which is
        neither entry — it conflates "blocked only on the owner's input" with
        "waiting on the user's decision". An agent copying that phrase gets
        one that does not arm the marker, which is the exact failure this plan
        exists to remove.

        Scoped to quoted phrases that LOOK like arming phrases, so the
        reference stays free to paraphrase: only a string that starts like one
        of the real shapes has to actually be one.
        """
        import re as _re

        from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import (
            _HUMAN_BLOCKED_EXAMPLES,
        )

        reference = (_project_root() / "docs" / "guides" / "HANDLER_REFERENCE.md").read_text(
            encoding="utf-8"
        )
        # The vocabulary an arming phrase opens with, per _HUMAN_BLOCKED_EXAMPLES.
        openers = ("blocked only on", "need user", "waiting on the", "waiting only on")
        quoted = _re.findall(r'"([^"\n]{10,60})"', reference)
        arming_like = [q for q in quoted if q.lower().startswith(openers)]
        impostors = [q for q in arming_like if q not in _HUMAN_BLOCKED_EXAMPLES]

        assert not impostors, (
            "HANDLER_REFERENCE.md quotes phrases that read as cron-suppression "
            f"arming shapes but are not in _HUMAN_BLOCKED_EXAMPLES: {impostors}\n\n"
            "An agent copying one of these gets a phrase that does not arm the "
            "marker. Quote a real entry, or reword so it does not read as a "
            f"literal arming phrase. The real set is: {list(_HUMAN_BLOCKED_EXAMPLES)}"
        )

    def test_the_handler_reference_drift_guard_has_teeth(self) -> None:
        """A guard that cannot fail proves nothing.

        Pins that the guard really would have caught the drift it was written
        for, rather than passing because its regex matches nothing.
        """
        import re as _re

        from claude_code_hooks_daemon.handlers.stop.auto_continue_stop import (
            _HUMAN_BLOCKED_EXAMPLES,
        )

        openers = ("blocked only on", "need user", "waiting on the")
        drifted = 'the set ("waiting on the owner\'s decision" and others)'
        quoted = _re.findall(r'"([^"\n]{10,60})"', drifted)
        arming_like = [q for q in quoted if q.lower().startswith(openers)]

        assert arming_like, "the guard's regex no longer recognises an arming-like phrase"
        assert [q for q in arming_like if q not in _HUMAN_BLOCKED_EXAMPLES]


class TestTheDormancyExemptionsAreStillTrue:
    """Plan 00390 N2.

    A named exemption is a claim about this repository's config, and a claim
    that nobody re-checks is how the original defect arose: CLAUDE.md asserted
    a gate was in force long after it was switched off. These tests read the
    real config file, so a drift away from the recorded dormant value breaks
    the build rather than silently leaving a handler's guidance dropped.
    """

    @staticmethod
    def _config_value(dotted_key: str) -> Any:
        """Read a dotted key out of this repository's own daemon config."""
        import yaml

        config_path = _project_root() / ".claude" / "hooks-daemon.yaml"
        node: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def test_the_config_file_is_readable_at_all(self) -> None:
        """Vacuity guard: a key lookup that always returns None proves nothing."""
        assert self._config_value("plan_workflow.enabled") is True

    @pytest.mark.parametrize("class_name", sorted(_DORMANT_IN_THIS_PROJECT))
    def test_every_dormancy_exemption_is_still_true(self, class_name: str) -> None:
        exemption = _DORMANT_IN_THIS_PROJECT[class_name]
        value = self._config_value(exemption.dotted_key)
        # A key ABSENT from the YAML reads as `None` here (this is a raw YAML
        # read, not the Pydantic-defaulted config), and every dotted key
        # exempted so far defaults to `False` when unset. So `None` and
        # `False` both satisfy a `dormant_value=False` claim (the ordinary
        # "not on disk, hence off" case), but only an EXPLICIT `True` on disk
        # satisfies a `dormant_value=True` claim -- absence there would mean
        # the flag is actually off, i.e. NOT dormant.
        still_dormant = value is True if exemption.dormant_value else value is not True
        assert still_dormant, (
            f"{class_name} is exempted from CLAUDE.md guidance coverage because "
            f"`{exemption.dotted_key}` == {exemption.dormant_value} keeps it "
            f"dormant in this project — but the config now reads {value!r}. The "
            f"handler can fire, so its guidance must reach CLAUDE.md: remove it "
            f"from _DORMANT_IN_THIS_PROJECT and restart the daemon to regenerate "
            f"the block."
        )

    @pytest.mark.parametrize("class_name", sorted(_DORMANT_IN_THIS_PROJECT))
    def test_every_exempted_handler_actually_declares_dormancy(self, class_name: str) -> None:
        """The exemption must be backed by the mechanism, not just by this list.

        Checked through ``CanBeDormant`` rather than ``hasattr``: it is the
        protocol the generator itself tests against, so this asserts the same
        contract the production path uses instead of a lookalike.
        """
        from claude_code_hooks_daemon.core.claude_md_injector import CanBeDormant

        classes = _discover_handler_classes()
        handler = classes[class_name]()
        assert isinstance(handler, CanBeDormant), (
            f"{class_name} is listed as dormant in this project, but it does not "
            f"implement is_dormant(), so the CLAUDE.md generator has no way to know "
            f"that — its section would be dropped for some OTHER reason."
        )
        assert handler.is_dormant() is True

    @pytest.mark.parametrize("class_name", sorted(_DISABLED_IN_THIS_PROJECT))
    def test_every_disabled_exemption_is_still_disabled(self, class_name: str) -> None:
        dotted_key = _DISABLED_IN_THIS_PROJECT[class_name]
        value = self._config_value(dotted_key)
        assert _still_disabled(value), (
            f"{class_name} is exempted from CLAUDE.md guidance coverage because "
            f"`{dotted_key}` is false in this project, but the config now reads "
            f"{value!r}. Enabled again, its guidance must reach CLAUDE.md: remove it "
            f"from _DISABLED_IN_THIS_PROJECT and restart the daemon to regenerate the block."
        )

    @pytest.mark.parametrize(
        ("value", "still_disabled"),
        [(False, True), (True, False), (None, False), ("false", False), (0, False)],
    )
    def test_the_disabled_drift_check_fires_once_re_enabled(
        self, value: object, still_disabled: bool
    ) -> None:
        """Re-enabling the handler, or dropping the key, must void the exemption."""
        assert _still_disabled(value) is still_disabled

    @pytest.mark.parametrize("class_name", sorted(_DISABLED_IN_THIS_PROJECT))
    def test_a_disabled_handler_still_earns_guidance(self, class_name: str) -> None:
        """Off here is not exempt everywhere: a project that enables it gets the section."""
        assert class_name in _EARNS_GUIDANCE
        assert class_name not in _EXEMPT_FROM_GUIDANCE
        assert class_name not in _DORMANT_IN_THIS_PROJECT

    @pytest.mark.parametrize("class_name", sorted(_DORMANT_IN_THIS_PROJECT))
    def test_a_dormant_handler_still_earns_guidance(self, class_name: str) -> None:
        """Dormant is not the same as exempt, and the two lists must not blur.

        A dormant handler still EARNS resident guidance — it would be written
        the moment the project turned the key on. Listing it in
        `_EXEMPT_FROM_GUIDANCE` instead would wrongly record it as a handler
        with nothing to say.
        """
        assert class_name in _EARNS_GUIDANCE
        assert class_name not in _EXEMPT_FROM_GUIDANCE
