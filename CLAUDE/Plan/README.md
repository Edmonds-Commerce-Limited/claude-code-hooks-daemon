# Plans Index

This directory contains implementation plans for the Claude Code Hooks Daemon project. Plans follow the workflow defined in `/workspace/CLAUDE/PlanWorkflow.md`.

## Active Plans

Ordered as the roadmap: tiers run top to bottom in the order the work will be done.

### Now (in flight)

- [00674: hooks contract audit 2.1.358](00674-hooks-contract-audit-2-1-358/PLAN.md) - In Progress, Medium (audit record: vendored hooks contract moved from 2.1.296 to the 2.1.358 page, two new events, checker results for the coordinator in AUDIT.md section 7)

- [00670: no daemon in worktree 1020](00670-no-daemon-in-worktree-1020/PLAN.md) - In Progress, High (#1020/#1006 for v3.80.14, owner rule Q44: a linked worktree, or a daemon clone inside one, never builds or starts a daemon, and worktree-reap treats the daemon's named runtime files there as regenerable)

- [00665: branch hygiene full solution](00665-branch-hygiene-full-solution/PLAN.md) - In Progress, High (owner direction: every branch and worktree hygiene gap inventoried with its status, testable acceptance for a complete solution, and three must-haves for v3.80.0: merged remote branches deleted with no backup, parking never publishes, a human-approval path for an accidentally published branch)

- [00666: branch finished proof shared](00666-branch-finished-proof-shared/PLAN.md) - In Progress, High (#802/#812/#224 for v3.80.7: preflight, worktree-reap, delete-branch and the branch-reject list give one verdict, merged / held elsewhere / remaining, from the one delete decision, with empty-tree commits such as park markers dropped first)

- [00668: branch hook noise say once and ledger](00668-branch-hook-noise-say-once-and-ledger/PLAN.md) - Not Started, High (#391 and owner Q142: say a branch state once per change instead of on every Stop, never name a branch with a live park, keep or block record, then build the branch ledger; phases 1 and 2 (Stop, SessionStart, prompt and tool-call noise) ship in v3.80.7 on fix/391-stop-branch-noise; supersedes 00619's repeat-every-call warning and completes 00656 Task 2.5)

- [00656: branch hygiene merged is handover](00656-branch-hygiene-merged-is-handover/PLAN.md) - In Progress, High (owner-approved Q14 spec: a branch whose tip is in another remote branch is handed over and auto-removed local and remote; selective over-cap blocking; quiet pool warning; one teamchat exit for an over-cap stop)

- [00649: plans on a meta branch design](00649-plans-on-a-meta-branch-design/PLAN.md) - In Progress (owner request: plans and journals on an orphan `plans` branch mounted at `CLAUDE/Plan`, linked to code commits by trailers, so plan-only commits run no code CI; Phase 1 design written (DESIGN.md, TRIALS.md, INVENTORY.md); next: the owner's review in the hooks-daemon question 3 thread, then the Phase 2 dogfood)

- [00627: scratch management ttl and filing](00627-scratch-management-ttl-and-filing/PLAN.md) - In Progress (owner request: a 24-hour TTL per scratch entry, then filed, archived or kept only on machine proof; `scratch-sweep`, caps, per-session directories; Phases 1-5, 6.1, 6.2 and 7 on main at `e769e01f8`; open: Tasks 0.2, 0.3, 3.9, 6.3 (blocked on Plan 00623), Phase 8, owner call on the keep-marker guard and unparseable commands; takes over Plan 00560's sweep)

- [00623: secret guard structural fail closed walks and link index](00623-secret-guard-structural-fail-closed-walks-and-link-index/PLAN.md) - In Progress (one shared finished-or-not result and fail-closed handler for every bounded walk in the secret and flaggable guards, plus an off-hot-path link index so the 512 directory cap stops over-denying; Plan 00614's branch is merged and shipped in v3.76.0; open: re-measure usability here and ledger the final review's escapes; no loosening)

- [00650: code mode dogfood research](00650-code-mode-dogfood-research/PLAN.md) - Blocked (on the owner: Q11 asks for a non-Code-Mode teammate seat, which the four open tasks need; owner request: move this repo into Claude Code Code Mode to dogfood it; research done in RESEARCH-code-mode.md; implementation starts after v3.77.1; first gap: `onFailure: "block"` on the PreToolUse registration, then `Grep`/`Glob` coverage for search guards)

- [00651: word roles quoted message data in bash guards](00651-word-roles-quoted-message-data-in-bash-guards/PLAN.md) - In Progress (#478 and #486: one shared word-role classifier, so text in a quoted message argument is no longer judged as a path, a move or a git sub-command; executed and file-operand words judged as before; design in DESIGN.md, phases shipped one guard at a time)

- [00653: ci batching enforcement](00653-ci-batching-enforcement/PLAN.md) - In Progress (owner request: dogfood a project handler enforcing the batched CI gate of QA.md; `ci_batching_guard` denies a per-ticket `gh pr create` while another PR's CI is busy and advises on CI-rerunning pushes; evidence in EVIDENCE.md; next: dogfood, then the promotion decision)

- [00652: hot path performance](00652-hot-path-performance/PLAN.md) - In Progress (owner request: measured per-tool-call hot path; Phase 0 done in MEASUREMENTS.md; top hot spot: two scratch handlers re-load the whole config on every Bash event, about 136 ms per Bash call; then the secret guard's content scan (N467) and the forwarder floor; permanent `scripts/perf/` tooling and a `perf_sweep` CPU budget)

- [00600: user prompt quality scan](00600-user-prompt-quality-scan/PLAN.md) - Not Started (research done; narrow GO in RESEARCH.md: one advisory handler for three deterministic facts, a gated bare approval, a pasted credential with an opt-in block, and a command a guard will refuse; no model-backed quality judge; Phase 1 measures on recorded transcripts before anything ships)

### Next (ordered; work top to bottom)

- [00663: remote delete agent routes 605](00663-remote-delete-agent-routes-605/PLAN.md) - Not Started, Medium (#605: gh api DELETE through the merged proof, a live tag as a surviving holder, branch-reject --remote-only with no pull request and with --repo for a nested clone; held for after v3.80.0; .4 reviews the plan before code; Phase 6: opt-in coordinator approval of a rhetorical removal (leaked or merged-but-blocking) and a verified human yes for #937, v3.80.8 group)

- [00671: batch proof time fair share 1039](00671-batch-proof-time-fair-share-1039/PLAN.md) - In Progress, Medium (#1039 part 2 and #806's lone time-out, for v3.80.16: branch proofs become resumable, with a verdict per branch tip and a slice per run, and a plain "not merged" is found before the budget is spent; the scratch scan joins the same design; plus the holding-area test's 900 s cap, before the cut; design note to the coordinator before code)

- [00672: guard group 1 give up denies warn](00672-guard-group-1-give-up-denies-warn/PLAN.md) - In Progress, High (v3.80.17's first guard group, #1073, #737, #1072, #1033, #1075: every give-up deny in the read guards becomes allow plus a not-judged warning that names its case; a literal protected path still denies; a red test per case first)

- [00673: token economy](00673-token-economy/PLAN.md) - Not Started, High (the daemon wastes no tokens itself and helps projects not to waste them: a command that measures what it adds, each note said once, the CLAUDE.md block within its limit; comes after branch and scratch hygiene and the plans branch; the first measurement is in the plan)

Triage GitHub #169-#173 first (issue triage, not a plan). Then these plans, in this order:

- [00664: recursive read certain roots](00664-recursive-read-certain-roots/PLAN.md) - Not Started, High (phase two, first in the next secret-guard hotfix; phase one shipped in v3.80.0 as the deny version: turn the secret guard's denies on doubt (unplaceable roots, deadline, cap, internal error, unbuilt index; Bash and the Grep tool) back into warnings per owner ruling A1, deny only a positive finding; 15 cases RR-01 to RR-12 with RR-10a-d; release note reversing v3.80.0 note 012)

- [00658: Architecture roadmap: plugins and a Rust core](00658-plugin-system-design/PLAN.md) - In Progress, Medium (the owner's single architecture roadmap, GitHub #457, folding in Plan 00659: Phase 1 measure first, Phase 2 first-party plugins on the Composer-model design (DESIGN.md v2), Phase 3 Rust pure functions that Python handlers offload to, Phase 4 a Rust core grown from the relay, Phase 5 Python leaves the core, plugins ship as Rust; awaits the owner's Q15 rulings on Tasks 2.1 and 2.5)

- [00630: coordinator-level skills, ccy-teams aware (umbrella)](00630-coordinator-level-skills-ccy-teams-aware/PLAN.md) - In Progress (owner order via the lts-infra coordinator: teamchat v2 only, per-team roles; coordinator skills, advisories and guards switch on only where a team seat says so; absent teams change nothing; roadmap over children 00631-00636; fedora-desktop vet dispositioned; open questions Q2-Q17 in DESIGN.md)

- [00632: unattended readiness, GO gate, expiring mode](00632-unattended-readiness-gate-and-expiring-mode/PLAN.md) - Not Started (child (b) of 00630: readiness command, GO gate on set-mode unattended, mode that expires; depends on 00631 and 00634; limit answering is Plan 00523)

- [00633: coordinator profile and peer-branch gate recipe](00633-coordinator-profile-and-peer-branch-gate-recipe/PLAN.md) - Not Started (child (c) of 00630: one-switch coordinator profile and a declared gate_command recorded per merged branch; depends on 00631)

- [00636: coordinator conduct advisories and board](00636-coordinator-conduct-advisories-and-board/PLAN.md) - In Progress (child (f) of 00630: B1/B4-B6 guidance and the retrospective's directives register, ask mirroring, ci-state, board, wind-down, carry-over, plus mkplan/find-plan fixes; depends on 00631)

- [00638: hooks screen install and missing binary surface](00638-hooks-screen-install-and-missing-binary-surface/PLAN.md) - Not Started (child of the 00523 line, context 00630: release deploy installs verified hooks-screen-<triple> to untracked/bin; missing binary surfaced to a person, not only decision.log)

- [00464: commit gates judge the checkout the command runs in](00464-commit-gates-judge-the-checkout-the-command-runs-in/PLAN.md) - Not Started (from 00422 N23: commit gates pick their repo from the payload `cwd`, which for a teammate is the main checkout, so a worktree commit is judged on main's staged tree — false denies, and its own content, secret terms included, never checked)

- [00465: commit gates see the index after same command staging](00465-commit-gates-see-the-index-after-same-command-staging/PLAN.md) - Not Started (from 00422 N26: gates read the index before the command runs, so `git add f && git commit` passes the secret-term scan and every other staged-content gate unexamined; starts after 00464, same gates)

- [00473: post merge handlers judge the command repository](00473-post-merge-handlers-judge-the-command-repository/PLAN.md) - Not Started (graduated from 00468 G9: `daemon_sync_after_merge` and `merge_qa_report` judge the repository the payload `cwd` names, not the one the command ran in; blocked on Plan 00464's command-directory resolver)

- [00481: release 3.67 retrospective - how #68 shipped, and the QA gaps](00481-release-3-67-retrospective-qa-gaps/PLAN.md) - Not Started (owner request: a causal account, gate by gate, of how #68 reached a release, then a realistic-command corpus gate and an evaluation-error release signal, each proven against the pre-fix tree)

- [00421: security detectors and ci enforcement](00421-security-detectors-and-ci-enforcement/PLAN.md) - Not Started (`qa.yml` runs no `scripts/qa/check_*.py` at all, so no Detector this project treats as binding has ever been enforced in CI. The single successor to 00412, carrying the four Fable rulings' unbuilt work: pin what makes a Detector binding, make the register state its own gaps, migrate the test-shaped Defences, then build the seven unwatched classes)

- [00482: handler crash containment](00482-handler-crash-containment/PLAN.md) - Not Started (owner ruling after #68: handlers must never crash; a crash gets a crash record and a bug-report request, non-safety handlers are disabled after N crashes, safety guards stay fail-closed pending the owner's decision)

- [00420: dangerous command rule modes and config migration](00420-dangerous-command-rule-modes-and-config-migration/PLAN.md) - Not Started (per-rule-ID `block`/`warn`/`off` across the dangerous-command handlers, plus the loud, migrating config upgrade that a moved key requires)

- [00582: guard rollout and transitional grandfathering](00582-guard-rollout-and-transitional-grandfathering/PLAN.md) - Not Started (owner request: one best-practice document for introducing or tightening a guard, and a shared shrink-only, deadline-bound grandfather snapshot recorded by a command, adopted first by the branch guards; past the deadline the normal deny applies)

- [00585: repository facts service](00585-repository-facts-service/PLAN.md) - Not Started (owner ruling: one rich, automatically refreshed cache of GitHub repository facts — visibility, native drafts, default branch, branch protection, the account's permission — with per-fact age and an `unknown` state, never hand-kept config; per-clone and untracked, not the Plan 00564 meta ref; Plan 00584 and `issue-validity` consume it)

- [00584: pull requests start as drafts](00584-pull-requests-start-as-drafts/PLAN.md) - Not Started (owner request: every PR is created with a `[DRAFT]` title prefix everywhere, plus `--draft` where GitHub offers native drafts; leaving draft removes the prefix in the same step, `gh pr ready --undo` re-adds it; the release flows comply)

- [00448: plan completion gate has no commit time backstop](00448-plan-completion-gate-has-no-commit-time-backstop/PLAN.md) - Not Started (the Complete-flip gate keys on Write/Edit only, so a `PLAN.md` written through Bash escapes it — as Plan 00437 did)

- [00410: gitignore swallows deployed assets](00410-gitignore-swallows-deployed-assets/PLAN.md) - Not Started (an unanchored `hooks-daemon/` ignore pattern matches at every depth, so it hides the deployed `.claude/skills/hooks-daemon/` tree as well as the intended clone; this repo is already anchored, but nothing DETECTS the mistake, and an ignored file cannot drift visibly. Owner-reported from a client project)

- [00469: qa packages import plan qa from shared layers](00469-qa-packages-import-plan-qa-from-shared-layers/PLAN.md) - Not Started (graduated from 00422 N14: the last two declared `utils`/`docs_qa` → `plan_qa` import edges; the status-line grammar and the tier constants move into shared `utils` modules so `_KNOWN_EDGES` empties. Starts after the 00466 goal-flip branch merges)

- [00485: split subagent full qa blocker](00485-split-subagent-full-qa-blocker/PLAN.md) - Not Started (owner-delegated Fable ruling on 00466 N96: pure-refactor split of the 5,300-line handler along its class seams; starts only once no open branch touches the file)

### Blocked on the owner

- [00578: local settings files untracked and guarded](00578-local-settings-files-untracked-and-guarded/PLAN.md) - Blocked on the owner (GitHub #189, parked: this repository tracks `.claude/settings.local.json` by Plan 00468's design, and nothing ignores or guards it or `CLAUDE.local.md` in clients; Q1-Q4 decide untracking, client `.gitignore` entries and a new staging guard) **Blocked on: the owner must answer Q1-Q4 (untracking, client `.gitignore` entries, a new staging guard).**

- [00568: admin merge bypass guard](00568-admin-merge-bypass-guard/PLAN.md) - Not Started (GitHub #160, parked on owner questions: a configurable Bash handler denying `gh pr merge --admin`, the REST merge endpoint and the `mergePullRequest` mutation, so an admin token cannot merge past branch protection) **Blocked on: owner questions on the configurable admin-merge deny.**

- [00559: daemon clone follows expected version after pull](00559-daemon-clone-follows-expected-version-after-pull/PLAN.md) - Not Started (#148, parked `agent-needs-human`: a pull that moves `expected_version` should re-provision from a trigger outside the stale daemon; owner to choose the trigger, the retry rule and whether to add a scheduled check) **Blocked on: the owner must choose the re-provision trigger, the retry rule and whether to add a scheduled check.**

- [00550: per command bash task budget](00550-per-command-bash-task-budget/PLAN.md) - Not Started, BLOCKED ON THE OWNER (from issue #137: a `CLAUDE_CODE_SHELL_PREFIX` wrapper giving each Bash tool call its own task budget so one runaway fork chain cannot kill the session; it wraps every Bash call and hook, so shipping it and its default are owner decisions) **Blocked on: the owner must decide whether to ship the `CLAUDE_CODE_SHELL_PREFIX` wrapper and its default.**

- [00526: supervisor plugin relay result](00526-supervisor-plugin-relay-result/PLAN.md) - Not Started (#119, agent-needs-human: a plugin API 1.1 `Relay` result types external message text into the session; a new prompt-injection surface, so build or not is the owner's call) **Blocked on: the owner must decide whether to build a new prompt-injection surface (the `Relay` result).**

- [00519: minimum tool versions and relative worktrees](00519-minimum-tool-versions-and-relative-worktrees/PLAN.md) - Blocked on owner input (#110: relative worktrees need git 2.48, and this container runs 2.39.5; Phase 1, the declared minimum-version check, is not blocked) **Blocked on: the owner must decide on the git 2.48 requirement for relative worktrees (this container runs 2.39.5).**

- [00642: auto redactor and history scrub](00642-auto-redactor-and-history-scrub/PLAN.md) - Blocked on the owner, High (owner request after a private name reached a public repo: `hooks-daemon redact` tip sweep, a human-run `history-scrub`, auto-redact on deny, and closing the route the leak took; takes over 00516's journal redaction and #108) **Blocked on: the owner must answer Q1-Q7, including how item (1) squares with Plan 00514's no-recoverable-redaction ruling.**

- [00643: release seat starts /release without a human typing it](00643-coordinator-relayed-human-release-approval/PLAN.md) - In Progress, High (the release seat starts minor and patch releases through the unchanged `/release` flow, major stays human-only; ships disabled, local hooks are the whole boundary; design revision 6, Task 1.1d only open: owner ruling Q7 cancelled the agent route, a human release-authorise is enough; urgent releases tracked in GitHub #585)

- [00515: per host handler overrides](00515-per-host-handler-overrides/PLAN.md) - Not Started, Medium (#93; awaiting owner decisions: per-host or per-role `handlers:` overlays in Plan 00479's top-level `hosts:` block, including whether an overlay may disable a guard) **Blocked on: the owner must decide whether a per-host overlay may disable a guard.**

- [00513: per model effort coverage check](00513-per-model-effort-coverage-check/PLAN.md) - Not Started, Medium (#87; awaiting owner decisions: a presence-only check naming every effort-capable model with no `modelSettings` level, which needs a maintained table of model IDs; the false OK text is ledger 00474 N439) **Blocked on: the owner must decide on the maintained model-ID table for the coverage check.**

- [00501: session modes](00501-session-modes/PLAN.md) - Blocked on the owner, Medium (#91; per-session modes: focus, BLOCKED, usage-paused; guards never gated) **Blocked on: Task 7.2 needs an owner-driven live acceptance session.**

- [00484: DBF adoption and toolchain conformance](00484-dbf-adoption-and-toolchain-conformance/PLAN.md) - Blocked on the owner ([owner questions](00474-niggles-ledger-seventeen/OWNER-QUESTIONS-261011.md)) (owner ruling: fully adopt Defence Before Fix and link it, #65 and #67; assess the daemon as a DBF toolchain against TOOLING-SPEC and let DBF tools enumerate its defences) **Blocked on: the owner questions in Plan 00474's OWNER-QUESTIONS file.**

- [00474: niggles ledger seventeen](00474-niggles-ledger-seventeen/PLAN.md) - Blocked on the owner ([owner questions](00474-niggles-ledger-seventeen/OWNER-QUESTIONS-261011.md)), the OPEN ledger for new niggles (00466 reached its PLAN.md size limit with N261; numbering continues, opening with N262: the release procedure has no check that the notes fit a GitHub release body) **Blocked on: the owner questions in its OWNER-QUESTIONS file.**

- [00470: persistent session optimisation](00470-persistent-session-optimisation/PLAN.md) - Blocked on the owner ([owner questions](00474-niggles-ledger-seventeen/OWNER-QUESTIONS-261011.md)) (owner request: the always-on server session is the dogfood; cron refresh, usage-limit and restart recovery, a timed stand-in for a human block, and a measured orchestrator-model choice) **Blocked on: the owner questions in Plan 00474's OWNER-QUESTIONS file.**

- [00467: recommend the defence before fix plugin to client projects](00467-recommend-the-defence-before-fix-plugin-to-client-projects/PLAN.md) - Blocked (owner request: dogfood the DBF plugin, then recommend it to clients. Phase 1 is done, with shortfalls filed upstream as #4-#6 and recommendation no-go for now. Waiting on the owner's go/no-go, and on one logged-in auto-trigger probe) **Blocked on: the owner's go/no-go on recommending the DBF plugin, plus one logged-in auto-trigger probe.**

- [00452: prompt cache observability and invalidation protection](00452-prompt-cache-observability-and-invalidation-protection/PLAN.md) - Blocked on owner input (status segment shipped as main, sub and token-weighted total; what remains needs `/usage` run in-session and a gap profile from a human-paced project, Task 2.4) **Blocked on: a human running `/usage` in-session and a gap profile from a human-paced project (Task 2.4).**

- [00447: magic constant advisory policy](00447-magic-constant-advisory-policy/PLAN.md) - Not Started, BLOCKED ON THE OWNER (from issue #49: the reported constant is verified real and is a GrowthBook experiment gate on the bash-first injection, one of 642 `CLAUDE_CODE_*` tokens in the build — so whether the daemon should advise on cohort-assigned experiment flags at all is a policy question, and it subsumes 00428's blocker) **Blocked on: the owner's policy call.**

- [00399: supervisor does not see tab completed slash commands](00399-supervisor-does-not-see-tab-completed-slash-commands/PLAN.md) - Blocked (ruled option 2 shipped: the supervisor reads a Tab-completed `/compact` from the daemon's `PreCompact` record, which now carries its origin. Only Task 2.1 remains, and it needs a human: typing `/comp`, Tab, Enter in the real tmux-wrapped session to show whether tmux changes the byte stream) **Blocked on: a human running Task 2.1.**

- [00453: supervisor modal overlay](00453-supervisor-modal-overlay/PLAN.md) - Not Started (the status-line banner from Plan 00173/00318 is a one-line TTL notification and structurally cannot hold history; this adds a hotkey-summoned inspection surface costing no model turn, no transcript entry and no status-line space — gated on the owner choosing a hotkey, F12 and F3 already rejected) **Blocked on: the owner must choose a hotkey (F12 and F3 already rejected).**

### Later

- [00629: recovery copy advisory reject route](00629-recovery-copy-advisory-reject-route/PLAN.md) - Not Started (follow-up of 00620 Task 3.1, RULINGS Q6: `recovery_copy_advisory` stops advising `refs/archive/<name>` and says no recovery copy is kept: complete and merge, or the three-vote route of 00637 Phase 4; revised v2 after the owner's no-bundle ruling; advice and docs only, no guard change)

- [00129: Wire llm-friendly-qa-wrappers in as a Major Dependency](00129-llm-qa-wrappers-integration/PLAN.md) - Not Started

  - GitHub Issue [#33](https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/issues/33)
  - Adopt [`edmondscommerce/llm-friendly-qa-wrappers`](https://github.com/edmondscommerce/llm-friendly-qa-wrappers) (terse-terminal + JSON-to-tempfile wrappers around ESLint/PHPStan/Ruff/etc.) as a major …
  - Single schema-validated `raw command → wrapper invocation` SSOT via Strategy + Registry (no hardcoded if/elif)
  - Secondary strand: global `--json` mode on [`lts/php-qa-ci`](https://github.com/LongTermSupport/php-qa-ci) (`bin/qa` Bash pipeline) so the whole PHP pipeline emits one machine-readable result, vs. wrapping each PHP tool individually
  - Reference repos cloned to `untracked/repos/`; wrapper repo audit captured in `AUDIT-llm-friendly-qa-wrappers.md`; adoption gated on the audit verdict

- [00204: security_antipattern — the three data-flow categories](00204-security-antipattern-dataflow-categories/PLAN.md) - Not Started (v3.52.0 corrected guidance that claimed SQL injection, weak cryptography and path traversal were blocked when no strategy implements any of them; this decides whether construct-level regexes can carry signal for them without the false-positive rate that gets a handler disabled.)

- [00264: cap the size of a GitHub issue/PR comment](00264-github-comment-size-cap/PLAN.md) - Not Started (field report: agent sessions flooded two issues with 44,467- and 22,398-character comments until neither ticket's state was findable by the humans reading it; a PreToolUse cap on `gh` comment bodies steering the content into `JOURNAL/`, plus seven open questions the report's proposed design asserts rather than settles)

- [00280: workflow agent model cap in standing authorisation](00280-workflow-agent-model-cap-authorisation/PLAN.md) - Not Started (extend the built-in `workflow-orchestration` standing authorisation with a configurable model cap for workflow/sub-agents — default: Sonnet encouraged, Opus as required, Fable banned)

- [00344: stop hook deny rate classification](00344-stop-hook-deny-rate-classification/PLAN.md) - Not Started (Plan 00337 Task 5.0 shipped the instrumentation but the classification needs telemetry across many sessions — 49 instrumented rows exist and 48 are acceptance probes, because a real Stop event fires roughly once per session)

- [00391: plan close requires proven definition of done](00391-plan-close-requires-proven-definition-of-done/PLAN.md) - Not Started (a project declares its DoD in config; the close is denied until each item is CHECKED or attested with evidence in the plan's JOURNAL/, and a three-way policy — human_gate, encourage, neutral — subsumes Plan 00367's boolean. `encourage` is the direction that would have caught 00386/00389 sitting finished-but-open)

- [00396: detect a plan written without reading its domain docs](00396-detect-a-plan-written-without-reading-its-domain-docs/PLAN.md) - Not Started (a plan was filed about deployment by a session that had read none of the deployment docs; the signature is mechanical — a PLAN.md filled about domain X with zero reads of X's owning docs — and `write_clobber_guard` already tracks per-session reads. Advisory, inert until a project declares a topic map)

- [00489: supervisor in-container restart primitive](00489-supervisor-in-container-restart-primitive/PLAN.md) - Not Started (owner decision D2 in Plan 00487, #71: 00487's Tasks 1.4 and 1.5, the in-container `Restart` and the host-half `before_spawn` that the fedora-desktop 00146 credential switch needs)

- [00491: code quality and architecture review](00491-code-quality-and-architecture-review/PLAN.md) - Not Started (owner ruling B5: a read-only review of module size, DRY, architecture and code quality, then owner-chosen refactoring; N314 folds in)

- [00496: upstream feature requests and issue kinds](00496-upstream-feature-requests-and-issue-kinds/PLAN.md) - Not Started (owner request: a formal process for project agents to file feature requests and other non-defect issues, mirroring the defect generator, guard and forms; security reports routed privately)

- [00497: hooks daemon mod](00497-hooks-daemon-mod/PLAN.md) - Not Started (owner-approved build from Plan 00494: daemon mod awareness with an exceptionally loud warning, a human task and question queue, one mod deployed by install and upgrade, suggested prompts, SessionStart messages, then session resilience)

- [00502: merge requires approval](00502-merge-requires-approval/PLAN.md) - Not Started (owner rulings: the merge gate becomes "merge requires APPROVAL" with a configurable human or agent approver, default a clean sub-agent at minimum model `opus` or a named project review sub-agent; the core design is a daemon-written, tip-bound approval record the merging agent cannot forge, plus migration from the old human-approval boolean)

- [00524: foreground blocking wait goes to the background](00524-foreground-blocking-wait-goes-to-the-background/PLAN.md) - Not Started (#117, agent-needs-human: deny or advise a foreground wait-only Bash call; the existing liveness-loop fix text recommends one)

- [00530: subagent tier enforcement follow up](00530-subagent-tier-enforcement-follow-up/PLAN.md) - Not Started (opened by the Plan 00472 build per its Fable rulings' section 3: confirm the Workflow advisor against a real payload, then decide the Workflow deny mode, `require_explicit` and the `CLAUDE_CODE_SUBAGENT_MODEL` flip from measured evidence)

- [00534: overload shedding and lint backoff](00534-overload-shedding-and-lint-backoff/PLAN.md) - Not Started (#124 follow-up from the owner's overload discussion: wait, then shed expensive non-safety work and never the guards; a consecutive-timeout lint backoff; linter timeouts that fit the chain budget; an honest "host overloaded: pause" deny)

- [00535: upgrade handover without live daemon rebuild](00535-upgrade-handover-without-live-daemon-rebuild/PLAN.md) - Not Started (#124 follow-up: an upgrade never rebuilds the venv or checks out source under a daemon still serving sessions)

- [00536: persistent daemon saturation log](00536-persistent-daemon-saturation-log/PLAN.md) - Not Started (#124 follow-up: a bounded journal of saturation episodes, straggler restarts and forced stops that survives a daemon restart, with a verb to print it)

- [00538: supervisor auto refocus and focus signal](00538-supervisor-auto-refocus-and-focus-signal/PLAN.md) - Not Started (#125 follow-up: a spike for a non-screen focus signal; auto-refocus and the mods route are owner decisions)

- [00548: python entry point shebang detector](00548-python-entry-point-shebang-detector/PLAN.md) - Not Started (follow-up to 00546 Q2: a detector for client-run Python entry points that do 3.11-only work before any floor guard; probe results recorded as a known gap)

- [00564: remote meta ref allocator](00564-remote-meta-ref-allocator/PLAN.md) - Not Started (owner proposal, not for the next release: plan numbers allocated by compare-and-swap on a remote metadata ref, `refs/hooks-daemon/meta`, with an offline fallback to Plan 00562's scan and a recovery step)

- [00574: plan decisions log document](00574-plan-decisions-log-document/PLAN.md) - Not Started (owner request, for later: a per-plan `PLAN-DECISIONS.md`, pre-created by mkplan, as an unbounded, parseable decision log keyed by task id, so PLAN.md stays the front page of tasks and progress and JOURNAL/ stays ad hoc; adversarial review in progress)

- [00575: release validated handler catalogue](00575-release-validated-handler-catalogue/PLAN.md) - Not Started (owner request, post-release: one generated catalogue of every handler with source and test links, validated by a CI test and a RELEASING.md gate)

### Dormant

- [00085: Reminder Pseudo-Event System with Adaptive Triggers](00085-reminder-pseudo-event-system/PLAN.md) - Dormant (8-phase build deferred to a future release window)

  - 8 phases — AdaptiveTrigger, config parsing, dispatcher, WorkflowReminderSetup, handler, constants/registration, config, verification
  - Dependency chain resolved: 00077 (Already Shipped) and 00081 (Superseded by 00082) both closed in Plan 00107 Wave 3

- [00100 (v3): Venv SSOT Consolidation](00100-venv-ssot-consolidation/PLAN.md) - Dormant (residue scope awaits scheduling)

  - Phases 0–3.9 **shipped** in v3.9.0 / v3.10.0 / v3.11.0 (canonical SSOT resolver, `.daemon-metadata.json` writers, dead-code removal, path slug, eager upgrade cleanup, H-1 gate coverage)
  - **Residue deferred from v3.12.0** (Plan 00107 Wave 4): Phase 4 (flock concurrency), Phase 5 (parameterised upgrade-cycle test), Phase 6 (docs) … Phase 3.5.2–3.5.7 (bootstrap-fallback wiring) is carried by [Plan 00456](Completed/00456-missing-venv-self-heals-and-repair-runs-without-one/PLAN.md), no longer residue here
  - Phases 1–4 complete (`bash <path>` invocation, auto-migration, self-heal, filemode checker)
  - **Task 5.3 pending**: acceptance gate at v3.12.0 release time (folded into meta plan 00107 Wave 6 `/release` execution)

- [00144: Plan QA System — Real-Time Plan Validation & Drift Enforcement](00144-plan-qa-system/PLAN.md) - Dormant (all six phases shipped in v3.32.0; blocked only on a human go/no-go to ratchet `commit_gate_mode` from `warn` to `block`)

  - Pure `plan_qa` core (PlanTree/PlanDoc/ReadmeIndex parsers + declarative check registry) consumed by three surfaces: edit-time PreToolUse lint, `git commit` cross-file gate (warn→block ratchet), and …
  - Enforces status-header integrity, index-at-birth, terminal-state atomicity (`git mv` + README row + stats in one commit), number-collision defence, and required archive dirs (`Completed/`/`Cancelled/`, configurable)
  - Config under `plan_workflow.qa`; grandfathering for legacy plans; spec provenance: `untracked/hooks-daemon-plan-verify-qa.md` (31-sin audit catalogue)

- [00158: Agent Thread Navigation & Status Line](00158-agent-thread-navigation-statusline/PLAN.md) - Dormant (Phase 1 research/dogfood complete; Phases 2–4 waited on Plan 00174's `subagentStatusLine` rendering design, which is now Superseded — the dependency needs re-deciding, not merely re-pointing, since 00175 concluded the artefact store should not be built)

  - Documents the dogfood-verified Claude Code contract for the main `statusLine` and the newer `subagentStatusLine` surfaces; root-causes the "no status line / whose data?" symptoms under Agent View (arrow-key thread navigation)
  - Scopes daemon support for `subagentStatusLine` (per-thread agent-panel rows) plus a `statusLine` `refreshInterval` so the bar stays live while background agents run
  - Confirmed live: main bar payload carries NO agent-thread identity (always renders main session); we wire only `statusLine` today

- [00160: Supervisor Foreground Identity & Dead-File Reaping](00160-supervisor-foreground-identity-and-reaping/PLAN.md) - Dormant (00135 follow-up: reap dead sidecars/signals + bind the supervisor to the foreground session; remaining verification needs a live 2-thread Agent-View session that cannot be forced from inside a supervised one)

- [00163: Plan Journalling — first-class per-plan JOURNAL/ support](00163-plan-journalling/PLAN.md) - Dormant (Phases 1–2 shipped in v3.40.0; Task 3.2 is the sole open item)

  - Every plan folder gains a `JOURNAL/` of per-day append-only files `NNNNN-Journal-YY-MM-DD.md` — the linear activity log (findings, decisions, dead-ends, hand-offs) complementary to PLAN.md, with a fixed entry grammar (`## HH:MM · category · REF`)
  - First-class via the existing plan_qa surfaces (no new handler): six advise-first checks (`journal-dayfile-naming`, `journal-append-only`, `journal-folder-present`, `journal-freshness`, plus deferred …
  - Dogfood in this repo first (Plan 00163 journals itself), then client rollout with a copyable `CLAUDE/PlanJournalling.md` reference doc; `## Notes & Updates` subsumed into JOURNAL with a curated `## Delivery & Milestones` stub kept in PLAN.md

- [00170: Universal Hook Coverage + Hook-Support Enforcement](00170-universal-hook-coverage-and-enforcement/PLAN.md) - Dormant (fundamental: intercepting hook events is the daemon's raison d'être, yet only **10 of the 30** documented Claude Code hook events are wired — 20 are silently unwired, so a client project cannot even …)

- [00175: statusline refreshInterval first-class default + startup validation](00175-statusline-refresh-interval-first-class/PLAN.md) - Dormant, part-shipped (root-caused the Ctrl+Z notice lag to `statusLine.refreshInterval: 10` — Claude Code re-runs the status command only on events (Ctrl+Z is not one) plus this optional timer whose minimum is 1s, so an …)

- [00266: AI-assisted handler decisions](00266-ai-assisted-handler-decisions/PLAN.md) - Dormant (native `prompt`/`agent` hooks measured live: they work, fail CLOSED, cost ~1.2s vs the daemon's ~51ms, and cannot override a daemon deny; dynamic prompting via `tool_use_id` is the leading architecture; parked as reference until a revival condition fires)

## Completed Plans

- [00669: rebuilt merge proof 806](Completed/00669-rebuilt-merge-proof-806/PLAN.md) - Complete at the merge into `release/3.80.14` (`2df6602c2`), shipped in v3.80.14, + the archiving commit (GitHub #806, open: a branch whose only commits off the default are clean merges of parents the default holds is proven without the patch search; the client re-run on v3.80.14 proved 17 of 20, the rest filed as #1038, fixed for v3.80.15, and #1039, part 2 for v3.80.16)

- [00667: branch reject prompt earlier reviews once](Completed/00667-branch-reject-prompt-earlier-reviews-once/PLAN.md) - Complete at the merge of PR 915 (`4dd6dce26`) + the archiving commit (GitHub #880, open until the v3.80.7 re-run: the defender prompt names each earlier keep review once and quotes each distinct reason once, bounded at 4000 characters, with unquoted reasons standing; release note 008)

- [00666: branch finished proof shared](Completed/00666-branch-finished-proof-shared/PLAN.md) - Complete at the merge of PR 894 (`f745bd399`) + the archiving commit (GitHub #802, #812, #224, open until the v3.80.7 re-run: preflight, worktree-reap, delete-branch and the branch-reject list give one verdict, merged / held elsewhere / remaining, with empty-tree commits dropped first; young empty branches and reflog-only work stay held; release note 007)

- [00662: v3.80.0 release, Sunday checklist](Completed/00662-v3800-release-sunday-checklist/PLAN.md) - Complete at tag `v3.80.0` + the archiving commit (every post-release unit A to E and the Plan 00663 ref are ancestors of the default branch; the `refs/backup/*` refs stay by the coordinator's ruling, holding nothing unmerged; closing #677, #614, #608 and #679 is handed to the release seat after the v3.80.10 batch merges)

- [00661: worktree seed from origin](Completed/00661-worktree-seed-from-origin/PLAN.md) - Complete at the merge of PR 664 + the archiving commit (GitHub #655: a new worktree branch starts at freshly fetched `<remote>/<default>`, falling back to the last-fetched tracking ref, or local HEAD with none, with a warning; `seed_from: head` keeps the old behaviour; release note 010, shipping in v3.80.0)

- [00660: the daemon never commits CLAUDE.md](Completed/00660-claude-md-never-auto-commit/PLAN.md) - Complete at the merge of PR 665 (`b1980e792`) + the archiving commit (GitHub #648, closed: a restart's regenerated block is written uncommitted or reported stale, never auto-committed; single-branch repos still refreshed; `branches.home_commit` deprecated; live check: the main checkout's daemon restarted on main and made no commit; release note 007; follow-up question N964)

- [00659: evidence based rust roadmap](Completed/00659-evidence-based-rust-roadmap/PLAN.md) - Superseded by [00658](00658-plugin-system-design/PLAN.md), the architecture roadmap, which folds it in as Phase 1 (measure) and Phases 3 to 5 (Rust); GitHub #457 and the owner's Q16 ruling; its MEASUREMENTS.md and evidence/ stay in this folder (the forwarder costs about 15 ms per tool call; the secret-file content scan dominates large Writes)

- [00657: scratch and worktree size gate](Completed/00657-scratch-and-worktree-size-gate/PLAN.md) - Complete at merges of PR 642 (`caeba9e0a`) and 647 (`ad433acb4`) + the archiving commit (GitHub #632: due scratch is deleted outright, never archived; a merged worktree's untracked leftovers go with it in worktree-reap and branch-sweep; scratch-reference docs QA check; purge-archives; release note 005)

- [00655: merge commit only landings](Completed/00655-merge-commit-only-landings/PLAN.md) - Complete at merges of PR 633 (`e855dcd9b`), 634 (`a24c93147`), 635 (`bfacf971f`) and 636 (`7eff0f24a`) + the archiving commit (GitHub #629: guards block squash, ff-only and cherry-pick landings, non-merge pushes and re-landed topics)

- [00654: single branch repo mode](Completed/00654-single-branch-repo-mode/PLAN.md) - Complete at the merge of PR 659 (`c680f882f`) + the archiving commit (GitHub #616, closed: `branches.mode: single-branch` lets commit-to-main repositories push to the default branch with no cite, refuses named branches, and keeps daemon-made sub-agent worktree branches TTL-bound and landed by a true merge; live run in a client install; release note 008; follow-ups N963, N964)

- [00648: daemon memory trim](Completed/00648-daemon-memory-trim/PLAN.md) - Complete at merges of PR 427-429, 431, 433-435, 438, 440-442 and 445 + the archiving commit (GitHub #401: measured, then trimmed transcript reads, caches, the git scan and three whole-tree jobs, plus a recycling RSS ceiling; live daemon 371 MiB at 14 minutes before, 139 MiB after)

- [00647: start never kills a healthy daemon](Completed/00647-start-never-kills-a-healthy-daemon/PLAN.md) - Complete at merge `b0ed9c487` (PR 390) + the archiving commit (GitHub #382, closed: `start` reuses a live daemon of this project found through the discovery file instead of enforcing over it, and an env override that cannot be the current uid's is ignored with a loud warning; reproduction checked live after merge; release note 165)

- [00646: worktree hygiene and cross project introspection](Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md) - Complete at `23645e8c2` (PR 371) + the archiving commit (N805: worktrees judged from the side their path resolves on, so no wrong-side prune; one keep/remove/human verdict, removal by a re-read proof; a read-only `project-census`; follow-up N838)

- [00645: config never ahead of expected version](Completed/00645-config-never-ahead-of-expected-version/PLAN.md) - Complete at `28ffbd32c` on `release/3.86.0`, shipped in v3.86.0, + the archiving commit (00474 N798: a config surface per release from that release's own models, a commit gate that denies keys the pinned release does not start with, pin-aware advice, `config-pin-check`, and an upgrade that never leaves the config ahead of the pin)

- [00644: claude md compact rule list](Completed/00644-claude-md-compact-rule-list/PLAN.md) - Complete at merges of PR 319, 322 and 333 (`16bd56b4d`) + the archiving commit (the injected CLAUDE.md block is tiered, with a token budget and per-rule block-report; release notes 135, 136, 139; owner questions Q4 and Q5 left as journalled follow-ups)

- [00641: release candidate branch lifecycle after release](Completed/00641-release-candidate-branch-lifecycle-after-release/PLAN.md) - Complete at merge `1d6acd844` (PR 261) + the archiving commit (a keep fetched by `branch-sweep` now lifts the stale mark that `branch-preflight` and the creation guard read, so the two agree; RELEASING.md Step 15.2 retires the released RC; release note 109)

- [00640: branch stop guard unpushable branch exit](Completed/00640-branch-stop-guard-unpushable-branch-exit/PLAN.md) - Complete at merge `cf2fdb17a` (PR 255) + the archiving commit (a park follows its branch while the parked commit is an ancestor of the tip, bounded by `max_age_days`; an unpushed-only branch is no longer called abandoned; release note 107)

- [00639: stand-in no-op declines flood the journal](Completed/00639-stand-in-no-op-declines-flood-the-journal/PLAN.md) - Complete at merge `71093289` (PR 267) + the archiving commit (an unchanged repeat stand-in decline is not journalled, and a repeated `[awaiting-human]` stop with no human between schedules its stand-in at twice the gap since the last stop, capped at 23h; release note 110)

- [00637: coordinator no-value remote branch retire](Completed/00637-coordinator-no-value-remote-branch-retire/PLAN.md) - Complete + the archiving commit (child (g) of 00630: removal of an unmerged branch on any seat by three votes, no recovery bundles, time-boxed parking, BLOCKED state, KEEP with cited completion work; release notes in the holding area `CLAUDE/UPGRADES/UNRELEASED`; the live acceptance runs of Tasks 4.5-4.8 are pending a live session after release)

- [00631: teamchat role probe core](Completed/00631-teamchat-role-probe-core/PLAN.md) - Complete at merges `f3b2f74d8` (PR 222) + `94fe5584e` (PR 237) + the archiving commit (child (a) of 00630: per-team role and duty from `teamchat whoami --json`, the role gate and the `team-seat` command; the daemon-side proof is niggle N929; release note 086)

- [00620: agent no value branch removal verdict](Completed/00620-agent-no-value-branch-removal-verdict/PLAN.md) - Complete at merge `69e375788` + `662750cf4` + the archiving commit (owner proposal: an Opus sub-agent verdict, bound to the tip, plus a recovery bundle the guard verifies, lets an agent remove unproven work; local delete only; reviews of 8260463ff/09e744603 signed off, main CI green at `61a916143`; release note 014; follow-up Plan 00629, niggle N688)

- [00635: host-seat lane guard](Completed/00635-host-seat-lane-guard/PLAN.md) - Complete at the archiving commit (owner ruling Q7: `host_seat_lane_guard` stays advise-only for good; release note 091 already in the holding area `CLAUDE/UPGRADES/UNRELEASED`)

- [00634: HUMAN-approval check with a cited questions id](Completed/00634-human-approval-check-cited-questions-id/PLAN.md) - Complete at the archiving commit (owner ruling Q7: the proposed defaults are final, only coordinator seats armed; release notes 087 and 103 and config-changes v3.77.0 already in the holding area `CLAUDE/UPGRADES/UNRELEASED`)

- [00628: daemon socket path too long from init sh](Completed/00628-daemon-socket-path-too-long-from-init-sh/PLAN.md) - Complete at merge `2628d4965`, shipped in v3.76.0 (live defect: a long project path denied every tool call because init.sh forced an over-limit socket path; one path-fitting function now decides every socket and PID path, the discovery file is written after bind, the short fallback root is private; release note 006; follow-up N681)

- [00626: remote delete proof cherry route and remote default ref](Completed/00626-remote-delete-proof-cherry-route-and-remote-default-ref/PLAN.md) - Complete at merge `201a17fae` + the archiving commit (client report: interleaved cherry-picks now prove a branch merged, and a remote delete is proven against the remote default's live tip only, never the local default or a cached positive; security review passed; release note 003; follow-up N674)

- [00625: automatic upgrade standing approval and upgrade lock](Completed/00625-automatic-upgrade-standing-approval-and-upgrade-lock/PLAN.md) - Complete (descoped) at merge `900cd4604` (PR 309) + the archiving commit (shared upgrade lock in `upgrade.sh` and `provision.sh`, `daemon-auto-upgrade` shipped off, signature gates off; Phase 9, 10.x, canary and rollout moved to GitHub #586; release note 138)

- [00624: branch park marker unsigned and reads unmerged](Completed/00624-branch-park-marker-unsigned-and-reads-unmerged/PLAN.md) - Complete at the archiving commit (GitHub #210 and #211, closed: both already fixed in v3.75.0, #210 by `d2e73d0e9` and #211 by Plans 00594 and 00622, confirmed by Phase 1 repro; the ref-based park design is not adopted and not built, kept as a record; docs only, no release note)

- [00622: remote delete proof ignores empty and park marker commits](Completed/00622-remote-delete-proof-ignores-empty-and-park-marker-commits/PLAN.md) - Complete at merge `eba1de61f` + the archiving commit (empty commits over merged work no longer block a branch delete; reviews rounds 1 and 2 fixed, round 3 ledgered N665, N666; release note 002)

- [00621: actions qa ci advisory and workflow lint on edit](Completed/00621-actions-qa-ci-advisory-and-workflow-lint-on-edit/PLAN.md) - Complete at merge `4f97728de` + the archiving commit, shipping in v3.76.0 (a `.github/workflows/` file is run through the optional `actions-qa` linter on edit and at commit, and a session-start advisory suggests the linter; release note 013 and a truth-change entry recorded)

- [00619: branch pool graduated warnings](Completed/00619-branch-pool-graduated-warnings/PLAN.md) - Complete at merge `1dc7ca3e0` + the archiving commit (each branch pool warns at 60, 80 and 90 percent of the point where creation is refused; the 90 percent warning shows on every tool call and prompt until usage drops; session start and the stop report share the ladder; the block and every guard decision are unchanged; release note 001)

  Older completed plans (below the retention window of the 30 highest-numbered) are archived verbatim in [Completed/README.md](Completed/README.md).

## Blocked / On Hold Plans

- [00479: subscription usage monitor and ceiling](00479-subscription-usage-monitor-and-ceiling/PLAN.md) - Blocked on an external event (every task done; the cron swap and the lift at the resume time are observable only when the always-on datacentre session, host alias `github-softwaredev-lifecycle-unattended`, reaches 80% of a usage window)
- [00616: secret guard regex token in interpreter code](00616-secret-guard-regex-token-in-interpreter-code/PLAN.md) - Blocked on the owner (#205, N626: should a glob-shaped token in interpreter code, such as the regex `.*?\n`, be judged against the protected-file index? Options A/B/C in PLAN.md)

(00032, 00034 and 00035 were held on an upstream delegate-mode fix; the mode no longer exists, so they are cancelled below.)

## Cancelled Plans

- [00516: journal in place redaction](Cancelled/00516-journal-in-place-redaction/PLAN.md) - Superseded by [00642](00642-auto-redactor-and-history-scrub/PLAN.md), which folds it in as Phase 3 and carries its owner questions as Q5-Q7; never started, so no work is lost

- [00135: Event-Driven `send-keys` Injection](Cancelled/00135-event-driven-send-keys-injection/PLAN.md) - Superseded by the ccy supervisor workstream (Plans 00147 to 00339): Decision G's ARCH-B PTY supervisor shipped under its own plan numbers, so this folder is the design record and the ARCH-A revival note

- [00032: Sub-Agent Orchestration for Context Preservation](Cancelled/00032-subagent-orchestration-context-preservation/PLAN.md) - Cancelled, won't do (held for a fix to Claude Code's delegate-mode cascade; on 2.1.263 there is no delegate mode, teammates inheriting the lead's mode is documented behaviour, and the four tracked issues were auto-closed unfixed)

- [00034: Model-Aware Agent Team Advisor](Cancelled/00034-model-aware-agent-team-advisor/PLAN.md) - Cancelled, won't do (depended on 00032)

- [00035: StatusLine Data Cache + Model-Aware Advisor](Cancelled/00035-statusline-data-cache-model-advisor/PLAN.md) - Cancelled, won't do (depended on 00032)

- [00108: Nuanced AskUserQuestion Blocker](Cancelled/00108-question-blocker-nuanced/PLAN.md) - Superseded by Plan 00117, which shipped this exact design in v3.14.0 (`ASKING BECAUSE:` prefix, strict/advisory modes, guidance, rule id); the status header had simply never moved

- [00131: Block Untracked Claude Memory + Tracked-Docs Progressive Disclosure](Cancelled/00131-disable-auto-memory-tracked-docs-system/PLAN.md) - Cancelled, won't do the residue (Phases 1–5 shipped in v3.23.0 and Plan 00284 delivered the dogfood migration; the last item, a scaffolding skill held "until a client asks", is declined)

- [00174: Status-Line Artefact + Per-Segment Cadence Redesign](Cancelled/00174-status-line-artefact-cadence-redesign/PLAN.md) - Superseded by Plan 00175, which concluded the artefact store is unnecessary because Claude Code's 1s refresh floor caps any benefit a cheaper render could unlock

- [00199: planlib — plan-orchestrator tooling in the daemon](Cancelled/00199-hooks-daemon-plan-lib/PLAN.md) - Superseded

  - Superseded by [00213](Completed/00213-planlib-plan-folder-orchestrator-tooling/PLAN.md), which targets the SAME upstream proposal and is the plan being executed. Both were authored independently five days apart and neither referenced the other; 00213 additionally tracks the proposal under version control (`PROPOSAL.md`) rather than pointing at `untracked/`. 00199 was never started, so no work is lost.

  - Preserved for `PROPOSAL-ASSESSMENT.md`, whose integration analysis 00213's owner reviewed and adopted wholesale: mode `0644` not `0755` (the library is sourced, not executed), adding it to `_EXPECTED_ROOT_FILES` so the sweep does not flag it, daemon-owned overwrite-on-upgrade, no default for `root_marker`, neutral config examples, the `bash -n` empty-stderr assertion, and deferring `plan_script_qa`.

- [00091: Hook Executable Permissions](Cancelled/00091-hook-executable-permissions/PLAN.md) - Cancelled

  - Superseded by [00102](Completed/00102-hook-exec-bit-defense/PLAN.md).

- [00081: Pseudo-Events & Nitpick Handler](Cancelled/00081-pseudo-events-nitpick-handler/PLAN.md) - Cancelled

  - Superseded by [00082](Completed/00082-pseudo-events-nitpick-handler/PLAN.md), the revised execution plan (Complete). Both plans share the same title and problem statement; this research-stage plan is preserved for history. Closed during Plan 00107 Wave 3.

- [00087: Post-Clear Auto-Execute](Cancelled/00087-post-clear-auto-execute/PLAN.md) - Cancelled

  - Hooks cannot solve `/clear <text>` auto-execution — client-side `local-command-caveat` and no auto-submit
  - Prototype handler remains enabled (marginal value), but core goal impossible via hooks

- [00044: Acceptance Testing Skill](Cancelled/00044-acceptance-testing-skill/PLAN.md) - Cancelled

  - Sub-agent acceptance testing retired in v2.10.0; main-thread testing is the standard

---

## Plan Statistics

- **Total Plans Created**: 671 (count = `hooksdaemon.latestPlanNumber` git counter)

- **Completed**: 558 (includes 1 reduced-scope plan, 7 found already-shipped when audited and 1 superseded, 00659 folded into 00658; count = `Completed/` folders)

- **Active**: 89 (count = root `NNNNN-*` plan folders; includes several dormant plans awaiting scheduling)

- **On Hold**: 0

- **Cancelled/Abandoned**: 14 on disk (count = `Cancelled/` folders: 00516 superseded by 00642, 00032/00034/00035 won't do — delegate mode no longer exists, 00044 approach retired, 00081 superseded by 00082, 00087 client-side limitation, 00091 superseded by 00102, 00108 superseded by 00117, 00131 residue declined, 00132 superseded by 00284, 00174 superseded by 00175, 00199 superseded by 00213, 00135 superseded by the supervisor workstream)

- **Folder-to-number reconciliation**: 78 + 550 + 14 = **642 folders**, spanning
  **638 distinct plan numbers** — three numbers carry two folders each, the
  historic collisions already held in `collision_allowlist` (00034, 00039,
  00041). Plans 1–3 are on disk under the pre-zero-padding names
  (`001-`, `002-`, `003-`), so they count as present. That leaves **14** of the
  652 allocated numbers with no folder on main: 00005, 00015, 00036, 00073, 00074,
  00145, 00191, 00195, 00210, 00258, 00300, 00303, 00325, 00611 — abandoned drafts, numbers
  burned by transient probes (00195 during the v3.51.0 acceptance run, 00258
  during the v3.54.0 one), one withdrawn duplicate (00210, scaffolded by a
  sub-agent that then found Plan 00208 already covered the work), and 00611,
  filed only on an unmerged work branch (commit `833dcf072`).
  638 + 14 = 652. ✅

  Note on **00191**: it stays folderless deliberately. The number was claimed
  by a branch that renumbered itself and was never merged; Plan 00267
  supersedes it, so no folder for 00191 will ever land in `main`.

- **Last reconciled at**: the closure of Plan 00311, the v3.59.0 review
  ledger, worked to zero (29 root, 309 `Completed/`, 12 `Cancelled/`, 347 distinct numbers against a counter of 360 —
  350 folders, three of which share a number with another from before the
  counter existed: 00034, 00039, 00041). Every figure above was recounted from
  disk rather than incremented, and the folderless set was recomputed the same
  way. The index carries NO
  reconciliation history — it states current truth only; every earlier recount
  is in git, and per-plan narrative belongs in that plan's `JOURNAL/`.

  One recount hazard worth keeping, because it recurs: an untracked stray
  directory (e.g. an accidental `CLAUDE/Plan/CLAUDE/Plan/` from a
  relative-path slip) is invisible to `git status` while still inflating a
  naive folder count by one.
