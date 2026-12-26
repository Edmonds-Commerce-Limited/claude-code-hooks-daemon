# Completed Plans Archive

Plans older than the 30 highest-numbered completed plans (see [../README.md](../README.md#completed-plans)), moved verbatim to keep the main index under its navigability ceiling. Row content is unchanged from the main README; only location moved.

## Completed Plans (Archive)

- [00618: release 3 75 0 code review findings](00618-release-3-75-0-code-review-findings/PLAN.md) - Complete at tag `v3.75.0` (PR 209, `1e194b693`) + the archiving commit (the Step 10 review's 5 blocking findings and the re-run's S-1 fixed test-first; 17 non-blocking defects and 12 nits fixed; owner decisions D-1/D-2 yes, D-3 no, D-4 option A; release notes 089 to 095 shipped in v3.75.0; residuals ledgered N630 to N644 and N650 to N659, audit in CLOSEOUT-AUDIT.md)

- [00617: park commit keeps merged branch deletable](00617-park-commit-keeps-merged-branch-deletable/PLAN.md) - Complete at merge `01a13a600` (CI 43991958722 green) + the archiving commit (a branch left with only empty park commits is classified merged by one shared `branch_park.is_park_residue`; release note 091; peer-team notice left open)

- [00615: secret guard find exec and xargs reads](00615-secret-guard-find-exec-and-xargs-reads/PLAN.md) - Complete at the archiving commit (found by the 00614 review: `find -exec <reader>` and `find | xargs <reader>` over a directory holding a protected file are denied; fixed and shipped in v3.75.0 under Plan 00618 (`6301485f7` red tests, `d22224dc0` fix and corpus rows), closed here after re-running the 162 tests; release note 111)

- [00614: secret guard resolves links against hook cwd](00614-secret-guard-resolves-links-against-hook-cwd/PLAN.md) - Complete at the archiving commit (a relative Bash token, a directory-link grep and a glob under a directory link are judged against the hook cwd and denied; merged through Plan 00623's branch and shipped in v3.76.0; release note 007; residuals N661 and N662 open in the Plan 00474 ledger)

- [00613: worktree link secret verb](00613-worktree-link-secret-verb/PLAN.md) - Complete at merge `69e375788` + `2f1c14e80` (live-daemon check) + the archiving commit (a protected file is seeded into a worktree as a link from the committed seed list, by the creation hook or `seed-worktree`; copy refused; reads through the link denied on a live daemon, N683 to N685 open; release notes 009, 019; peer reply drafted, owner to send)

- [00612: secret guard dir glob false allows](00612-secret-guard-dir-glob-false-allows/PLAN.md) - Complete at merge `245b6d98f` + `fbbf9ca5f` (main CI 43862059384 green) + the archiving commit (POSIX bracket classes, symlinked directories and bare globs no longer let a recursive reader past `secret_file_guard`; release note 088)

- [00610: secret guard trailing slash glob](00610-secret-guard-trailing-slash-glob/PLAN.md) - Complete at merge `31a2cce4f` (main CI 43816232915 green) + the archiving commit (GitHub #204: a glob ending in `/` is judged as the directories it expands to, so `ls -d */` is allowed and `grep -r x */` still denied; release note 084; follow-ups in PLAN.md)

- [00609: tracked hook wrappers machine independent](00609-tracked-hook-wrappers-machine-independent/PLAN.md) - Complete at merge `8ea7c03c6` (CI run 43822592185 green) + the archiving commit (generated wrappers resolve the checkout root at run time and carry no machine-specific path; the daemon publishes an overflowing socket location in a file the wrapper trusts only for its own checkout; an older `init.sh` PID-path boundary defect fixed in the same merge; release note 085)

- [00608: provision sh provisions the relay binary](00608-provision-sh-provisions-the-relay-binary/PLAN.md) - Complete at merge `71bc70cfd` (main CI run 43780371862 green) + the archiving commit (a foreground `provision.sh` provisions the relay binary through `relay_deploy --check`, a background run reports it; review fixes `a3707d629`; release note 078; follow-ups: repair at daemon startup, log the silent branch, repair state in `status`)

- [00607: unblock the Dependabot-held packages](00607-dependabot-held-packages-unblock/PLAN.md) - Complete at `3076e216c` + fixes `8d82b3069` (anyio declared) and `55d78799c` (coverage held at 7.13.5) (main CI run 43766285856 green) + the archiving commit (open Dependabot alerts 19 to 0: the unused `safety` is dropped so `filelock` reaches 4.2.10; semgrep runs from a pinned `uv tool run` environment, so `mcp` and OpenTelemetry leave `uv.lock`; dev-only, no release note)

- [00606: Plan 00605 follow-up daemon fixes](00606-plan-00605-follow-up-daemon-fixes/PLAN.md) - Complete at merge `0fb70b7c6` (main CI run 43752399610 green) + the archiving commit (`work-queue done` drops the issue it finished from the workable cache; acceptance socket discovery uses the daemon's resolver; the branch-creation guard sees `scripts/setup_worktree.sh` through wrappers; release note 077)

- [00605: branch sweep classifies no merge base branches](00605-branch-sweep-classifies-no-merge-base-branches/PLAN.md) - Complete at merge `3b39560f9` (main CI run 43620790845 green on attempt 2) + the archiving commit (GitHub #203, closed: a no-merge-base branch is measured as unmerged work, never patch-equivalent; reasons name the real cause; `branch-sweep --budget-ms`; release note 073)

- [00604: claude code internal state research](00604-claude-code-internal-state-research/PLAN.md) - Complete at the archiving commit (research only, `RESEARCH.md` merged in `2fb13a279`; Plan 00603 consumed its composite true-idle reader; the payload half of Task 1.2 cancelled as no longer needed; no shipped code, so no release note)

- [00603: supervisor idle compact at 30 percent](00603-supervisor-idle-compact-at-30-percent/PLAN.md) - Complete at the archiving commit (owner ruling Q7: built and shipped, idle compaction not armed by default, reopen if wanted; release note 004 in the holding area `CLAUDE/UPGRADES/UNRELEASED`)

- [00602: long running command guard](00602-long-running-command-guard/PLAN.md) - Complete at merge `eaa1f829e` + the archiving commit (main-thread Bash that may exceed 30 seconds must run in the background or carry a timeout; shipped in v3.75.0, default-off for clients; Task 1.1 (transcript mining) cancelled as out of scope for v1; release notes 057 and 060)

- [00601: session state contract and schemas](00601-session-state-contract-and-schemas/PLAN.md) - Complete at `896c8806b` + the archiving commit (niggle N616: `session-state --json` and `--watch`, versioned JSON Schemas shipped in the package, `schema_version` on `mode-history --json`, contract guide; release note 056; unreleased)

- [00599: claude md ownership statement and hint drops](00599-claude-md-ownership-statement-and-hint-drops/PLAN.md) - Complete at merges `b0bff26d8` + `7e534918e` (review fixes) + the archiving commit (a `claude_md.ownership` toggle, on by default, leads the injected CLAUDE.md block with the ownership sentence and drives once-per-session hint drops; `off` silences all; release note 055 and config-changes manifest v3.75.0.yaml)

- [00598: resolve venv prefers own slug over sibling view](00598-resolve-venv-prefers-own-slug-over-sibling-view/PLAN.md) - Complete at merge `81ebd9bf9` + CI fix `0be1b9d19` (main CI run 42967283894 green) + the archiving commit (GitHub #199, closed: an own-slug venv is probed first among equal ranks; a failing venv of another path's slug is skipped without the drift warning; release note 054)

- [00597: plan number helper echo glob inside substitution](00597-plan-number-helper-echo-glob-inside-substitution/PLAN.md) - Complete at `fe34001a3` (main CI run 42948971640 green) + the archiving commit (GitHub #198, closed: the echo glob rule steps over a substitution; a five-digit plan glob names one plan; release note 053)

- [00596: destructive git printed text captured or formatted](00596-destructive-git-printed-text-captured-or-formatted/PLAN.md) - Complete at `5638615ac` (main CI run 42936949523 green) + the archiving commit (GitHub #197, closed: a print-only capture or a formatter pipe is data only when the whole command just prints; release note 052)

- [00595: secret guard search string option value bold colon](00595-secret-guard-search-string-option-value-bold-colon/PLAN.md) - Complete at `eae5878e9` (main CI run 42912436475 green) + the archiving commit (GitHub #200, closed: a git search string, a grep/rg filter value and a colon-split bold are no longer judged as protected paths; release note 045)

- [00594: branch lifecycle and branch tip channel](00594-branch-lifecycle-and-branch-tip-channel/PLAN.md) - Complete at merge `662750cf4` (gate-261121, full gate green) + the archiving commit (owner request via a client team: the branch lifecycle redesigned from nine failure classes seen in multi-agent client use, each with red-then-green evidence, plus a branch tip channel proven in the client-mode fixture; release notes 031 to 075 shipped, 020 unreleased; niggles N686, N687 open)

- [00593: dependabot security lock bumps](00593-dependabot-security-lock-bumps/PLAN.md) - Complete at `d1d248e1d` + `cc6ace282` (main CI run 42769393325 green) + the archiving commit (open Dependabot alerts 77 to 18: nltk, anyio, virtualenv, urllib3, cryptography, idna bumped; filelock, mcp, opentelemetry-api held by the latest `safety`/`semgrep` pins; anyio's new `--anyio-mode` added to the full-QA blocker's option table; PR #193 closed)

- [00592: worktree create undo releases initializing lock](00592-worktree-create-undo-releases-initializing-lock/PLAN.md) - Complete at `fd7e894fa` (merge `c5c9deb82`) + `37d8d31e0` (main CI run 42739985119 success) + the archiving commit (GitHub #173, closed: the failed-add undo releases git's own `initializing` lock and removes the worktree and new branch; another lock is never overridden; leftovers are named in the error; release note 026)

- [00591: claude md auto commit waits for handler sources](00591-claude-md-auto-commit-waits-for-handler-sources/PLAN.md) - Complete at `7e9a03f28` (merge `a9e0dacdb`; main CI run 42732895459 success) + the archiving commit (GitHub #172, closed: the restart auto-commit of CLAUDE.md is held while a plugin/project handler source is untracked or modified, logging the file; library handlers never hold it; release note 025)

- [00590: daemon dir cd reads only command position](00590-daemon-dir-cd-reads-only-command-position/PLAN.md) - Complete at `fee5dc457` (merge `46cf5c71a`; main CI run 42724555662 success) + the archiving commit (GitHub #194, closed: R-DAEMON-DIR-CD blanks only `grep`/`rg` search arguments nothing can run, so a search for `"cd "` over a daemon path is allowed; every executing twin still denies; release note 024)

- [00589: explain rule covers plugin handlers](00589-explain-rule-covers-plugin-handlers/PLAN.md) - Complete at `bb6dbcb58` (merge `5ba1d98a2`; main CI run 42718913878 success) + the archiving commit (GitHub #171, closed: `explain-rule`/`explain-handler` also load the `plugins:` section through the daemon's own loader; a broken plugin is logged and contributes nothing; release note 023)

- [00588: lsp_enforcement leaves stdin greps and git grep alone](00588-lsp-enforcement-stdin-and-git-grep/PLAN.md) - Complete at `a0ac71f37` (main CI run 42706023447 success) + the archiving commit (GitHub #169, closed: a grep fed by a pipe, `<` or `<<<` with no file target, and any `git grep`, are not judged as symbol lookups; real lookups stay enforced; release note 021)

- [00587: containment follows a cd into compound command bodies](00587-containment-cd-into-compound-bodies/PLAN.md) - Complete at `f05530f35` (main CI run 42697064932 success) + the archiving commit (GitHub #195, closed: a `../` redirect in a loop, `if` or `( )` body after a `cd` is resolved from the `cd` target; a `cd` that may have failed still denies; release note 020)

- [00586: five small defects, verify then fix](00586-five-small-defects-verify-then-fix/PLAN.md) - Complete at merges `b491a422e` (B), `1c66dfd6d` (H), `eb5e9784a` (G), `97886819a` (A), `068009f7f` (C) and `60fcb2678` (F) + the archiving commit (A: `check-config-migrations` no longer recommends gone handlers; B: `daemon.languages: []` is unset in the relevance review; C: the optimise step resolves a linked self-install; F: `git restore` of a tracked zero-byte file is allowed; G: the asset lint test is selected for every client-owned asset; H: containment pins; E and D closed with evidence and no change; release notes 112 to 115)

- [00583: branch guard notices state intent and action](00583-branch-guard-notices-state-intent-and-action/PLAN.md) - Complete at `d60da0fda` (merged via `7d954f213`; main CI run 42682133539, full suite, success) + the archiving commit (GitHub #192, closed: the dormancy Stop line, `branch-sweep`'s Dormant section and the `wip.cap` deny each carry `BRANCH_LIMIT_PRINCIPLE` and a next action per branch, and the session is told to take that work on first; release note 018)

- [00581: provision repairs a stale venv](00581-provision-repairs-a-stale-venv/PLAN.md) - Complete at `cfa601263` (CI run 42650039659 success) + the archiving commit (GitHub #168, closed: at the expected version `provision.sh` checks the venv's lock hash; a foreground run repairs a stale venv through the bootstrap repair, a background run names `hooks-daemon repair`, an unreadable hash counts as stale; release note 017)

- [00580: optional seed entries are not missing](00580-optional-seed-entries-are-not-missing/PLAN.md) - Complete at `1b1cbb079` (CI run 42636878356 success) + the archiving commit (GitHub #167, closed: `check-worktree-seed` no longer lists an absent `optional: true` seed entry as MISSING or tells the reader to remove it; an absent required entry still is; release note 016)

- [00579: copy seeded files and worktree removal](00579-copy-seeded-files-and-worktree-removal/PLAN.md) - Complete at merge `a26be56b0` (main CI run 42762876632 green) + the archiving commit (#164, closed: a copy-mode seed byte-identical to its source in the main checkout no longer blocks a worktree removal; a diverged, missing or worktree-resolving source still blocks and is named; bounded comparison; release note 030)

- [00577: forwarder stubs shellcheck clean](00577-forwarder-stubs-shellcheck-clean/PLAN.md) - Complete at `43250b5fb` (CI run 42627973690 success) + the archiving commit (GitHub #163, closed: generated hook stubs export the relay-unused marker the sourced init.sh reads, so `shellcheck --severity=warning` is clean with no suppression; a test shellchecks the stub generated for every event; release note 015)

- [00576: hotfix release fast path](00576-hotfix-release-fast-path/PLAN.md) - Complete at merge `8bfcad71f` (PR #190) + the archiving commit (owner request after v3.73.1: `/release hotfix` runs the RELEASING.md "Hotfix fast path" and the state file and `release_blocker` name the mode; advise-severity plan/docs QA findings never fail CI; a test pins the release gate's cancel-in-progress concurrency, which the journal shows did cancel the superseded v3.73.1 run; release note 013)

- [00572: ci wall clock sharding arm and hygiene](00572-ci-wall-clock-sharding-arm-and-hygiene/PLAN.md) - Complete at merge `f2d532f89` (PR #187) + the archiving commit (owner request: `qa.yml` reuses release-gate's shard matrix, so the nightly fell from 116 to 28.5 min; every `main` push gets a verdict; native and released aarch64 relay and hooks-screen, a non-blocking arm64 test leg, SHA-pinned actions; release notes 006, 012)

- [00571: branch pools parked merged caps](00571-branch-pools-parked-merged-caps/PLAN.md) - Complete at merge `9314a6e4c` (PR #186) + `7a917cff9` (green CI) + the archiving commit (GitHub #165, closed: open, parked and merged branches are three pools, each with its own cap, max age and deny rule; `branch-keep`, `branches.bot_owned`, safe `branch-sweep --clean --remote`; release note 007)

- [00573: admin seat issue assignment override](00573-admin-seat-issue-assignment-override/PLAN.md) - Complete at merge `a2b7f27e9` + the archiving commit (owner ruling: a repository admin seat is never blocked by a non-admin's issue assignment; it gets an advisory, and `issue-validity --claim` performs a recorded takeover; non-admin seats and other admins' claims keep the duplicate-work block; dogfooded live on #155; ships in the release after v3.73.0, release note 004)

- [00570: branch containment remote archive refs](00570-branch-containment-remote-archive-refs/PLAN.md) - Complete at merge `df4a928e9` (green CI run 42404687976) + the archiving commit (GitHub #166: branch-sweep and delete-branch accept a remote ref outside `refs/remotes`, such as an archive namespace, as proof of containment via one bounded `ls-remote`; the offline wording says only what it checked; release note 004)

- [00569: hooks screen target by host arch](00569-hooks-screen-target-by-host-arch/PLAN.md) - Complete at merge `ae0af5761` (green CI run 42404687976) + the archiving commit (GitHub #174: the ccy supervisor and `screen/build.sh` choose the hooks-screen musl target triple from the host architecture, x86_64 or aarch64, and the failure note names the architecture; release note 003)

- [00567: lsp coverage extensionless file targets](00567-lsp-coverage-extensionless-file-targets/PLAN.md) - Complete at merge `6ab6b7bfb` + the archiving commit (GitHub #162: named file targets are judged by their own suffix, an extensionless file counts as unserved, so a grep over extensionless scripts gets the same advisory as a search of their directory; release note 002)

- [00566: nested worktree create root anchoring](00566-nested-worktree-create-root-anchoring/PLAN.md) - Complete, already delivered (GitHub #161: Plan 00474 N563 `dc45486fa` had anchored `worktree_create` on the main checkout in v3.72.0; this plan adds regression tests only, merged via `82673feec`; no release-bound consequence)

- [00565: gh view comments suggestion hides body](00565-gh-view-comments-suggestion-hides-body/PLAN.md) - Complete at merge `eed7fd934` + the archiving commit (GitHub #158: `gh_issue_comments` / `gh_pr_comments` suggest `--json title,body,state,comments` instead of `--comments`, which prints only comments without a TTY; release note 001)

- [00562: cross clone plan number allocation](00562-cross-clone-plan-number-allocation/PLAN.md) - Complete at merge `5289e8fad` + `9b21e9c5c` + the archiving commit (GitHub #154: `mkplan.bash` fetches with a time limit and reads the plan folders on every remote branch before allocating; hooks read already-fetched refs only; release note 033; the not-yet-pushed race is Plan 00564)

- [00563: optimise suggests claudemd excludes](00563-optimise-suggests-claudemd-excludes/PLAN.md) - Complete at merge `d95c988f1` + `3f5a5dff3` + the archiving commit (owner ruling on Plan 00561 Q1: `/hooks-daemon optimise` lists an unscored `claudeMdExcludes` suggestion for worktree roots under the project that no glob covers; never writes it; release note 001)

- [00561: worktree sub-agents load the root CLAUDE.md twice](00561-worktree-claudemd-duplicate-load/PLAN.md) - Complete at merge `3d50b7077` + the archiving commit (#156: `claudeMdExcludes` skips the worktree-root `CLAUDE.md` copies, so a worktree agent loads the root file once; a test derives every worktree root from the code; no release-bound consequence; owner question Q1, whether to recommend or install it for clients, stays open)

- [00560: scratch directory unrecorded assets](00560-scratch-directory-unrecorded-assets/PLAN.md) - Superseded by Plan 00627 + the archiving commit (GitHub #155: no code shipped; 00627 built the scratch rule; the five items it does not cover are niggles N930-N934 in Plan 00474)

- [00558: branch WIP limit and hygiene](00558-git-branch-hygiene-sweep/PLAN.md) - Complete at the Plan 00558 merges + `0c75cfa0b`, `42502078a`, `bce4f829c` + the archiving commit (GitHub #152: a blocking WIP cap of 10 over every branch, dormancy limits, park and lossless delete, a Stop/SubagentStop guard against abandoned branches, lossless cleanup after merge and worktree removal; release notes 023-032)

- [00557: Claude Code idle compact enforcement](00557-claude-code-idle-compact-enforcement/PLAN.md) - Complete at merge `5577aee1d` + the archiving commit (owner request: idle compaction defaults on and only autoCompactEnabled:false, DISABLE_AUTO_COMPACT, DISABLE_COMPACT and FORCE_PROMPT_CACHING_5M switch it off; the optimal config check reports any disabler and the SessionStart sync writes idleCompaction:true only when absent; release note 011)

- [00556: secret guard bare dotted token mentions](00556-secret-guard-bare-dotted-token-mentions/PLAN.md) - Complete at merges `209c8d334`, `88d63f4b7`, `3b65a47dc`, `ef9a9042d`, `3ba274408` and the #145/#143 merges + the archiving commit (#141–#146, owner-approved: the secret-guard and write-protected-paths false positives fixed with every true-positive test still denying; release notes 012, 013, 014, 016, 018)

- [00555: self install venv python version lockout](00555-self-install-venv-python-version-lockout/PLAN.md) - Complete at merge `ed18bf779` + the archiving commit (the self-install venv was locked out after a system Python moved under it; venv checks compare the `pyvenv.cfg` major.minor, daemon-down access is read-only, Stops are bounded; release note 010)

- [00554: rust relay transport default](00554-rust-relay-transport-default/PLAN.md) - Complete at merge `654ec98e1`, reverted `bce74f191`, reapplied `0bef7acaa` + the archiving commit (owner request: the Rust relay is the default hook transport where the host can run it when `relay_enabled` is absent; `relay_enabled: false` is the legacy opt-in; release note 009)

- [00553: supervisor indicator scoped to session](00553-supervisor-indicator-scoped-to-session/PLAN.md) - Complete at `2234dc879` (green CI run 40424574049) + the archiving commit (#140: the green top hat counts only a supervisor whose own process tree holds the session; release note 004)

- [00552: conflict marker hook bricking](00552-conflict-marker-hook-bricking/PLAN.md) - Complete at merges `a5a2e6970`, `b5c7d834c`, `5612cce6d` + the archiving commit (owner field report: hook stubs fail open on a corrupt `init.sh`, a `.gitattributes` `-merge` block, and `repair-install`; release note 003)

- [00551: supervisor own session ids from child tree](00551-supervisor-own-session-ids-from-child-tree/PLAN.md) - Complete at merges `e39f0ee88` + `77749bd36` (green CI run 39962905189) + the archiving commit (#138, closed: own session ids come only from the supervisor's own process tree, never a `/proc`-wide scan; the hot-reload fallback walks the host tree; release note 027 in UNRELEASED)

- [00549: opencode support research](00549-opencode-support-research/PLAN.md) - Complete, research only (#136: opencode V2 has in-process TS plugins, not command hooks, with `tool.execute.before` the only blocking hook and no stop veto; Codex is the easier second host; Claude Code's `AGENTS.md` is a fallback, workable AGENTS-only under an opt-in multi-harness mode; `FINDINGS.md` holds the answers and the epic proposal; open owner question M5 on naming, non-blocking)

- [00547: ansible lint runs under the governing config](00547-ansible-lint-runs-under-the-governing-config/PLAN.md) - Complete at merge `acf6bbcc3` (green CI run 39741211708) + the archiving commit (#128: `layout.ansible_configs` declares a play's governing `ansible.cfg`, applied in `module_context` for both lint gates with `ANSIBLE_CONFIG` set; both gates now share the no-root working directory; a failure with no config in effect still denies and names the option; release note 018)

- [00546: upgrade steps use the resolved interpreter](00546-upgrade-steps-use-the-resolved-interpreter/PLAN.md) - Complete (#130: the stale-venv cleanup runs on the venv's own interpreter or `HOOKS_DAEMON_PYTHON`, never a bare `python3`, and warns loudly when neither is usable; entry points guard the minimum Python; a QA rule flags a bare `python3`/`python` in shipped scripts; release notes 014 and 017)

- [00545: spend meter agents only segment](00545-spend-meter-agents-only-segment/PLAN.md) - Complete at merge `3503b65ad` (green CI on `9f7ad510e`) + the archiving commit (#133, a coordinator ruling the owner delegated: the spend segment shows only while sub-agents run, as count, families and largest context; the cumulative total leaves the bar; start-up transcripts are no longer unmeasured and real failures show red only when non-zero; release note 012)

- [00544: issue validity claim without author list](00544-issue-validity-claim-without-author-list/PLAN.md) - Complete at merge `15127181d` (green CI) + the archiving commit (#129: `issue-validity N --claim` and a plain judge run with no author list, printing the author check as not applicable; only `--list-eligible` still refuses)

- [00543: journal file per entry](00543-journal-file-per-entry/PLAN.md) - Complete at merge `c127d7356` + `c05b91eeb` (green CI on `15127181d`) + the archiving commit (#135, owner-directed: one journal file per entry under `JOURNAL/YYYY-MM-DD/`, so concurrent branches never conflict; legacy day-files read alongside; any change to an existing journal file is denied except conflict-marker removal or an exact restore)

- [00542: statusline fast path raw text](00542-statusline-fast-path-raw-text/PLAN.md) - Complete at merge `901e59a7a` + the archiving commit (#131: raw status text plus a builtin-only forwarder fast path through the Rust relay, about 0.006 CPU-s per tick against 0.077 before; every fast-path fault is a red line naming the fix, and only a daemon that is not running hands off to the start-up path)

- [00541: stale key advisory names orphaned transcripts dir](00541-stale-key-advisory-names-orphaned-transcripts-dir/PLAN.md) - Complete at merge `31c6a1454` (green CI) + the archiving commit (#52 part 1, a stand-in ruling: the `transcript_archiver` stale-key advisory names `untracked/transcripts/` and the reclaim action; part 2 stays owner-only; release note 006)

- [00540: ccy wrapper migration interpreter prefix](00540-ccy-wrapper-migration-interpreter-prefix/PLAN.md) - Complete at merge `6e349af66` (green CI) + the archiving commit (#126: the upgrade rewrites a Python interpreter prefix to `sh`, repairs lines broken by 3.69.0/3.70.0, reports pins, and the integrity check warns; release note 005)

- [00539: supervisor restart pending record](00539-supervisor-restart-pending-record/PLAN.md) - Complete at merge `bb7664cbd` (green CI) + the archiving commit (#127: a private restart-pending record written before `/exit` and exported to the child lets a SessionEnd hook tell a supervisor restart from a genuine exit; release note 004)

- [00537: supervisor holds sends off main focus](00537-supervisor-holds-sends-off-main-focus/PLAN.md) - Complete at merge `605d8ed4d` (green CI) + the archiving commit (#125: the ccy supervisor holds every send while the human's keys show focus may have left the main prompt, cleared by Esc; release note 003; follow-up Plan 00538)

- [00533: dispatch saturation recovery](00533-dispatch-saturation-recovery/PLAN.md) - Complete at merges `b4e83885c` and `3dbbcfaeb` (green CI) + the archiving commit (#124: the recovery command always gets through a saturated pool, a configurable pool with a bounded wait, a saturation warning and a clean SIGTERM grace; release note 002; follow-ups 00534 to 00536)

- [00532: docs optimisation skill](00532-docs-optimisation-skill/PLAN.md) - Complete at merges `bb3eb552b`, `92c07d7bb` and `36b63400c` + the archiving commit (#123: a versioned Claude Code instruction-loading contract with a re-audit advisory, `docs-qa --footprint`, and the `docs-optimise` proposal skill; release note 001, truth change v3.71.0; follow-ups are ledger 00474 N513 to N515 and the deferred items F1 to F4 in RULINGS-fable.md)

- [00531: project tuned plan fact checker](00531-project-tuned-plan-fact-checker/PLAN.md) - Complete at `37dfd0b11` + the archiving commit (owner request during the v3.70.0 release: the feed dispatches the project's `tuned_agent`, the generic agent tells a project once how to tune it, and `deployed_artefact_drift` reports a tuned copy whose derived-from marker is behind the shipped template; release note 081, post-upgrade task 03)

- [00529: owner decision on rust helpers from 00495 assessment](00529-owner-decision-on-rust-helpers-from-00495-assessment/PLAN.md) - Complete (the owner decided: the Rust relay is the default, starting with the status line; Rust is welcome where measured; no silent fallbacks. Relay default-on `59320d842`, status line `901e59a7a`, loud missing relay `376612d38`, a broken relay binary never runs a call unguarded (release note 019), CI follow-up `95aba97b5`)

- [00528: worktree guard stale binding](00528-worktree-guard-stale-binding/PLAN.md) - Complete at the fix commit + the archiving commit (md-viewer field report via the desktop team: a sub-agent bound to a probe worktree it had already removed was denied its report write into the main checkout; a binding whose worktree is gone is now dropped; release note 064)

- [00527: go development handler fit](00527-go-development-handler-fit/PLAN.md) - Complete at merges `86ec79011`, `agent-af51ee2ff28e8bc9b-580be854` and `agent-a20fee8441f62dcd7-b0782f70` + the archiving commit (owner request via the desktop team: idiomatic Go draws no false deny from the TDD, error-hiding, lint, suppression and LSP handlers, assuming only the Go toolchain; release notes 059, 061, 062, 063; field confirmation by the seats waits on the next release)

- [00525: staged lint gate runs go vet from the module root](00525-staged-lint-gate-runs-go-vet-from-the-module-root/PLAN.md) - Complete at merge `132ca087e` + the archiving commit (#118: the commit gate vets a Go file from its `go.mod` directory on its package, through the resolver `lint_on_edit` shares, so a correct nested-module package commits and a real finding still blocks; release note 059)

- [00523: supervisor answers the rate limit menu](00523-supervisor-answers-the-rate-limit-menu/PLAN.md) - Complete (descoped) at merges `42486817b` (PR 223) + `05233fa0f` (PR 231) + the archiving commit (the ccy supervisor answers the rate-limit menu and sends one `continue` after the reset; live capture, hard-limit pause writer, back-off and live verify moved to GitHub #587; release notes 025, 101)

- [00522: the pytest text report reads pytest's final summary line](00522-pytest-text-report-reads-the-final-summary-line/PLAN.md) - Complete at merge `413432043` + the archiving commit (#115: every count comes from pytest's own final totals line, so a nested summary quoted in a failure message no longer replaces them; QA-script only, no release note)

- [00521: tdd_enforcement treats a Write over an existing file as an edit](00521-tdd-write-overwrite-is-not-creation/PLAN.md) - Complete at merge `113a1705a` + the archiving commit (#114: a `Write` over an existing regular file is not gated, like an `Edit`; a creating `Write` is judged as before; release note 058)

- [00520: tdd_enforcement infers the Maven/Gradle source-set layout](00520-tdd-maven-gradle-source-set-layout/PLAN.md) - Complete at merge `da9fff6af` + the archiving commit (#111: Java and Kotlin sources under `src/main/<lang>/` are satisfied by a test in the sibling `src/test/<lang>/`; release note 057)

- [00518: full qa blocker exempt agent types](00518-full-qa-blocker-exempt-agent-types/PLAN.md) - Complete at merges `980d4fb67`, `7ff8cdcf1`, `7cb84135a` + the archiving commit (ledger 00474 N457: `exempt_agent_types` with a one-at-a-time lock, dogfooded with `qa-full-runner`; release note 053)

- [00517: daemon version ssot and no stale venvs](00517-daemon-version-ssot-and-no-stale-venvs/PLAN.md) - Complete at `42f6de85a` (green full CI run 38491817681) + the archiving commit (owner direction: one source for the installed version and one staleness rule for every venv cleanup; UNPROVEN venvs surfaced at session start; release note 055)

- [00514: sensitive content withheld match text](00514-sensitive-content-withheld-match-text/PLAN.md) - Complete at merge `17184f376` + the archiving commit (#92, owner ruling: a public-pattern deny names the pattern and where it matched, never the matched text; reverses Plan 00201's disclosure; release note 017)

- [00512: worktree events outlive the chain deadline](00512-worktree-events-outlive-the-chain-deadline/PLAN.md) - Complete at merge `5d1b83d00` + the archiving commit (#82: WorktreeCreate and WorktreeRemove get their own budget, longer than their git call, so a slow add yields its path; a failed add leaves no orphan; guard events keep 20s; release note 035 in UNRELEASED)

- [00511: deny suffix batched calls not cancelled](00511-deny-suffix-batched-calls-not-cancelled/PLAN.md) - Complete at merge `2704ef5bd` + the archiving commit (#81: the PreToolUse DENY suffix says batched calls may already have run, not that they were cancelled, which is false since Claude Code 2.1.161; same fix in two linters' guidance; release note 034 in UNRELEASED)

- [00510: docs qa edit stage skips nested and ignored checkouts](00510-docs-qa-edit-stage-skips-nested-and-ignored-checkouts/PLAN.md) - Complete at merge `5a963a367` + the archiving commit (#80: the docs QA edit stage drops nested separate checkouts and gitignored paths, matching the sweep; one shared `owning_checkout` rule; release note 033 in UNRELEASED)

- [00509: markdown formatter honours exclusions and nested checkouts](00509-markdown-formatter-honours-exclusions-and-nested-checkouts/PLAN.md) - Complete at merge `52fd716f4` + `4c30051d8` + the archiving commit (#79: `exclude_paths` and `daemon.exclude_paths` honoured, nested separate checkouts skipped, and the advisory never narrower than the change; release note 032 in UNRELEASED)

- [00508: operator signal reaches a busy agent](00508-operator-signal-reaches-a-busy-agent/PLAN.md) - Complete at merge `a948217b4` + the archiving commit (#77: a pending reboot/shutdown warning reaches a busy agent as hook context at its next tool call, once per agent thread; the supervisor stays the signal's only consumer; release note 030 in UNRELEASED)

- [00507: rust lint uses the owning crate context](00507-rust-lint-uses-the-owning-crate-context/PLAN.md) - Complete at merge `601ba02f9` + `b7552acfb` + the archiving commit (#76, duplicate #89: the Rust lint runs from the owning crate with its Cargo.toml edition; crate-context errors are could-not-analyse and allowed with an advisory, syntax errors still deny; release note 029 in UNRELEASED)

- [00506: comment extractor ignores unterminated block openers](00506-comment-extractor-ignores-unterminated-block-openers/PLAN.md) - Complete at merge `65bdc7499` + the archiving commit (#75: a block/doc opener with no closer later in the content is not a comment, so a `/*` inside a string no longer swallows the file and `comment_size` stops denying comment-free code; the text-scanning limitation is stated in the handler guidance; release note 028 in UNRELEASED)

- [00505: tdd test path map anchors at the worktree](00505-tdd-test-path-map-anchors-at-the-worktree/PLAN.md) - Complete at merge `c436dc918` + the archiving commit (#74, duplicate #102: a declared `test_path_map` `test_dir` and its `source_glob` anchor at the checkout holding the source, the nearest `.git` ancestor below the project root, so a Write in a git worktree anywhere in the project finds its own test; release note 027 in UNRELEASED)

- [00504: remote docs refresh keeps recorded fidelity](00504-remote-docs-refresh-keeps-recorded-fidelity/PLAN.md) - Complete at merge `78f03e21e` + the archiving commit (#73: `remote-docs refresh` re-fetches each document in the fidelity its provenance records, so verbatim stays verbatim; `--verbatim` still forces verbatim for every target; release note 026 in UNRELEASED)

- [00503: remove upgrade owner approval](00503-remove-upgrade-owner-approval/PLAN.md) - Complete at merge `6976bf009` + the archiving commit (owner request, #112: the exit-4 owner approval, `approve-upgrade`, the approval markers and `upgrade_approval_guard` removed; breaking items lead the exit-3 reading, large jumps get phasing advice, and an old config naming the guard still validates; release note 022 in UNRELEASED)

- [00500: full qa timing and speed](00500-full-qa-timing-and-speed/PLAN.md) - Complete at merge `c02cf9838` + the archiving commit (owner request: per-step timing, a resumable and sharded gate, and the measured hot spots cut; total wall-clock deferred to the Actions runs, #107)

- [00495: performance improvement programme](00495-performance-improvement-programme/PLAN.md) - Complete at merges `25616d385`, `34a754e02`, `03ad00d3d` and `9b04a7e72` + the archiving commit (owner report: daemon startup and the status bar at session start got much slower; the ranked causes are fixed, a start-up budget gate guards against regression, and the Rust question is re-answered from new numbers with the owner decision filed as Plan 00529; release notes 066 to 070)

- [00499: write-protected paths, and the ccy.env.local.dist template](00499-write-protected-paths-and-ccy-env-local-dist/PLAN.md) - Complete at Phase 1b merge `64823600a` + the archiving commit (owner rulings: `ccy.env.local` is IaC-written only; an opt-in `write_protected_paths` guard denies every Write/Edit/Bash route onto a listed path, live-probed; the dist template was cancelled because ccy writes it)

- [00498: autonomy only where allowed](00498-autonomy-only-where-allowed/PLAN.md) - Complete at merge `68dd20179` + the archiving commit (owner request after a desktop agent drifted off its one task: a top-level `autonomy:` block, keyed on the detected environment and role alias, decides whether crons, goal pressure and resume advice run; this repo allows them in containers only, and the owner's desktop session showed `no autonomy` with an empty CronList)

- [00494: Claude Code mods review](00494-claude-code-mods-review/PLAN.md) - Complete at `f794f4cd1` + the archiving commit (owner request: 21 mod docs vendored, an Opus review and brainstorm, then a one-mod proposal the owner approved with its build order and deployment route; the build is Plan 00497)

- [00488: status line visible during daemon outage](00488-status-line-visible-during-daemon-outage/PLAN.md) - Complete at `2790de8eb` + `7e8e71e5b` + `a468e29c7` + `9517a3c7f` + the archiving commit (owner request, #72: the status-line forwarder exits 0 on its down path and names venv building, venv missing and version mismatch; a raw self-install clone builds its own venv; the build window fails open, announced, per a coordinator ruling (RULING-3.2); a startup race no longer denies)

- [00487: Supervisor plugin API and the ccy restart plugin](00487-supervisor-plugin-api-and-ccy-restart-plugin/PLAN.md) - Complete, shipped as beta in v3.69.0 + the archiving commit (owner request, #71: a crash-isolated plugin API for the ccy supervisor and a ccy max-age restart and deadline plugin on fedora-desktop; every supervisor-side live-test step passed, and the three launcher-only steps were handed to fedora-desktop#61 by owner ruling D11)

- [00493: upgrade silently disables opt-in handlers](00493-upgrade-silently-disables-opt-in-handlers/PLAN.md) - Complete at `3d696453b`, merged `4030e688f` + the archiving commit (client report: the v3.68.0 upgrade dropped unnamed opt-in handlers silently; the upgrade now names every handler it stops or starts, prints the restore snippet and the from-to version, and the config diff summary finds the real backup; auto-restore stays an owner question)

- [00486: Claude Code version tracking](00486-claude-code-version-tracking/PLAN.md) - Complete at `af0237910` + `b9e01a690` + `4d507be1a` + the archiving commit (owner request: each release records the Claude Code version it was built against, RELEASING.md Step 1c reviews the changelog per release, and `contract_staleness` advises once on a newer running version; backfill findings are 00474 N330–N337)

- [00492: docs fake values registry](00492-docs-fake-values-registry/PLAN.md) - Complete at `f6cb38ee0` + the QA fix-up + the archiving commit (owner ruling D1: one registry of approved fake values for docs, `.claude/fake-values.yaml`; an `unlisted-fake-value` docs QA check, a sensitive-content allowance for listed fakes only, and remote-docs swaps recorded in provenance as `value_swaps`; settles N309 and unblocks 00479 Task 1.1 and 00486 Task 1.3)

- [00490: github issue assignment guard](00490-github-issue-assignment-guard/PLAN.md) - Complete at `8846f9d77` + `bb9bf1a98` + the archiving commit (owner request: issue-tied work requires the issue assigned to the signed-in GitHub account and opened by an approved author; a deterministic `issue-validity` checker and CLI claim an unassigned issue and stop on someone else's; the CLI refuses with no author list configured)

- [00483: threat model conformance audit](00483-threat-model-conformance-audit/PLAN.md) - Complete at batch (c) `4981618fc` + the Task 3.2 re-probe `8e84e6b76` + the archiving commit (owner ruling: the daemon is guardrails, not armour; every guard, open ledger entry and uncovered corpus row checked against the careless-not-hostile threat model, the out-of-scope ones dismissed on record, the rest narrowed or filed as 00474 N400-N409)

- [00480: plan fact checker and debounce](00480-plan-fact-checker-and-debounce/PLAN.md) - Complete, the feed shipped in v3.69.0, with the N359 delivery fixes at merge `7aa463588` + the archiving commit (owner ruling after ledger 00474 N290: a Sonnet fact itemiser/verifier wired into plan QA through a first-class debounce; the final live run refuted a planted false claim delivered unasked)

- [00478: unknown guard verdicts warn](00478-unknown-guard-verdicts-warn/PLAN.md) - Complete at main `7995c3330` (2.2e) and `99b1917c9` (2.2f) + the archiving commit; main CI run 42897828693 green on `2ef61af10` (owner ruling "warn dont block": a safety guard that cannot decide allows with an advisory and an `UNKNOWN-VERDICT` log line; Q1-Q4 decided by the STAND-IN, not the owner; GitHub #170 closed; release notes 027-029, 031 and 037)

- [00477: provision a fresh clone](00477-provision-a-fresh-clone/PLAN.md) - Complete at merges `57295f89c` and `0a6223423` + the archiving commit (#78: a fresh clone is brought up by a new `provision` verb that installs the daemon version the config names, the hooks say loudly to the human when a checkout needs it, and an upgrade of `daemon.expected_version` is synced in the background; downgrades and read-gated targets stay manual by owner ruling; release notes 031 and 072)

- [00476: release through a pr with ci tagging](00476-release-through-a-pr-with-ci-tagging/PLAN.md) - Complete, proved by v3.71.0 + the archiving commit (owner direction, #107: a release branch and pull request whose `Release gate` CI runs the whole suite on every supported Python; acceptance tests, the merge, tagging and publishing stay local in `/release`; merges to main are frozen while it is open; the tag is on merge commit `c4bef1532`, tree-identical to the head CI run 40010977887 passed)

- [00475: targeted qa and small batches](00475-targeted-qa-and-small-batches/PLAN.md) - Complete at `d6caefded` + `301805f1f` + `b4576108a` (all shipped in v3.68.0) + the archiving commit (owner request: targeted QA for every change, the full gate only at release preparation, one QA run at a time, and small batches of branches; the branch-count and merge-QA advisories stay advisory by coordinator call)

- [00472: subagent model tier selection](00472-subagent-model-tier-selection/PLAN.md) - Complete at merge `b1d6397f4` + `ab46984cf` + the archiving commit (#58, owner request: a tier row per dispatch in the shared spend ledger, `hooks-daemon tiers`, `subagent_tier_advisor` and `workflow_fanout_advisor`, all advisory, per the Fable rulings; a real dispatch drew the tier advisory live; enforcement modes, the Workflow payload confirmation and the #58 comment are Plan 00530; release note 079; below the main index's retention window on archival)

- [00471: subagent token budget protection](00471-subagent-token-budget-protection/PLAN.md) - Complete at merge `2c12a3778` + `ab46984cf` + the archiving commit (owner request after a usage-limit burn: a per-agent spend ledger and `hooks-daemon spend`, a subagent context budget with a soft advisory on and hard mode shipped off, a resume guard, a handoff gate and review-round and spawn-rate advisories, per the Fable rulings; the soft advisory fired live for one agent; release note 078; below the main index's retention window on archival)

- [00468: claude code plugins are supported properly](00468-claude-code-plugins-are-supported-properly/PLAN.md) - Complete at `83e75879` + the archiving commit (from the 00467 plugin audit: 8 defects, 3 release-blocking, and 16 gaps, most resting on one missing resolver for the Claude config dir and its enabled plugins; the last criterion waited on 00463's simulate-record fix, now on main)

- [00466: niggles ledger sixteen](00466-niggles-ledger-sixteen/PLAN.md) - Superseded by [00474](../00474-niggles-ledger-seventeen/PLAN.md) (the ledger for N1-N261; its 65 entries still open in the index are tracked from 00474, and every branch was landed or dropped with its branch-only entries carried into 00474. Opened when 00422 passed its size warning with N29, with N1: the venv fallback accepts an interpreter that cannot run on this host)

- [00463: full qa is a main thread gate](00463-full-qa-is-a-main-thread-gate/PLAN.md) - Complete at `5156a81f`, merged as `83e75879`, CI fix `fd78edce` + the archiving commit (owner request after five worktree agents ran the ~18-minute full suite at once: a guard denies configured full-QA commands in sub-agents, and a pytest sink plus a host-wide lock refuse a whole-suite run not made under the coordinator's gate; live dogfood Task 2.2 carried)

- [00462: php lsp advice keeps composer dependencies indexed](00462-php-lsp-advice-keeps-composer-dependencies-indexed/PLAN.md) - Complete at `830363e5` + the archiving commit (from #56: the PHP advice asked intelephense to exclude all of `**/vendor`, which drops every Composer dependency from its index; the strategy now keeps dependency roots indexed and asks only for intelephense's nested excludes, and flags an override that excludes the whole tree)

- [00461: journal entries only through the stamping tool](00461-journal-entries-only-through-the-stamping-tool/PLAN.md) - Complete at `e3f03f3e` + the archiving commit (owner directive after a session of hand-stamped entries, one 40 minutes in the future: an Edit/Write/Bash append to a plan `JOURNAL/` day-file, in the main checkout or a worktree, is DENIED and pointed at `mkplan.bash --journal`; remedies 00422 N21)

- [00460: report size blocker gives read only agents a way out](00460-report-size-blocker-gives-read-only-agents-a-way-out/PLAN.md) - Complete at `ca2b1ba5` + the archiving commit (owner report: the size blocker told every agent to write its report to a file, which a read-only type cannot do; the daemon now saves every stopping sub-agent's reply to a pruned file and the blocker points at it)

- [00459: encrypted vault files are tracked not hidden](00459-encrypted-vault-files-are-tracked-not-hidden/PLAN.md) - Complete at `2a6a9b84` + the archiving commit (owner report: secret-file globs select by NAME, so Ansible Vault ciphertext was told to be untracked; a whole-file content check at each use, failing closed, now separates it from the plaintext password file)

- [00458: skip lists match path segments relative to the project](00458-skip-lists-match-path-segments-relative-to-the-project/PLAN.md) - Complete at `b8ce4b49`…`47999859` + the archiving commit (from 00422 N20: six guards matched skip lists as a bare substring, so a worktree named `…-venv` switched them off; they now match project-relative segments, and a QA detector keeps the class out)

- [00457: signal runs without a venv](00457-signal-runs-without-a-venv/PLAN.md) - Complete at `6eb51575` + the archiving commit (from #55: `signal` is dispatched before venv resolution through a standard-library-only entry point, so the host-side reboot warning works where the only venv was built in a container)

- [00456: missing venv self heals and repair runs without one](00456-missing-venv-self-heals-and-repair-runs-without-one/PLAN.md) - Complete at `9e2f74cd` + the archiving commit (the rest of #53: a hook with no venv starts one detached, locked build; `repair` runs without a venv; the skill never auto-forces and a `--force` keeps other environments' venvs; carries Plan 00100 Phase 3.5)

- [00455: self install exposes the conventional cli path](00455-self-install-exposes-the-conventional-cli-path/PLAN.md) - Complete at `e6a11e19` + the archiving commit (from #54: the self-install daemon generates the conventional CLI link under the gitignored directory, because a tracked one would reach every client clone as a nested install; install-mode checks now require a real clone. Review reverted a copied exemption, filed as 00422 N19)

- [00454: not installed message steers to destructive reinstall](00454-not-installed-message-steers-to-destructive-reinstall/PLAN.md) - Complete at `f299681f` + the archiving commit (first slice of #53: a clone with no venv for this path now gets its own diagnosis naming a version-pinned upgrade, not the install advice that `rm -rf`s the other view's venv; #53 stays open)

- [00451: version bump completeness and dependency gate stale verdict](00451-version-bump-completeness-and-dependency-gate-stale-verdict/PLAN.md) - Complete at `5007e9ef6` + `82f35e77a`, merged `da9fff6af` + the archiving commit (found in the v3.66.0 release: one registered list of version-carrying files, enforced by a test that also catches an unregistered one; the dependencies gate writes a pending verdict first and names a stale `uv.lock`)

- [00450: release skill mandates forbidden subagent acceptance gate](00450-release-skill-mandates-forbidden-subagent-acceptance-gate/PLAN.md) - Complete at `5007e9ef6` + `211d9a878` + the archiving commit (found in the v3.66.0 release: `release/invoke.sh` told the agent to run the acceptance gate in parallel Haiku agents, which `acceptance-test` forbids by name; RELEASING.md Step 12 now owns the method and a test holds every skill `invoke.sh` to it. Plan 00324's contract test only checked that a script is referenced, so content drift was outside it)

- [00449: unlocked eviction race survives in other handlers](00449-unlocked-eviction-race-survives-in-other-handlers/PLAN.md) - Complete at `5e3e784f`…`28abcf6e` + the archiving commit (the v3.66.0 review found six more unlocked-eviction sites beyond Plan 00437's two; a `BoundedFifoMap` fixed 12 instances across 10 handlers, plus a per-thread `SideEffectJournal`; a semgrep gate holds the class at 0)

- [00446: subagent report path claim is verified](00446-subagent-report-path-claim-is-verified/PLAN.md) - Complete at `10b6d6f7` + the archiving commit (from 00422 N15: a false `Report written to:` path — closed by neither remedy the entry listed, since one was costed against a call rather than its coverage and the other named a field SubagentStop does not carry)

- [00445: acceptance harness honours the socket override](00445-acceptance-harness-honours-the-socket-override/PLAN.md) - Complete at `c4eeebdf` + the archiving commit (from 00422 N6 fault 2, which was not the worktree fault that entry assumed: the autouse env-isolation fixture strips the documented `CLAUDE_HOOKS_SOCKET_PATH` workaround from every wrapper subprocess)

- [00444: gitfacts generic core moves to utils](00444-gitfacts-generic-core-moves-to-utils/PLAN.md) - Complete at `4db75ead` + the archiving commit (from 00422 N14: `docs_qa` depended on `plan_qa` for read-only git plumbing, and the ledger's "nothing about it is plan-specific" was overstated — `plan_counter()` is — so the generic core split out to `utils/git_facts.py` with `GitFacts` subclassing it, taking the ratchet's declared edges from four to two)

- [00443: acceptance skip reason names the overflow](00443-acceptance-skip-reason-names-the-overflow/PLAN.md) - Complete at `0d84fb7e` + the archiving commit (from 00422 N6 remedy 2: the acceptance fixtures blamed a stopped daemon for an absent socket, so an over-limit checkout was told to restart — which reproduces the skip; remedy 3 declined with reasoning now that remedy 1 refuses loudly at creation time)

- [00442: host name ladder falls through](00442-host-name-ladder-falls-through/PLAN.md) - Complete at `9acb1684` + the archiving commit (from 00422 N5 row (e): the documented "ladder, first hit wins" stopped at rung 2 when `gethostname()` cleaned to nothing — and the suite already asserted the fall-through principle for a rung where it could never be exercised)

- [00441: the two link resolvers agree](00441-the-two-link-resolvers-agree/PLAN.md) - Complete at `c607a6d6` + the archiving commit (from 00422 N5 rows (j)(k)(l): one finding per link instead of per occurrence at all three stages, one shared literal-resolution rule instead of two copies, and a relocation message that no longer calls a plan archived when the resolver deliberately found it in the LIVE root)

- [00440: cached config for per event handlers](00440-cached-config-for-per-event-handlers/PLAN.md) - Complete at `8d42b548` + the archiving commit (from 00422 N5 row (b): `cron_stop_enforcer` re-parsed the whole config from both `matches()` and `handle()`, ~153 ms at every turn end; now 23.5 µs warm, invalidated on `(st_mtime_ns, st_size)` so an operator's edit still lands without a restart)

- [00439: fence splitter moves out of plan qa](00439-fence-splitter-moves-out-of-plan-qa/PLAN.md) - Complete at `712cbf2e` + the archiving commit (from 00422 N5 row (h): `utils/markdown_links.py` said "it imports neither of them" six lines above an import of `plan_qa.model`; the splitter moved to `utils/markdown_fences.py`, and the guard written to prove it found six such edges where the ledger named one — the other four are now a declared ratchet, filed as N14)

- [00438: kill suggestion can name the protected group](00438-kill-suggestion-can-name-the-protected-group/PLAN.md) - Complete at `d9990531` + the archiving commit (from 00422 N5 row (i): `exclude_pgids` was honoured when deciding what breaches and ignored when building the `kill --` the report prints, so the harvester could recommend killing its own group)

- [00437: session advice counter is shared and locked](00437-session-advice-counter-is-shared-and-locked/PLAN.md) - Complete at `2fbe655e` + the archiving commit (from 00422 N5 row (c): two handlers carried the same unlocked eviction on a daemon-lifetime singleton, and dispatch really is threaded — the test had to drive CPython's switch interval to its floor before the KeyError would appear at all)

- [00436: empty truncated cron prompt matches anything](00436-empty-truncated-cron-prompt-matches-anything/PLAN.md) - Complete at `0e4c2d11` + the archiving commit (from 00422 N5 row (g): a delivered cron prompt that is nothing but a truncation marker strips to an empty prefix, which every declaration starts with, so a cron that was never created was reported as live)

- [00435: priority band table contradicts shipped handlers](00435-priority-band-table-contradicts-shipped-handlers/PLAN.md) - Complete at `96577149` + the archiving commit (from 00422 N5 rows (a) and (d): the documented 0-9 band said no built-in ships there while three Stop-family handlers must sit there to be reachable at all, and the Advisory row read 56-69 against an ADVISORY_MAX of 73 — a test now compares the table with the constants it cites)

- [00434: dedupe scout count checked externally](00434-dedupe-scout-count-checked-externally/PLAN.md) - Complete at `e4429677` + `408cc759` + the archiving commit (from 00422 N13: the scout's `Checked N live plans.` could only be reconciled against the enumeration that went wrong, so `mkplan.bash` states the count instead; its step 3b also named a shell grep it has no Bash tool to run)

- [00433: setup worktree refuses to nest](00433-setup-worktree-refuses-to-nest/PLAN.md) - Complete at `ba7192b9` + the archiving commit (from 00422 N9: an agent already isolated in a worktree ran the copy of the setup script sitting right there, nesting a second one under it)

- [00432: scoped qa scan overwrites repo artefact](00432-scoped-qa-scan-overwrites-repo-artefact/PLAN.md) - Complete at the delivery-and-archiving commit (from 00422 N10: seven checkers wrote this repository's published artefact even when pointed elsewhere, so a full run left three of them describing a pytest fixture)

- [00431: socket path preflight needs no venv](00431-socket-path-preflight-needs-no-venv/PLAN.md) - Complete at `18a9b01b` + the archiving commit (from 00422 N8: the worktree socket-path pre-flight needed a venv to do arithmetic, so it stood down in a nested worktree — exactly where the path is long enough to matter)

- [00430: block report attributes before project context init](00430-block-report-attributes-before-project-context-init/PLAN.md) - Complete at `08349246`…`47409996` + the archiving commit (from issue #48: five handlers could not be constructed during rule discovery, so their denies were unattributed; 2185 tracebacks to 0 and 44 unattributed to 31 on an identical corpus — the residual 31 are a different cause)

- [00429: format markdown crosses repo boundaries](00429-format-markdown-crosses-repo-boundaries/PLAN.md) - Complete at `50c27581`…`cd15122c` + the archiving commit (from issue #47: the walk applied no exclusion at all, so `format-markdown .` rewrote markdown inside vendored nested checkouts; review caught the config being read from the WALK root, which made every exclusion match nothing below it)

- [00428: auto compact window audit check](00428-auto-compact-window-audit-check/PLAN.md) - Complete at the archiving commit (GitHub #46: `cli check` audits CLAUDE_CODE_AUTO_COMPACT_WINDOW against its documented grammar only, no ceiling, unset does not warn; coordinator ruling in the plan journal; release note 143; presence-only advisories from #543 shipped earlier in Phase 3)

- [00427: journal timestamps agent authored and timezone naive](00427-journal-timestamps-agent-authored-and-timezone-naive/PLAN.md) - Complete at `c631d4dc`…`a208959e` + the archiving commit (from issue #45: a correct writer was not enough — `--journal` stamps UTC, but the future-dated check still read a naive LOCAL clock, so a correct entry looked 239 minutes ahead on `America/New_York`)

- [00426: shipped plugins examples do not validate](00426-shipped-plugins-examples-do-not-validate/PLAN.md) - Complete at `904d63ed`…`fd414e5e` + the archiving commit (from issue #44, which asked which of two documented `plugins:` schemas is real: neither, because the required `event_type` appears in no example — and both YAML copies are commented out, so no config-loading test could ever have seen them)

- [00425: remote docs index goes stale on delete](00425-remote-docs-index-goes-stale-on-delete/PLAN.md) - Complete at `edd91533`…`9282c9ea` + the archiving commit (from issue #43: `rm` is the one tree mutation that runs no daemon command, so `check` called the corpus fresh while the index named a deleted file. `check` now detects and reports; the network-free `remote-docs index` repairs)

- [00424: remote docs add overwrites existing capture](00424-remote-docs-add-overwrites-existing-capture/PLAN.md) - Complete at `ad8e79b3`…`08f8b9c9` + the archiving commit (from issue #42: a second `add` of one URL silently replaced the first capture. The catch the report could not see is that `check` PRINTS plain `add` as the licence-drift remedy, so the refusal and that remedy moved together, welded by a test — nothing pinned that line before, in either direction)

- [00423: per handler scope main sub](00423-per-handler-scope-main-sub/PLAN.md) - Complete at `93f2a1c0`…`48733f1b` + the archiving commit (from issues #40/#41: handlers declare `scope: ALL|MAIN|SUB`, keyed on `agent_id` presence because `agent_type` was measured empty in 4 of 5 subagent stops; #41's three destructive controls are scoped but deliberately not built)

- [00422: niggles ledger fifteen](00422-niggles-ledger-fifteen/PLAN.md) - Complete at the archiving commit (owner decision: closed with all 29 entries terminal; N28 graduated to 00464, N24 carried to 00466 N259; four entries inherited from 00419, three of them one class: a guard right about the state it judges and wrong about the moment it judges it)

- [00419: niggles ledger fourteen](00419-niggles-ledger-fourteen/PLAN.md) - Complete at `6a6f9a43`…`2778206f` + the archiving commit (fifteen entries, eleven terminal; the four that were not are re-filed into 00422 rather than counted as closed, because nothing downstream re-reads a closed plan. N1: `debug_hooks.sh` could not run in the repository that dogfoods it)

- [00418: orchestrator only mode greenfield](00418-orchestrator-only-mode-greenfield/PLAN.md) - Complete at `0f03ef83`…`8011858b` + the archiving commit (restrict the MAIN THREAD to coordination tools; built once and deleted because hooks could not tell which agent fired an event, and `agent_id` now can. Greenfield by ruling, project-level handler, simulate-only before ever blocking. From issue #14)

- [00417: supervisor operator signals](00417-supervisor-operator-signals/PLAN.md) - Complete at `5237f62a`…`3edc1ba4` + the archiving commit (a closed channel letting a host warn every session that the machine reboots in N minutes; fixed kinds, integer payload, no free text, because a channel from outside the container is a prompt-injection surface by default. From issue #39)

- [00416: session start action tiers and teeth](00416-session-start-action-tiers-and-teeth/PLAN.md) - Complete at `c2e52bb5`…`97b7dea2` + the archiving commit (SessionStart output was delivered but not ACTED ON — 25 handlers in one flat block read as scenery. ACTION_REQUIRED is COMPUTED from "has a verifier and it is failing", never declared, so the tier cannot inflate; the Stop hook blocks on a failing verifier. Carried N6/N15 from 00413)

- [00414: absent protected path is silent](00414-absent-protected-path-is-silent/PLAN.md) - Complete at `7632d2652`…`f21ffa55c` + the archiving commit (a configured protected path that does NOT exist produced no advisory, so "your word list is fine" and "that guard has been inert since you cloned" were reported identically — by silence. Graduated from 00413 N3, which was filed with the wrong fix)

- [00415: config is invisible to the freshness guard](00415-config-is-invisible-to-the-freshness-guard/PLAN.md) - Complete at `ebe7161e3`…`56a42686a` + the archiving commit (the source fingerprint hashed `.py` only, exactly as documented, but its consumers gated a LIVE DISPATCH on it — so editing config without restarting yielded FRESH while every dispatch was graded against the old config. Graduated from 00413 N17; deferred in 00371's non-goals and again by 00395)

- [00413: niggles ledger thirteen](00413-niggles-ledger-thirteen/PLAN.md) - Complete at `1861a5ec`…`c2e52bb5` + the archiving commit (seventeen entries, all terminal; opened by a new collaborator's fresh clone, the one environment this project structurally cannot dogfood. N3→00414, N17→00415, N6/N15→00416)

- [00412: jobs, recurring work and security review](00412-jobs-recurring-work-and-security-review/PLAN.md) - Complete at `f1c99abb`…`f48e1349` + the archiving commit (a second work concept beside Plans: a ROUTINE is recurring work that never completes, recorded per RUN with coverage as an INTERVAL so a gap between runs is detectable. First routine is a security review — a full sweep plus a per-release delta — run for real; the unbuilt work carries to 00421)

- [00411: host hostname in status line](00411-host-hostname-in-status-line/PLAN.md) - Complete at `03aabcee`…`09adbf9b` + the archiving commit (an optional segment naming the machine the session is really on; a container's own hostname is the container ID, and probing proved the host's name is unreadable from inside one — the `/etc/hosts` loopback read is host-distro-dependent, so an explicit export is the mechanism and the read is only a hint)

- [00409: interpreter heredoc defeats the guards](00409-interpreter-heredoc-defeats-the-guards/PLAN.md) - Complete at `60778567` + the archiving commit (a v3.64.0 regression: `bash <<'EOF'` executes its body, so five destructive-git spellings v3.63.0 denied were allowed; the exemption now keys on whether anything can EXECUTE the body, not on the delimiter's quoting)

- [00408: handler hygiene from the release review](00408-handler-hygiene-from-the-release-review/PLAN.md) - Complete at `61f9915d`…`7fa5dd77` + the archiving commit (the non-user-visible half of the v3.64.0 review, graduated from 00407 N6; its last task taught three guards that a bare `echo`/`printf`/`:`/`true` never runs its argument, and landing it surfaced main CI red since `84afc880` because CI runs bare `pytest` where the local gate runs `python -m pytest` — filed as 00466 N260)

- [00407: niggles ledger twelve](00407-niggles-ledger-twelve/PLAN.md) - Complete at `1eefc55b`…`a391132e` + the archiving commit (twelve entries, all terminal; N7 was a release REGRESSION disabling R-GIT-CHECKOUT-DISCARD, and N12 corrected this plan's own N2/N3 fixes, which blanked quoted literals and let `bash -c` walk past two guards)

- [00406: newline is a command boundary in handler patterns](00406-newline-is-a-command-boundary-in-handler-patterns/PLAN.md) - Complete at `f9b78828` + the archiving commit (four blocking handlers judged the NEXT line as part of the command they matched; the `&&` control turned a hunch into an implementation fact)

- [00405: niggles ledger eleven](00405-niggles-ledger-eleven/PLAN.md) - Complete at `de143c9d`…`03610440` + the archiving commit (nine entries, all terminal. Chasing N6's newline-crossing regex outwards found N7: a word split across two lines evaded EVERY blocking guard, because the shell JOINS a continuation where the daemon substituted a space. N9 looked like a test-ordering quirk and was a "never raises" boundary that raised mid-route. N8 graduated to 00406)

- [00403: upstream issue reporting sop](00403-upstream-issue-reporting-sop/PLAN.md) - Complete at `6787874f`…`47f315cd` + the archiving commit (one procedure for reporting a daemon defect to this PUBLIC repo: a generator that never COLLECTS the hostname, remote, env file, config or logs, a gate refusing any body it did not build, issue forms mirroring its fields, and `--web` kept open as the hole that keeps the gate honest)

- [00404: niggles ledger ten](00404-niggles-ledger-ten/PLAN.md) - Complete at `bd8fd27f` + the archiving commit (one entry, fixed: an unguarded `chmod` one line outside `_bind_event_sockets`' per-socket guard meant a single unsecurable socket aborted daemon startup and cost ALL 31 event sockets — found by reading a CI failure rather than hitting a symptom. The NEXT niggle opens ledger eleven)

- [00402: restart path leaves generated handler doc stale](00402-restart-path-leaves-generated-handler-doc-stale/PLAN.md) - Complete at `40098113`…`d1f9e32a` + the archiving commit (a restart regenerated the `CLAUDE.md` block but never `.claude/HOOKS-DAEMON.md`, and nothing could see the drift. Ruled option 3: a `generated_doc_drift` QA check compares the body against fresh output and never rewrites the deployed-from marker `upgrade.sh` reads)

- [00401: reference repo freshness before read](00401-reference-repo-freshness-before-read/PLAN.md) - Complete at `9e399219`…`7a43abf6` + the archiving commit (one checker over `git_sync` feeds a SessionStart sweep, a cache-only PreToolUse gate and a CLI report, with a third verdict for a clone that is un-fetchable by design; four defects were found by using the finished thing, not by adding tests)

- [00400: niggles ledger nine](00400-niggles-ledger-nine/PLAN.md) - Complete at `35da2e85`…`397cdde3` (CI evidence at `6a8d01da`) + the archiving commit (six entries: N1–N4 found without hitting a symptom; N5 and N6 by refusing the first explanation — 18 acceptance errors read as tool contention were a STALE DAEMON, and the restart clearing them refreshes only one of two generated docs. N6's behaviour graduated to Plan 00402)

- [00398: critical compaction blocked by the idle gate](00398-critical-compaction-blocked-by-the-idle-gate/PLAN.md) - Complete at `ec18062d` (CI evidence at `a7d0fb7b`) + the archiving commit (the input-box gate was UNBOUNDED, not over-sensitive: 20,755 ticks blocked by box-sitting against 281 by the 2s keystroke floor, the longest run ~10h ending at `[urgent]` still blocked; bounded on text STABILITY so a box unchanged for 120s is flushed and the session compacts)

- [00397: niggles ledger eight](00397-niggles-ledger-eight/PLAN.md) - Complete at `92b9bdb4`…`ff26a6ee` + the archiving commit (three entries: N2 resolved as NOT A DEFECT — auto-compaction is healthy and tmux sits outside the container; N1 graduated to Plan 00399; N3 graduated to Plan 00398 — the `not idle` gate suppresses compaction at CRITICAL too)

- [00395: running daemon detects source changed underneath it](00395-running-daemon-detects-source-changed-underneath-it/PLAN.md) - Complete at `f912c15b`…`953f9bd6` + the archiving commit (a daemon upgraded by ANOTHER session kept serving what it loaded at startup; a UserPromptSubmit check re-resolves the venv and compares `.daemon-metadata.json` against the running `__version__`, silent when they match, dormant in self-install mode)

- [00394: failsafe cron coverage starts at first plan write](00394-failsafe-cron-coverage-starts-at-first-plan-write/PLAN.md) - Complete at `9370546f`…`3ffd713c` + the archiving commit (ruled options 1 and 2: a declared `failsafe-recovery` job plus a new SessionStart `failsafe_cron_session_advisor` give every session coverage from its first plan write, not only after issue-sdlc/watchdog establish it)

- [00393: niggles ledger seven](00393-niggles-ledger-seven/PLAN.md) - Complete at `a83593eb`…`ed00e582` + the archiving commit (two entries: N1 graduated to Plan 00394 — the failsafe cron has no session-start coverage; N2 fixed — CI on `main` cancelled its own runs, so 13 of 20 runs died and the release gate's evidence with them)

- [00392: niggles ledger six](00392-niggles-ledger-six/PLAN.md) - Complete at `c7c3126c`…`836164e9` + the archiving commit (one entry, graduated not fixed: the `issue-sdlc` cron has no stand-down mechanism at all, and it turned out to be the SAME mechanism as Plan 00388 rather than a sibling — suppression keys on the literal `FAILSAFE RECOVERY CHECK`)

- [00390: niggles ledger five](00390-niggles-ledger-five/PLAN.md) - Complete at `7e0756af`…`915f168b` + the archiving commit (two entries, both fixed: `normalize_path` let MARKER-LIST order pick a path's root instead of position, and the generated CLAUDE.md announced an inert handler's rule as project policy — which is what left 00386/00389 sitting open on a gate that was switched off)

- [00389: git pull reconciles daemon config and version](00389-git-pull-reconciles-daemon-config-and-version/PLAN.md) - Complete at `263c18f2`…`fece90e2` + the archiving commit (a pull brought in daemon config, handler code or a new version and the running daemon never noticed; advisory only by owner ruling, and it sees an in-session pull only)

- [00388: failsafe marker wiped by other crons in multi cron sessions](00388-failsafe-marker-wiped-by-other-crons-in-multi-cron-sessions/PLAN.md) - Complete at `9370546f`…`3ffd713c` + the archiving commit (ruled approach 2′: cron ticks now carry a daemon-supplied sentinel, so the failsafe suppressor and the declared-cron stand-down both recognise a tick versus a genuine human prompt; a pre-existing agent-composed prompt is the accepted residual)

- [00387: issue sdlc runbook refinements from the first backlog sweep](00387-issue-sdlc-runbook-refinements-from-the-first-backlog-sweep/PLAN.md) - Complete at `377456ac`…`f7fe8e7b` + the archiving commit (a whole-backlog sweep showed three of four untriaged issues were already fixed, so the loop's real output is a closed issue carrying evidence — two new triage checks, a concrete stale-`agent-working` recovery path, and reading a CI run rather than the watcher)

- [00386: startup reconciles stale clone against tracked deployed version](00386-startup-reconciles-stale-clone-against-tracked-deployed-version/PLAN.md) - Complete at `d47ef80a`…`df3670d0` + the archiving commit (GitHub #38: a stale gitignored clone met newer tracked assets and every safety handler was inactive for a whole session; owner ruled detect-and-advise, never self-update)

- [00385: niggles ledger four](00385-niggles-ledger-four/PLAN.md) - Complete at `15300324`…`655fbfbf` + the archiving commit (two entries, both fixed: an untracked canonical home left two tracked docs dead in every fresh clone — a canonical home must be one the reader actually receives; and a plan filed FROM an issue that never named it, so a fix sat untold for three days)

- [00384: daemon asserted cron and autonomous issue sdlc](00384-daemon-asserted-cron-and-autonomous-issue-sdlc/PLAN.md) - Complete at `43984e74`…`f6fc3d34` + the archiving commit (`CronCreate` cannot persist a job — `durable` has no effect — so the daemon declares crons in config and re-asserts them at SessionStart; the declared `issue-sdlc` tick carries ONE open issue from triage to merged-and-closed, with releases still human-gated)

- [00383: transport toggle trusts config over deployed state](00383-transport-toggle-trusts-config-over-deployed-state/PLAN.md) - Complete at `3a58ce16`…`3292cd09` + the archiving commit (`transport on`/`off` decided "already — nothing to do" from the config alone and never read the deployed forwarders, so a project whose config said the relay was off while its forwarders still carried the hot path was told so, exit 0)

- [00382: push force guard misreads flag boundaries](00382-push-force-guard-misreads-flag-boundaries/PLAN.md) - Complete at `0edece84` + the archiving commit (GitHub #37 reported a branch named `...-f-...` denied as a force push; reproducing it exposed the opposite defect the reporter could not see — grouped short flags `-uf`/`-fu`/`-nf` are real force pushes that no release ever blocked. Long and short options now get separate rules: 14 cases, 6 wrong before, 0 after)

- [00381: niggles ledger three](00381-niggles-ledger-three/PLAN.md) - Complete + the archiving commit (one entry, graduated rather than fixed in place: a test class that could not pass alone turned out to be reporting a product defect, which became Plan 00383. The NEXT niggle opens ledger four; SOP in `CLAUDE/PlanWorkflow.md`)

- [00380: worktree reap jammed by daemon own output](00380-worktree-reap-jammed-by-daemon-own-output/PLAN.md) - Complete at `83fe7bf7`…`30583859` + the archiving commit (five worktrees sat unreapable for days with zero commits unmerged to main; four were held by the daemon's OWN generated advisory reading as unsaved work, and the refusal text said "needs a human" when no hook ever blocked `git worktree remove --force`)

- [00379: niggles ledger two](00379-niggles-ledger-two/PLAN.md) - Complete + the archiving commit (five entries, all found by verifying a claim rather than hitting a symptom; shipped two guards — `index-retention-window` at the plan-QA commit gate and `plan-stats-arithmetic` in repo hygiene — each proved by breaking real data, not just fixtures)

- [00378: agent asset ledger guard and backfill](00378-agent-asset-ledger-guard-and-backfill/PLAN.md) - Complete + the archiving commit (the ledger's guard compared the bundled file's digest with a value derived from that same file, so it could never fail; four revisions shipped unrecorded and froze those deployments as `CUSTOMISED`)

- [00377: niggles ledger](00377-niggles-ledger/PLAN.md) - Complete + the archiving commit (the first niggles ledger: eleven small defects recorded the turn they were found, nine fixed here and two graduated — N10 to Plan 00378, N3 to Plan 00376. The NEXT niggle opens a new ledger; SOP in `CLAUDE/PlanWorkflow.md`)

- [00376: pre-upgrade phase with migration and confirm gate](00376-pre-upgrade-phase-with-migration-and-confirm-gate/PLAN.md) - Complete at `2584ee7e4` + the archiving commit (an upgrade said what changed only after changing it. Now a pre-upgrade phase names affected call sites at file:line before anything is installed, a proceed/abort gate works for a non-interactive agent, and a breaking upgrade waits for the owner's approval. Replaces deprecation windows; Plan 00375's rename ships through it)

- [00375: `plan-qa` and `docs-qa` JSON disagree on the severity key](00375-plan-qa-and-docs-qa-json-disagree-on-the-severity-key/PLAN.md) - Complete + the archiving commit (one concept under two names — `docs-qa` emitted `severity`, `plan-qa` emitted `level` — converged on `severity` with no deprecation window, since two live names IS the defect)

- [00374: the global `--project-root` is clobbered by a subparser default](00374-global-project-root-clobbered-by-subparser-default/PLAN.md) - Complete at `05d526be`…`692b32c5` + the archiving commit (`bin/hooks-daemon` refuses to run rather than let the CLI fall back to the caller's directory, but argparse's subparser default silently discarded the anchor it passed, and the anchoring suite asserted the argv rather than the behaviour)

- [00373: drift reached main unseen — merge bypass and QA blind spot](00373-drift-reached-main-unseen-merge-bypass-and-qa-blind-spot/PLAN.md) - Complete at `7a722965`…`016611de` + the archiving commit (a merge resurrected an archived plan folder and four plan-QA findings survived a green QA run, green CI and a release-slate check; both sweeps are now QA tools where any finding fails, and `merge_qa_report` reports what a merge/pull/rebase actually introduced)

- [00372: worktree reap two defects](00372-worktree-reap-two-defects/PLAN.md) - Complete + the archiving commit (a worktree with no commits yet passed every safety predicate vacuously, so a live agent's work was offered for deletion; and the branch delete had never once worked, passing a fully-qualified ref that `git branch -d` rejects)

- [00371: qa acceptance probes detect a stale daemon](00371-qa-acceptance-probes-detect-a-stale-daemon/PLAN.md) - Complete + the archiving commit (the acceptance harness graded whatever code the running daemon loaded at startup, so it could pass a broken tree; a startup source fingerprint now makes every live-dispatch test fail by name on a stale daemon)

- [00370: daemon restart verifier becomes a project handler](00370-daemon-restart-verifier-becomes-a-project-handler/PLAN.md) - Complete + the archiving commit (a handler that only ever fired inside this repository left the shared built-in library and became this repo's own project-handler reference example, with the retired key still validating cleanly in a client config)

- [00369: status line explained command](00369-status-line-explained-command/PLAN.md) - Complete + the archiving commit (every status-line handler now describes its own glyphs, how to read them and what the value means right now, surfaced by `hooks-daemon status-line-explained`)

- [00368: lsp is signal not noise](00368-lsp-is-signal-not-noise/PLAN.md) - Complete + the archiving commit (3,011 language-server errors down to zero with no suppression anywhere: the non-project trees are excluded, pyright is a blocking QA gate, and a session-start checker tells any project in five languages exactly how to silence its own noise)

- [00367: deployed docs in sync with daemon workflow](00367-deployed-docs-in-sync-with-daemon-workflow/PLAN.md) - Complete + the archiving commit (a deployed core doc that told agents a human must approve a step no config key backs is now blocked by the `unenforced-approval-gate` docs-QA check, and both gates became real opt-in keys, default off)

- [00366: supervisor own line follow up](00366-supervisor-own-line-follow-up/PLAN.md) - Complete + the archiving commit (an armed `/goal` pasted mid-turn was never submitted and sat in the input box for eight hours; the supervisor now remembers its own typed line, presses Enter for it at the next lull, holds the text families while it is pending, and the goal cap is a rolling hour rather than a process lifetime)

- [00365: markdown_organization — a declared project at any depth](00365-markdown-organization-nested-vendor-and-existing-file-edits/PLAN.md) - Complete at `a8111e72` + the archiving commit (field report: an `Edit` of an existing `.md` two `vendor/` levels deep was denied with no escape hatch; a `projects:` root now wins at any depth, nested vendor trees strip through, a repo-root-anchored extra pattern matches, and an existing `.md` is never a location violation)

- [00364: v3.63.0 release review follow-ups](00364-release-review-followups-v3630/PLAN.md) - Complete at `0560b5ff`…`b56c2621` + the archiving commit (every non-blocking Step 10 finding fixed: venv-lock misreport, slate check reading a git failure as clean, plan-QA gate spawning `git diff` per plan, bracket-range cost, lint temp dirs, dead pipe_blocker tests; a worktree's hooks reach its own daemon; project handler off priority 20; QA audits and runner work from a worktree)

- [00363: self-matching process watcher blocker](00363-self-matching-process-watcher-blocker/PLAN.md) - Complete at `003f3036` and `8ae8ac61` + the archiving commit (a process probe whose literal pattern is in the calling shell's own argv, and a wait on `$!` after `setsid`, are denied; Rules A and C shipped in v3.63.0, Rule B holds a callout for the next release)

- [00362: client upgrade report — fix all known defects](00362-client-upgrade-report-fix-all-known-defects/PLAN.md) - Complete + the archiving commit (the stability-release ledger: all eight client findings and every defect recorded in a live plan fixed or ruled out, v3.62.1's missing bootstrap assets repaired, full QA 26/26)

- [00361: supervisor worker crash loop visibility and backoff](00361-supervisor-worker-crash-loop-visibility-and-backoff/PLAN.md) - Complete at `da5b7258` + the archiving commit (a worker death is logged with its exit code and source fingerprint, a crash loop is held to a backoff and logged once, and the fallback transitions are logged; verified live)

- [00360: pending release notes holding area](00360-pending-release-notes-holding-area/PLAN.md) - Complete (a plan closes by leaving its callout in `UNRELEASED/release-notes/`, the project-only gate denies a Complete flip without the holding-area criterion, the release folds the callouts in and moves them with an ABORT if any remain, and `release-slate-check` lists them without changing its verdict)

- [00359: the release pipeline checks the slate is clean before it starts](00359-release-slate-clean-gate/PLAN.md) - Complete at `7f0f6f40`…`268dab5b` + the archiving commit (`release-slate-check` runs as Stage 0 of `/release`: HEAD's exact sha must be CI-green, mid-work plans and unlanded branches stop for a human, and `accept-wip` is the only way to proceed over them)

- [00358: a worktree venv can silently test the WRONG source tree](00358-worktree-venv-tests-wrong-source-tree/PLAN.md) - Complete (a test session now refuses to start when the package resolves outside the invoking checkout, naming both paths and the setup script; the `worktree_create` guidance says a fresh worktree has no venv)

- [00357: a ValueError escapes glob expansion and fails a security guard open](00357-glob-expansion-valueerror-escapes-fail-open/PLAN.md) - Complete at `ce95acae` + the archiving commit (`Path.glob` is a generator, so the `ValueError` fired on iteration OUTSIDE the `try` and the quarantine artefact read guard was skipped for the whole tool call; the guard now wraps the consumption, proven by tests that failed pre-fix)

- [00356: secret guard bracket glob false positive](00356-secret-guard-bracket-glob-false-positive/PLAN.md) - Complete (a bracket expression at a token's edge was read as an open wildcard, so an ordinary jq array subscript was denied; fixed and merged by a worktree sub-agent, whose incidental finding shipped as Plan 00357)

- [00355: supervisor announces every keystroke it sends](00355-supervisor-announces-every-keystroke-it-sends/PLAN.md) - Complete at `e105530e` + the follow-on supervisor commits and the archiving commit (the ESC injected to flush a stalled compaction was silent; every keystroke the supervisor sends now raises the status-line banner on the tick that sends it, and repeats collapse to a tally like `esc (20), compact (15)`)

- [00354: docs qa stale counterpart index](00354-docs-qa-stale-counterpart-index/PLAN.md) - Complete at `82bbd550`…`644ba92c` + the merge commit (the EDIT path reused every COUNTERPART index record without revalidating `mtime_ns`/`size`, so `duplicate-block` cited spans whose content had moved or gone and missed duplicates against files changed since the last sweep; `quote-source-stale` shared the shape, because the dividing line is the stage rather than the check)

- [00353: registry option injection clobbers compiled attributes](00353-registry-option-injection-clobbers-compiled-attributes/PLAN.md) - Complete at `883990ea` + the merge commit (the registry assigns each config option to `self._<key>` AFTER `__init__`, so `pipe_blocker`'s compiled `extra_whitelist` was overwritten with raw YAML strings and every piped command raised out of `matches()` — failing open, which silently disabled the whole handler for as long as the option was set)

- [00352: agent branches outlive their worktrees](00352-agent-branches-outlive-their-worktrees/PLAN.md) - Complete at `f6f1069c`…`f587a7f0` + the archiving commit (a branch whose worktree had already gone was invisible to `worktree-reap`, which enumerates from `git worktree list`; `--reap-branches` reports and prunes them)

- [00351: permission test skips everywhere including non root ci](00351-permission-test-skips-everywhere-including-non-root-ci/PLAN.md) - Complete at `b4a5226b`…`065f9610` + the archiving commit (a `skipif` guarded on `Path("/").stat().st_uid == 0` asks who OWNS `/` rather than who is running — constant `True`, so the test had never executed anywhere)

- [00350: ci builds the relay binary so transport gates run](00350-ci-builds-the-relay-binary-so-transport-gates-run/PLAN.md) - Complete at `5dc7bce1` + the archiving commit (14 transport gates skipped in CI because `untracked/bin/hooks-relay` is a gitignored artefact no runner had; CI now builds it, deliberately uncached)

- [00349: agent worktrees accumulate unreaped](00349-agent-worktrees-accumulate-unreaped/PLAN.md) - Complete at `ae4794a7`…`f2167f20` + the archiving commit (21 stale `agent-*` worktrees; the reap took `git worktree list` from 22 lines to 7, with 6 refused because a rebased commit that already landed is indistinguishable from one that did not)

- [00348: project context leaks across test files](00348-project-context-leaks-across-test-files/PLAN.md) - Complete at `b8fc7c23`…the fixing commit (four test files patched `ProjectContext.daemon_untracked_dir` while an autouse fixture already had, and the two unwound in the wrong order — leaving the fixture's `tmp_path` on the singleton so an unrelated file failed next, accusing correct code)

- [00347: handlers raise on unstattable paths](00347-handlers-raise-on-unstattable-paths/PLAN.md) - Complete at `f17fabcd`…`c731add6` + the gate and archiving commit (pathlib does not ignore EACCES, so a caller-supplied path behind an unreadable parent RAISED and the guard silently stopped applying on the client default; the fallback is now a required argument because no single value is safe — `write_clobber_guard` needs `True`, `comment_size` `False`, `plan_qa_edit` `None`)

- [00346: the QA venv ignores uv.lock](00346-pin-qa-toolchain-versions/PLAN.md) - Complete at `2de920a3`…`f8e852a1` + the archiving commit (the lockfile was committed and CI-gated while every provisioning path resolved `pyproject.toml` against PyPI instead; locking them fixed a live CI failure — `Format (black)` had been red on main because CI's floating black disagreed with the tree)

- [00345: harness payloads for shell and call syntax tests](00345-harness-payloads-for-shell-and-call-syntax-tests/PLAN.md) - Complete at `b34ab4cd`…`23fb248f` + the archiving commit (94 → 199 of 228 dispatchable blocks now run automatically, and every remaining skip carries a reason a reader can act on)

- [00343: flip the plan QA commit gate from warn to block](00343-plan-qa-commit-gate-warn-to-block/PLAN.md) - Complete at the delivery + archiving commits (a 253-commit replay found 18 would-be denials of which 7 blamed a commit for plan-tree state it never touched; six checks narrowed to BLOCK only what a commit introduced, replay then 11 denials with zero false positives, and the gate flipped to `block`)

- [00342: prose guard does not reach stop handlers](00342-prose-guard-does-not-reach-stop-handlers/PLAN.md) - Complete at the delivery + archiving commits (the prose guard now scopes by base class and carries a Stop axis whose predicate is the marker SIDE EFFECT — `_denies()` would have passed vacuously; quoting a frozen phrase no longer arms cron suppression, and the unquoted residue is asserted as a recorded limit rather than left implicit)

- [00341: plan status header rots behind shipped work](00341-plan-status-header-rots-behind-shipped-work/PLAN.md) - Complete at `9a0bf7a8` + the archiving commit (a single ticked box now falsifies a `Not Started` header, and shipping `src/` code for a plan named in the commit SUBJECT does too; the subject scoping came from a 250-commit replay that exposed a 25% false-positive shape argument had missed)

- [00340: release review followups v3621](00340-release-review-followups-v3621/PLAN.md) - Complete at `6d0aad13`…`c9dfd4a8` + the archiving commit (the v3.62.1 review's non-blocking remainder: a real `/model` picker confirmed the supervisor's blind Enter persists a modal's default, so a resubmit now follows its own escape within 2s)

- [00338: deployed skill tree invisible to review](00338-deployed-skill-tree-invisible-to-review/PLAN.md) - Complete at the archiving commit (the `.claude/.gitignore` pattern is anchored to `/hooks-daemon/`, so the 21-file deployed skill tree is tracked like its five siblings; both directions pinned by tests, and source-to-deployed drift is now a check rather than an accident)

- [00337: stop hook, human-input marker and failsafe cron retune](00337-stop-hook-human-input-cron-retune/PLAN.md) - Complete at `ea03f597`…`51e3694a` + the archiving commit (guidance states the consequence, not just the mechanism; `[awaiting-human]` anchored to the declaration position; the failsafe cron backs off to a 4h cap only when nothing is owed. The DENY-rate classification is Plan 00344)

- [00330: hooks daemon skill surface coherence](00330-hooks-daemon-skill-surface-coherence/PLAN.md) - Complete at `bf5da1f5`, `59b11a0a` and `f458057e` + the archiving commit (`optimise` scores every registered handler by a per-handler relevance declaration, one `housekeeping` invocation runs the full pass in a ruled order, the skill routes eight subcommands and documents the rest, and a gate fails when the skill surface drifts from the registry, CLI or schema)

- [00339: supervisor injection lands unsubmitted](00339-supervisor-injection-lands-unsubmitted/PLAN.md) - Complete at `e98c19e4` + the archiving commit (probing a real TUI refuted the assumed mechanism: the trigger is Claude Code's paste detection on a large burst, inside which a carriage return is a literal newline, so the injection is now bracketed-paste framed)

- [00336: upgrade path residual findings](00336-upgrade-path-residual-findings/PLAN.md) - Complete at `c85d5e90`…`788ce6c8` + the archiving commit (config preservation now diffs against a true old-version baseline; `HOOKS-DAEMON.md` regenerated on both upgrade paths instead of never; 17 shipped commands our own `project_containment` denied moved in-repo, found by driving the doc corpus through the live handler)

- [00335: heredoc receiver policy and review followups](00335-heredoc-receiver-policy-and-review-followups/PLAN.md) - Complete at `745ff9c5` + the archiving commit (inverting the quoted-heredoc exemption to an allowlist of data sinks closed a fourth executor bypass found by probing, the word-expansion family recorded as unclosable, and the `jq` over-block in one change)

- [00334: core doc templates for client projects](00334-core-doc-templates-for-client-projects/PLAN.md) - Complete at `4e78f7c9` + the archiving commit (daemon guidance named client documents no install path created, so a client enforced a workflow whose documentation did not exist; ships three genericised core documents deployed DAEMON-owned beside a seed-once CLIENT-owned override, each gated on the subsystem that NAMES it, and replaces the hand-maintained citation list with a scan)

- [00329: post upgrade truth changes report bloat](00329-post-upgrade-truth-changes-report-bloat/PLAN.md) - Complete at `162efcc6`, `cc33c4ce`…`ddeb7cee` + the archiving commit (the post-upgrade `check-truth-changes` and `check-config-migrations` output was truncated by Claude Code's failure-path limit, so most entries never reached the agent; both now print a bounded summary and write the full report to a file, superseded chains collapse to the current truth, and the remainder is chunked by topic into disjoint subagent briefs)

- [00252: guards for premises no write-time hook sees](00252-guards-for-premises-no-write-time-hook-sees/PLAN.md) - Complete at `772ef675`, `6c9a6f6f` and `7b94bac3` + the archiving commit (the test suite runs in a hermetic git environment, and the secret-term guard scans staged content and `gh` bodies at commit time; client-mode verified)

- [00242: Terminal handlers are a flawed primitive](00242-terminal-handlers-are-a-flawed-primitive/PLAN.md) - Complete at `ab3cab93`…`8804d561` + the archiving commit (terminality is now a property of the DECISION: an ALLOW never ends the chain and a DENY may, with PermissionRequest the one per-event opt-in; collect-all violations ships behind `daemon.chain.collect_all_violations`, default off, measured at ~2 ms; side effects roll back on a deny)

- [00189: WorktreeCreate daemon-down raw-path completion](00189-worktree-create-daemon-down-raw-path-completion/PLAN.md) - Complete at `adb82013` + the archiving commit (a `raw_stdout` forwarder with the daemon down writes nothing to stdout, exits non-zero and puts its diagnostic on stderr, generalised over the event flag so every raw-stdout event inherits it)

- [00159: Status Writers Thread-Safe Tmp Naming](00159-status-writers-thread-safe-tmp-naming/PLAN.md) - Complete at `144d8dbb` + the archiving commit (all nine pid-keyed atomic temp names replaced by `utils/temp_names.unique_temp_path`, pid + thread ident + random token, with a concurrency test and a grep guard; the supervisor `stdin_fd` narrowing was found already fixed)

- [00333: no writes outside project root](00333-no-writes-outside-project-root/PLAN.md) - Complete at `bfe6e61a`…`75572df4` + the archiving commit (every path guard treated a failed absolute-to-relative conversion as allow, so `/tmp/notes.md` was silently permitted while `/workspace/notes.md` was denied; adds a deny-by-default containment guard over the Write/Edit and Bash surfaces, `untracked/scratch/` as the sanctioned location, and migrates the acceptance-test corpus off `/tmp`)

- [00332: docs qa vendor truth per project](00332-docs-qa-vendor-truth-per-project/PLAN.md) - Complete at `116207c7` + the archiving commit (a monorepo sub-project's `layout.vendor_dirs` never reached docs QA, which was handed one flat set from the ROOT block; the vendored-path predicate is now resolved per-path against the owning project, longest root winning)

- [00327: hooks contract refresh audit](00327-hooks-contract-refresh-audit/PLAN.md) - Complete at `8246f7f0` + the archiving commit (the vendored hook contract re-audited against Claude Code 2.1.263 with no drifted claim, `META.json` re-pinned, `contract_staleness` proven silent, and the manual refresh steps replaced by a `hooks-daemon contract-status` verb)

- [00319: supervisor release review followups](00319-supervisor-release-review-followups/PLAN.md) - Complete at `5ad0d539` and `1c00aced` + the archiving commit (all ten supervisor findings and six acceptance-run observations closed; the budget detector distinguishes delivered from quoted budget text structurally; every BLOCKING acceptance test carries a structured payload the contract test drives through the real handler)

- [00295: v3.57.0 release review followups](00295-v3570-release-review-followups/PLAN.md) - Complete at `420735b3` + the archiving commit (all 26 v3.57.0 review findings fixed across three tiers: the fail-open lint skip-path and docs QA symlink gaps, transport probe orphan kill, `layout` path matching, `explain-handler --list`, the shared docs QA walk, and the acceptance-playbook drift)

- [00311: v3.59.0 release review followups](00311-v3590-release-review-followups/PLAN.md) - Complete (all five v3.59.0 review findings dispositioned with tests at `a618ccef`, including a real `git rm --cached --pathspec-from-file` disclosure route closed and dispatch_declaration honouring a configured plan directory)

- [00293: tool inventory disable and token savings](00293-tool-inventory-disable-and-token-savings/PLAN.md) - Complete (`source_disable`, the transcript analyser, `tool-report` and the advisory shipped in v3.57.0 and are dogfooded here; the one open item, a `/context` spot check in a fresh interactive session, is a one-off handed to the owner)

- [00205: destructive git synonym respellings](00205-destructive-git-synonym-respellings/PLAN.md) - Complete at `48f1489b` + the archiving commit (`git push origin +main:main` and `git update-ref -d refs/heads/<name>` denied under the rule IDs of their porcelain equivalents; the other seven rules have no single ordinary synonym, recorded in the synonym-axis evasion suite)

- [00168: Supervisor Compaction Injection Not Firing](00168-supervisor-compaction-injection-not-firing/PLAN.md) - Complete (NOOP-reason logging, the ranked-hypothesis fixes and the supervisor indicator shipped; the staged red-band dogfood is answered by the live decision log, which names every deferral gate and shows `/compact` firing)

- [00117: Enable ask_user_question_blocker (dogfood → default-on)](00117-ask-user-question-blocker-default-on/PLAN.md) - Complete at `22d32706` + the archiving commit (the shipped default flipped on with its regression test, after the dogfood period surfaced no false positives)

- [00166: Supervisor Multi-Terminal Session Isolation](00166-supervisor-multi-terminal-session-isolation/PLAN.md) - Complete (session-scoped signal load/consume fixed the cross-terminal `continue`, released in v3.42.0; the owner's two-terminal witness is recorded at `26e4a71f`, and Plan 00160's Phase 3 was delivered here)

- [00331: vendor dirs config is inert](00331-vendor-dirs-config-is-inert/PLAN.md) - Complete at `6b4fa867`…`ba7269d5` + the archiving commit (`layout.vendor_dirs` was a facade with zero production consumers, so declaring one did nothing; every reader now routes through it, resolved from the file's owning project)

- [00250: CI must actually run the acceptance gates it calls blocking](00250-ci-runs-the-blocking-acceptance-gates/PLAN.md) - Complete at the warm-up commit + the archiving commit (CI now runs the blocking acceptance gates; the last flake, probe #144, was a Swift toolchain cold-start exceeding the lint budget, fixed by warming `swiftc` before the tests rather than widening the budget, and confirmed green on all three interpreters)

- [00110: Python Interpreter Discovery — DRY Consolidation & Latest-Always Policy](00110-python-discovery-dry-consolidation/PLAN.md) - Complete (interpreter discovery consolidated into one helper with a latest-always policy; the `UNRELEASED/` post-upgrade task carries the operator-facing change. Closed on the ruling that a release is never part of a plan's definition of done)

- [00102: Hook Executable-Bit Defense](00102-hook-exec-bit-defense/PLAN.md) - Complete (multi-tier defence against hooks losing their executable bit, every criterion verified against its named test; closed on the ruling that a release-time acceptance gate is not a plan criterion — the probes are on main)

- [00328: human model choice cannot be read from keystrokes](00328-human-model-choice-cannot-be-read-from-keystrokes/PLAN.md) - Complete at `c4e22ac0`…`dd7f43f3` + the archiving commit (the picker types no text a parser can read, so the restore now arms only on Claude Code's OWN downgrade record and the keystroke-recognition channel is deleted)

- [00326: remote docs vendoring and staleness](00326-remote-docs-vendoring-and-staleness/PLAN.md) - Complete at `43cf91a0` through `ef342df4` (upstream docs vendored as markdown carrying provenance frontmatter, with a `fidelity` field that separates a citable corpus from a cache; four handlers gate writes and commits, route `WebFetch` to the local copy, and report staleness)

- [00324: skill invoke scripts never referenced](00324-skill-invoke-scripts-never-referenced/PLAN.md) - Complete (four skills kept 52-317 lines of procedure in an `invoke.sh` their SKILL.md never named, so every invocation ran on the summary and two of them discarded the caller's arguments)

- [00323: optimise checklist names retired handlers](00323-optimise-checklist-names-retired-handlers/PLAN.md) - Complete (the config-optimisation checklist scored four handlers Plan 00237 deleted, so a fully-configured project could never exceed 25/29 and was told to enable handlers that do not exist)

- [00322: post upgrade optimise deferral and client noise](00322-post-upgrade-optimise-deferral-and-client-noise/PLAN.md) - Complete (the mandatory post-upgrade config-optimisation review deferred itself to "your NEXT Claude Code session" and was duly filed as optional; it now claims the current session and lives at `/hooks-daemon optimise`)

- [00321: injected goal has no retraction path](00321-injected-goal-has-no-retraction-path/PLAN.md) - Complete (the supervisor could set the `/goal` slot but nothing could clear it; adds a no-payload `.goal-clear` trigger, a supervisor-typed `/goal clear`, and a `hooks-daemon clear-goal` CLI for the already-empty-ledger case)

- [00320: stale goal intent sidecar on retirement](00320-stale-goal-intent-sidecar-on-retirement/PLAN.md) - Complete (a retired goal outlived its ledger entry and kept challenging session stop; the sidecar is now retracted when the ledger empties, and the trigger is anchored to the project root)

- [00318: supervisor audit via status line banner](00318-supervisor-audit-via-status-line-banner/PLAN.md) - Complete at f818727b (the audit trail was an INJECTED chat line costing a model turn and permanent context for a notice only the human needs; it is now a 30s self-counting-down status-line banner that no longer waits for an idle session, with decision.log keeping the full record)

- [00317: supervisor host thin shim](00317-supervisor-host-thin-shim/PLAN.md) - Complete at c3eb83b2 (typed-command recognition moved worker-side via a fail-open RawInputTap; Ctrl+C byte-swallow audited as the one justified host-side stay; hot-reload live-confirmed — a recognition change now ships mid-session via worker reload alone)

- [00316: manual model choice must win](00316-manual-model-choice-must-win/PLAN.md) - Complete at 07871229 (a typed /model opus was fought by the auto-restore because the 120s manual window expired during a busy spell before the sidecar ever reported the switch; the manual note is now a latch consumed by the first matching reading and the daemon marker is written as soon as a session id exists — live-confirmed: no restore, no downgrade flag)

- [00315: hidden agent budget detection](00315-hidden-agent-budget-detection/PLAN.md) - Complete at 0ee38866 + 74f3405e (BUDGETS.md catalogue of opaque per-session budgets with source-of-truth honesty; generic budget_exhaustion_detector PostToolUse advisory with mandatory prominent user reporting and an untracked occurrence ledger; live dogfood closed a self-feeding-loop false-fire the same day)

- [00314: failsafe cron suppression marker never arms](00314-failsafe-cron-suppression-marker-never-arms/PLAN.md) - Complete at `923fd583` + the archiving commit (marker-write outcome now recorded in stop-events.jsonl, so a non-arm is diagnosable from disk; 16 live `marker_written: true` records closed the dogfood task)

- [00313: venv resolver cross-view reuse](00313-venv-resolver-cross-view-reuse/PLAN.md) - Complete at 3d71ff84, shipped in v3.59.0 (slug-mismatched `venv-*` candidates are now ineligible in the metadata and scan fallback resolution steps, so host and container views of the same repo each build their own venv; bash resolvers inherit via the Python SSOT)

- [00312: supervisor ctrl c double press guard](00312-supervisor-ctrl-c-double-press-guard/PLAN.md) - Complete at 5242b58f (lone 0x03 swallowed with a visible status hint, rapid second press always forwarded; both halves live-confirmed by owner — single accidental press killed nothing, deliberate spam shut the session down)

- [00310: plan readme completed row ageout](00310-plan-readme-completed-row-ageout/PLAN.md) - Complete (Completed rows now age out: main README retains the 30 highest-numbered; older rows archived verbatim in Completed/README.md, enforced by test_plan_index_navigability.py)

- [00309: lint on edit per language timeout](00309-lint-on-edit-per-language-timeout/PLAN.md) - Complete at 373db1f9, merged at 6ca8bf79 (per-language `options.timeouts.<Language>` for lint_on_edit; fail-open kept, fired timeouts now name the language, budget and config key)

- [00308: post upgrade config optimisation autorun](00308-post-upgrade-config-optimisation-autorun/PLAN.md) - Complete at 022dbcea (merged) (/optimise promoted as the canonical config-optimisation step with manifest-diff + run recording; upgrade/install flows invoke it with `--skip-config-optimisation` opt-out; `config_optimisation_reminder` SessionStart safety net)

- [00307: subagent file based report handoff](00307-subagent-file-based-report-handoff/PLAN.md) - Complete (dispatch_declaration + subagent_report_size_blocker handlers, both enabled by default; three live probe runs proved RED truncation, GREEN blocked+re-routed, third-run full convention compliance; owner called time on passive multi-session soak)

- [00306: secret bash mention overbroad matching](00306-secret-bash-mention-overbroad-matching/PLAN.md) - Complete at 49befa8b (secret_file_guard Bash-mention false positives fixed, `git rm --cached` exempted, plus four same-subsystem review findings)

- [00305: v3580 release review followups](00305-v3580-release-review-followups/PLAN.md) - Complete at 5fd91df3 + 277a47bd (v3.58.0 deferred review findings: mock.patch removed from shipped CLI, {REPO_ROOT} placement validators, absolute secret-list degrade surfaced; playbook drift fixed incl. secret_file_guard bracket false positive and pipe_blocker quoted-argument producer attribution)

- [00304: degraded mode fail open and visibility](00304-degraded-mode-fail-open-and-visibility/PLAN.md) - Complete at the merge + archiving commits (php-qa-ci canary blocker: null legacy key tolerated, destructive-git safety net while degraded, degradation visible on status/check/config-validate)

- [00302: zero absolute paths config audit](00302-zero-absolute-paths-config-audit/PLAN.md) - Complete at `5bf8b8a6`/`b8c280a6` + the archiving commit (shared repo-relative validator across all path-typed config, fail-open runtime resolvers, documented exemptions, `{REPO_ROOT}` canonical token)

- [00301: monorepo single config hard cutover](00301-monorepo-single-config-hard-cutover/PLAN.md) - Complete at `aa914471`/`906eed45` + the archiving commit (owner-ruled hard cutover: alias hard-error, single test_dir anchoring, per-project `layout:` with DRY aggregation helpers, REPO/PROJECT `workspace_scope` taxonomy)

- [00299: multi plan goal support](00299-multi-plan-goal-support/PLAN.md) - Complete (goal ledger renders a combined goal line across every In-Progress plan; single-plan behaviour unchanged)

- [00298: failsafe cron blockage cadence](00298-failsafe-cron-blockage-cadence/PLAN.md) - Complete (blocked-on-human marker suppresses failsafe-cron ticks at zero token cost; every failure path fails open)

- [00297: supervisor drop anchor safety net](00297-supervisor-drop-anchor-safety-net/PLAN.md) - Complete at 4be5bbef (read-back-verified DROP ANCHOR forces Fable to low effort, with retry/escalation and ESC interrupt; observed firing live)

- [00296: monorepo workspace resolver](00296-monorepo-workspace-resolver/PLAN.md) - Complete at 9 merge commits + the archiving commit (one shared `Workspace`/`ProjectRegistry` resolver, declared-or-root `projects:` config, five handlers routed through it, monorepo detector advisory, degradation surfaced in `check`)

- [00294: relay transport safe toggle and reenable](00294-relay-transport-safe-toggle-and-reenable/PLAN.md) - Complete at `17f9446e` + the archiving commit (one-command verified auto-reverting `transport on|off|status`; relay dogfood re-enabled here via the toggle; canary run 5 proved client parity incl. client-side relay build)

- [00292: codex cli dual host research](00292-codex-cli-dual-host-research/PLAN.md) - Complete (research-only, 9-agent Sonnet workflow: Codex CLI hooks are verdict-based but cover only shell/apply_patch/MCP calls today; 6 of our 31 wired events have any counterpart; recommendation in FINDINGS.md — host-adapter + verdict degradation, deferred until Codex Edit/Write hook coverage lands)

- [00291: upgrade path hardening and guarded branch install](00291-upgrade-path-hardening-and-guarded-branch-install/PLAN.md) - Complete at `af8dc453`…`7f0e7ae5`, merged at `f0896ced` + the archiving commit (php-qa-ci canary findings fixed: fresh-clone `upgrade_version.sh` no longer hard-fails, UNRELEASED manifests are visible to the post-upgrade checks, the old config is not silently retained, `v`-prefixed versions parse; plus the owner-ruled guarded, loudly-warned, first-party-only branch-install route, with Layer 2 anchored at `PROJECT_ROOT` and `init.sh` following the PID file into the runtime dir)

- [00290: rust socket relay forwarder](00290-rust-socket-relay-forwarder/PLAN.md) - Complete at `54422e79` + the archiving commit (opt-in `daemon.transport` relay: per-event Unix sockets + std-only static Rust relay, measured 4.344 ms p50 vs 34.1 ms baseline; stop/subagent-stop excluded to keep the exit-2 contract; dogfooded live in this repo)

- [00289: docs gold standard zero findings](00289-docs-gold-standard-zero-findings/PLAN.md) - Complete at `671b6eb7` + `01312f29` + the archiving commit (whole-repo `docs-qa --sweep` driven from 34 advisories to zero: two checker bug fixes, a new `scope_exclude_globs` corpus exclusion, a live-template link fix, root `CLAUDE.md` `@`-import conversion, module-doc thinning/promotion, and the `release-agent.md` duplicate)

- [00288: project-layout config SSoT](00288-project-layout-config-ssot/PLAN.md) - Complete at `3aa68a72`…`e8dea14b` + the archiving commit (top-level `layout:` block and `ProjectLayout` facade as the single access API for directory truths)

- [00287: docs-qa pre-release punch list](00287-docs-qa-prerelease-punch-list/PLAN.md) - Complete at `94c41f61` (F1-F4 + N1 findings from the Plan 00284 post-completion review fixed; sweep re-verified at the 34-advisory baseline)

- [00286: plan-qa staged status/location coherence](00286-plan-qa-staged-status-location-coherence/PLAN.md) - Complete at `c7633e3f` + the archiving commit (adds the `archived-status-coherence` commit-gate check reading STAGED blobs, catching the git-mv-stages-rename-not-edits sequence that briefly landed Plan 00284 archived as In Progress)

- [00285: skill bootstrap reexec breaks sibling source](00285-skill-bootstrap-reexec-breaks-sibling-source/PLAN.md) - Complete at `1ffb5e4a` + `798a5bc2` (self-bootstrap re-exec broke `$(dirname "$0")` sibling sourcing; fixed via re-exec-proof `DAEMON_DIR` + an `audit_shell.py` guard)

- [00284: documentation SSoT enforcement](00284-documentation-ssot-enforcement/PLAN.md) - Complete at `674f6a11` + slices through `7f34718c` (R1–R13 ruleset in `CLAUDE/DocumentationStrategy.md`, docs_qa enforcement + agent + skill, repo sweep 168 → 34 advisories)

- [00283: standing-auth cadence + supervisor-typed channel](00283-standing-auth-cadence-supervisor-channel/PLAN.md) - Complete at `faf4fae0` + the archiving commit (bounded reinforcement cadence + opt-in ccy-supervisor-typed channel for `standing_authorisations`, plus a shared `utils/ccy_supervisor` liveness util)

- [00282: generate-docs null-priority crash](00282-generate-docs-null-priority-crash/PLAN.md) - Complete at `86ca861a` + the archiving commit (both doc generators aborted with a NoneType-vs-int sort crash when a handler config omitted `priority:`; fixed via a shared `resolve_priority` helper across both generators and the `registry.py` guard, plus CLI traceback logging and two-handler regression tests)

- [00281: flag cleaning compaction on downgrade](00281-flag-cleaning-compaction-on-downgrade/PLAN.md) - Complete at `5580d9a7` + `6594dbad` + the archiving commit (supervisor fires an opt-in, gated, armed `/compact` on a REPEATED downgrade so the cleaned context stops re-tripping the classifier and the model-restore sticks; 🧽 audit glyph, dogfood-enabled here, default OFF for clients)

- [00279: generic agent install subsystem](00279-generic-agent-install-subsystem/PLAN.md) - Complete at merges `6679da75` + `3abbc809` + the archiving commit (first-class daemon-shipped agent deployment: version + md5 ledger, customisation detection that never clobbers, config-gated deploy/remove lifecycle, `hooks-daemon agents` CLI; payloads: plan-dedupe scout migration + the opus-security quarantine agent v1.1.0)

- [00275: github auto-close keyword blocker](00275-github-auto-close-keyword-blocker/PLAN.md) - Complete at merge `2bdafe05` (PreToolUse guard denying GitHub auto-closing keyword references in git commit/merge/tag and `gh pr` messages, inline or via `-F`/`--body-file`; enabled by default, `MUST_AUTO_CLOSE_BECAUSE` hatch)

- [00278: model-downgrade resilience](00278-supervisor-effort-restore-on-model-downgrade/PLAN.md) - Complete at `f0a9dc33` + `864c9cc4` + the archiving commit (supervisor recovers a fable→opus downgrade via context-sidecar detection plus coupled effort/model auto-restore; opt-in prevention surfaces steer security-flavoured work to an Opus subagent)

- [00277: release acceptance findings v3 55 0](00277-release-acceptance-findings-v3-55-0/PLAN.md) - Complete at `ebf7016a` + the archiving commit (all v3.55.0 gate findings closed: per-session block_once with session-attributed HandlerDecisionRecord, isolation-advisor test precondition, lint-clean error-hiding samples, validate_eslint_on_write deny branch verified live in the client fixture)

- [00276: goal stack concurrent tracking](00276-goal-stack-concurrent-tracking/PLAN.md) - Complete at merge `74fa6e50` + the archiving commit (daemon-side goal ledger: every emission recorded, displacement advisory, Stop-time defence naming all still-live ledgered plans; live-verified by the production ledger's six-emission displacement history)

- [00274: skill opportunity detector](00274-skill-opportunity-detector/PLAN.md) - Complete at the archiving commit (transcript mining → redacted digest → report embedding a judging rubric; an in-session subagent judges it — the model shell-out was removed per Decision 9; TTL-gated SessionStart advisory, report-only, ships disabled upstream)

- [00273: hook input payload validation](00273-hook-input-payload-validation/PLAN.md) - Complete at merge `e0f3dee9` + review fold `02957cb4` (input_contract QA check over the daemon's AST-derived read surface vs vendored input examples; Phase 2 runtime validation ruled NO-GO; Phase 3 channel question answered sentinel-free from transcript attachment typing — both SessionStart channels kept, each serving its own audience)

- [00272: secret file read blocker](00272-secret-file-read-blocker/PLAN.md) - Complete at merges `4c7c5e53` + `0419b22a` + the archiving commit (deny-by-default `secret_file_guard`, `secret-meta` metadata helper, hygiene advisory, no escape hatch; read-route research classifies every route (b)/(c)/(d), class-(d) residuals closed only by OS-level controls)

- [00271: hook contract alignment](00271-hook-contract-alignment/PLAN.md) - Complete at merge `18d35ba2` + the commit that archives it (DBF-first: vendored hook contracts + network-free `hook_contract` QA check landed RED against 59 findings, all 9 load-bearing drifts fixed, allowlist burned to 29 reasoned KEPT gaps; follow-ups in Plan 00273)

- [00116: CLAUDE.md Token Compression via Stateful Progressive Disclosure](00116-claude-md-token-compression/PLAN.md) - Complete at `ba8860ed` + the archiving commit (two-tier injected block live at 63.6% shrink; 46 handlers on Rule/DisclosureTracker; block-report data-driven promotion; explain-rule CLI+skill)

- [00269: supervisor goal message injection](00269-supervisor-goal-message-injection/PLAN.md) - Complete at merge `78665b51` + the archiving commit (goal_injection handler + inject-goal CLI + supervisor typing branch; live-verified by six armed-supervisor /goal injections and an on-demand CLI injection)

- [00268: verification-result enforcement and the Ansible/YAML lint gap](00268-verification-result-enforcement-and-ansible-lint-gap/PLAN.md) - Complete at `24b4fb47` + `d3ebf1ba` (Ansible YAML strategy for `lint_on_edit`, the `verification_result_gate` verifier→mutator handler, and the `staged_lint_gate` commit-time backstop; blanket `;` → `&&` enforcement deliberately rejected)

- [00270: bash safe mode forcer](00270-bash-safe-mode-forcer/PLAN.md) - Complete at merge `0f96b7ea` + the commit that archives it (opt-in `bash_safe_mode` handler enforcing `set -e`/`-o pipefail` preludes on multi-statement Bash invocations; shared `utils/bash_flags.py` scanner with an end-of-options guard, `verification_result_gate` refactored onto it; code-reviewed, dogfooded warn-mode scoped to mutator sequences)

- [00267: Worktree seeding and config suggestions](00267-worktree-seeding-and-config-suggestions/PLAN.md) - Complete at `79cd6fc6` + the commit that archives it (a fresh worktree now carries the project's git-ignored local files, with `check-worktree-seed` reporting drift)

- [00265: static type safe handler results](00265-static-type-safe-handler-results/PLAN.md) - Complete at `6fc2db3a` + the commit that archives it (an undeliverable decision is now unwritable, not merely detectable: per-event bases narrow `handle()` once and all 84 handlers inherit it; a shipped example whose `SessionStart` refusal had never blocked anything was found and fixed en route)

- [00209: field feedback — daemon self-observability](00209-field-feedback-daemon-self-observability/PLAN.md) - Complete (verdict log + `hooks-daemon verdicts`, verified against a live daemon; Phase 3's investigation then found 15 phantom handlers in the shipped config template and extended the QA guard that could not see them)

- [00263: an escaped quote made the bash tokeniser invent a write target](00263-bash-tokeniser-escaped-quote-phantom-targets/PLAN.md) - Complete at `0e99b260` (non-POSIX `shlex` left escaped quotes unprocessed, exposing quoted text as live shell; fixed with `posix=True`)

- [00257: the protected ref nobody qualified, and a QA gate that fails during releases](00257-delete-branch-protected-ref-ambiguity-and-release-qa-deadlock/PLAN.md) - Complete (protected ref resolved once before any proof; release-abort deadlock closed by naming the abort route)

- [00262: QA runs are not isolated from each other](00262-qa-runs-are-not-isolated-from-each-other/PLAN.md) - Complete at the commit that archives it (both QA entry points now share one `flock` and refuse a second run rather than race; a contended run made a GATING verdict unreliable in both directions)

- [00261: `Write` clobbers an existing file nobody read](00261-write-clobbers-unread-file-guard/PLAN.md) - Complete at the commit that archives it (a `Write` destroyed a tracked 58-line journal here, caught only by an ADVISE-level rule that happens to cover journals; `write_clobber_guard` tracks READS not sizes, because the clobbering write GREW the file)

- [00260: the Bash write side-door, and a handler that under-describes its own rule](00260-bash-write-side-door-and-stream-editor-guidance/PLAN.md) - Complete at `5094526e` (linters now check Bash-AUTHORED files, closing the heredoc/redirect write side-door past the Write/Edit content guards)

- [00259: block artefact publishing by default](00259-block-public-artefact-publishing-by-default/PLAN.md) - Complete at the commit that archives it (the `Artifact` tool mints a claude.ai URL outside the repository and was the one disclosure path with no guard; blocked by default, `action: "list"` still allowed, and deliberately NO agent-side escape hatch — verified live, not just by unit test)

- [00256: docs consistency round, found by the v3.54.0 release](00256-docs-consistency-round-for-v3540-release/PLAN.md) - Complete at `3ff4078e` + `4e064e15` (eight untrue doc assertions found by release gates; durable half is the `unreleased-manifest-date` guard)

- [00255: bare refnames outside branch_safety](00255-bare-refname-ambiguity-outside-branch-safety/PLAN.md) - Complete at the commit that archives it (the filed cosmetic bug, plus a worse one the sweep found: an ambiguous base flipped the merged verdict; guard added for the checkable half)

- [00254: delete-branch must re-check a tip it proved](00254-delete-branch-tip-recheck-before-delete/PLAN.md) - Complete at `55dc8e1a` + the commit that archives it (a moved tip, and a same-named tag that made the proof describe the wrong object)

- [00253: Plan 00249 review findings](00253-plan-00249-review-findings/PLAN.md) - Complete at `c2a62f84` + the commit that archives it (six peer-review findings, all re-verified by execution before any fix)

- [00251: tdd_enforcement needs an exclusion escape and a declarable test root](00251-tdd-enforcement-exclude-paths-and-test-roots/PLAN.md) - Complete at `35b9d4e4` + the commit that archives it (field report, one finding of three misdiagnosed; `exclude_paths` on the two handlers Plan 00150 deferred, plus `test_path_map` so a project declares a test root instead of exempting it)

- [00249: delete-branch crashes on a branch merged into main but ahead of its own upstream](00249-delete-branch-merged-but-unpushed/PLAN.md) - Complete at `a74b0489` (`git branch -d` measures against the branch's own upstream, not main ancestry; fixed with a distinct `merged-unpushed` tier)

- [00248: Plan 00246 review findings](00248-plan-00246-review-findings/PLAN.md) - Complete at `a74b0489` (six verified defects in the shipped `run_git` migration, two of them regressions it introduced — the centralisation imposed a 5s hook budget on `branch_safety`'s object walks, and `run_git`'s "never raises" contract was false)

- [00245: CI suite green again](00245-ci-suite-green-again/PLAN.md) - Complete at run 32033242091 / `4d1a553b1` (green on all three interpreters after 25+ red runs; four defects each hidden behind the one before it, plus the instrumentation that made them visible; spawned Plan 00250)

- [00247: Exactly one failsafe recovery cron per session](00247-one-recovery-cron-per-session/PLAN.md) - Complete at the archiving commit (recovery-cron and watchdog advisories are now CronList-first, so plans stop stacking duplicate hourly crons)

- [00246: The daemon takes the git index lock it does not need](00246-git-index-lock-contention/PLAN.md) - Complete at `013b48e7` + `60ae1074` (`run_git` is now the single git spawn point declining the optional index lock, with an AST guard against facade bypass)

- [00244: Generated tracked docs must be path-agnostic](00244-path-agnostic-generated-docs/PLAN.md) - Complete at `6d7f8192` (client bug report: every daemon-CLI example in the tracked `CLAUDE.md` block named the rendering machine's absolute root, publishing a home directory and churning per machine; a second class hard-coded `/workspace`, true on no client machine at all — verified fixed in a real client install)

- [00243: make the acceptance playbook deterministically executable](00243-deterministic-acceptance-playbook-harness/PLAN.md) - Complete at `b79ce0b0`…`e7ac63f8` + the archiving commit (94 playbook probes now dispatch through the production hook wrappers asserting decision AND deny reason, and the 193 skips each carry a reason, so RELEASING.md Step 12.4 became "run what the harness does not own"; building it found that a schema-rejected event was being read as an allow, and that a session id fixed per test made the harness truthful only on its first run)

- [00241: v3.53.0 review findings — terminal-ALLOW shadowing and verdict-log retention](00241-v3530-review-findings-terminal-allow-and-verdict-log/PLAN.md) - Complete at `53cb6743` + `54757f46`, shipped in v3.53.0 (the release aborted at its own Step 10 gate: a terminal handler returning ALLOW ends the chain, disabling every handler behind it)

- [00240: delete hello world test handlers](00240-delete-hello-world-test-handlers/PLAN.md) - Complete at `44ce74e9` (the ten `hello_world` canaries and the `enable_hello_world_handlers` key that gated them, net -1,296 lines; dormant since v3.40.0 so nothing changes for anyone, and ten retired-registry entries keep an unedited client config out of degraded mode — verified in a real client install)

- [00162: Wire hello_world Handler Flag](00162-wire-hello-world-handler-flag/PLAN.md) - Complete at `ca03facb`, shipped in v3.40.0 (the dead `daemon.enable_hello_world_handlers` flag now gates the TEST handlers; default off, so the canary injection has been absent since v3.40.0 — closed as Plan 00240 Task 1.1, having sat In Progress with only the bookkeeping outstanding)

- [00239: daemon umask world-writable runtime files](00239-daemon-umask-world-writable-runtime-files/PLAN.md) - Complete at `d2d946f9` (`os.umask(0)` at daemonize made every create 0666/0777 — verdict log, `payload-capture/`, PID file; fixed to `0o077` plus explicit modes, after adversarial review refuted this plan's own `0o007` argument; ships `check-permissions --fix` because a umask retro-fixes nothing already on disk)

- [00234: handler value audit](00234-handler-value-audit/PLAN.md) - Complete (all ~100 handlers carry a recorded verdict, keeps included, so the next audit starts from a baseline; seven follow-ups shipped as plans 00235-00238, and the two defects the review itself surfaced were fixed in place at `0a280b8c` and `a1109437`)

- [00238: handler cost tuning](00238-handler-cost-tuning/PLAN.md) - Complete (git spawns 192 -> 44 per ~115 renders, 77% down: the render TTL was RESONANT rather than weak, and two of four calls per miss were asking git what it had just been told; plus one mtime gate replacing four uncached per-render reads, and a /proc walk throttled apart from the cheap detector it was priced with; delivery hashes in PLAN.md)

- [00237: remove the dead handlers](00237-remove-the-dead-handlers/PLAN.md) - Complete at `17131953` (12 handlers gone — 10 REMOVE plus 2 folded into plan QA — each with a retired-registry entry and upgrade manifest row, verified in a real client install; the shadowing guard it built then found this repo's own release blocker had never fired)

- [00236: fix what is broken pass](00236-fix-what-is-broken-pass/PLAN.md) - Complete at `54cb60e8` (repaired four Plan 00234 mechanisms that could not fire, plus the verdict log's 99% status-render noise; one audit finding was reversed by a live chain trace and a guard added instead)

- [00235: share the quoted-heredoc strip](00235-quoted-heredoc-body-shared-strip/PLAN.md) - Complete (a quoted heredoc body is literal text bash never parses, but only pipe_blocker knew it; enforce_llm_qa split on newlines and so denied a git commit message for merely naming the script it guards — the rule now lives in the shared scanner both use)

- [00233: remove the transcript archiver](00233-remove-transcript-archiver/PLAN.md) - Complete (it copied every transcript before each compaction, but compaction never deletes the original and the original already sits on the same persistent mount — 422 MB of copies nothing ever read; also added a retired-handler registry so removals never degrade a client's daemon)

- [00232: stream the transcript archive](00232-transcript-archiver-streaming/PLAN.md) - Complete (the PreCompact archiver read a 74.9 MB transcript into one string, peaking at 673.5 MB when memory is scarcest; streaming line by line cut that to 0.7 MB (922x), and the rewrite also closed an unredacted source path in the archive header)

- [00231: a bounded intent sat next to an unbounded read](00231-bounded-read-qa-rule/PLAN.md) - Complete (`deque(f, maxlen=20)` iterated all 74 MB of a transcript to keep 20 lines, in the path that runs during a deny/re-fire loop; a new QA check bans the shape repo-wide rather than patching the instance)

- [00230: plan-qa reported clean for what it never examined](00230-plan-qa-lint-false-clean-and-sweep-parity/PLAN.md) - Complete (the tree reported clean while holding 13 violations, 11 of them BLOCK; `--lint` certified any target it could not classify, and every document-level rule was write-time only, so nothing predating a rule was ever re-examined)

- [00229: QA report count implies reachable detail](00229-qa-report-count-implies-detail-guard/PLAN.md) - Complete (a report may claim a non-zero count and show nothing; the guard now binds every report's printed `jq` hint to a real detail array, and the artifact reports its own inconsistency at render time — which also surfaced two LIVE cases where a QA script recorded WHY it could not run and nothing ever showed it)

- [00228: prose guard for text-matching handlers](00228-prose-guard-for-text-matching-handlers/PLAN.md) - Complete (a recurring class — handlers denying text that NAMES their trigger vocabulary — now has a default-in-scope guard with reasoned exemptions; it surfaced three handlers on its first run, of which one was the real `pipe_blocker` quoted-heredoc defect, one a bug in the guard, and one correct behaviour)

- [00227: plan_number_helper matches text, not commands](00227-plan-number-helper-matches-text-not-commands/PLAN.md) - Complete (denied four legitimate housekeeping commands including a plain `echo` of English prose; shell literals are now blanked for the two rules that misread them, and a plan-dir reference naming ONE specific plan no longer arms the sort-and-truncate rule)

- [00226: QA runner discards failing test identities](00226-qa-runner-discards-failing-test-identities/PLAN.md) - Complete (a red QA run reported how many tests failed and never which, so diagnosis needed a full re-run; the text-fallback parser now names them, and Decision 2 records that the count/detail split is structural across every check rather than a pytest quirk)

- [00225: dismissive/hedging detectors use-mention false positive](00225-dismissive-hedging-detectors-use-mention-false-positive/PLAN.md) - Complete (substring matching could not tell a phrase USED to deflect from one MENTIONED while acknowledging, so the advisory's own instruction to acknowledge re-triggered it; quoted spans are now blanked before matching, at all four scan sites)

- [00224: nitpick offset reset replays whole transcript after daemon restart](00224-nitpick-offset-reset-replays-whole-transcript-after-daemon-restart/PLAN.md) - Complete (in-memory audit offset returns to 0 on restart, so a mandated restart replayed every past finding — 9,680 messages measured live; fixed by the daemon's own start time, and gated registry-wide so a future pseudo-event cannot inherit it)

- [00221: pipe blocker producer attribution and per-pipe evaluation](00221-pipe-blocker-command-substitution-producer-attribution/PLAN.md) - Complete (three bypasses, one root cause: the handler judged the whole command rather than each pipe, so a whitelisted outer command, a cheap earlier pipe, or an unrelated tail -f each laundered an expensive producer)

- [00216: plan duplicate source detection](00216-plan-duplicate-source-detection/PLAN.md) - Complete (a deterministic citation rule was measured out of existence in Phase 1, so this ships a namespaced read-only dedupe sub-agent instead; judgement verified correct across six real dispatches, self-reported coverage measured as unreliable and documented as such rather than tuned toward a guarantee the plan had declined)

- [00222: pipe blocker message redaction overbreadth](00222-pipe-blocker-message-redaction-overbreadth/PLAN.md) - Complete (the `-m` value blanking fired on any command and on double-quoted values the shell *does* substitute, so an executing pipe hid inside a commit message; the "double quotes execute" fact now has one home)

- [00223: standing subagent authorisation and system prompt overrides](00223-standing-subagent-authorisation-system-prompt-overrides/PLAN.md) - Complete (a project can now record a standing request in config and have it replayed each prompt; the mechanism ships on and every authorisation ships off, so the daemon never asserts consent nobody gave)

- [00203: advisory handler CLAUDE.md guidance coverage](00203-advisory-handler-claude-md-guidance-coverage/PLAN.md) - Complete (all six audit findings were correct as `None`; the two real gaps were a PostToolUse *blocking* handler and a Stop handler whose twin was covered, so the release-time sweep is replaced by a coverage gate that forces a reasoned verdict per handler)

- [00220: stale exclusion audit in qa suppression files](00220-stale-exclusion-audit-in-qa-suppression-files/PLAN.md) - Complete (a suppression file was only ever read to REMOVE findings, so nothing asked whether each entry still earned its place. An exclusion matching nothing is now a violation — it means the entry drifted off its target or its code was fixed. Found 6 dead entries on first run.)

- [00219: git commit message backtick substitution guard](00219-git-commit-message-backtick-substitution-guard/PLAN.md) - Complete (backticks in a double-quoted `-m` are EXECUTED by bash, not quoted, and the commit still succeeds — so the text vanishes silently, as it did in cc7dddc0. Blocking, justified by measurement: the rule would have fired on none of the 120 backticked messages in this repo's history.)

- [00218: plan index row length fast loop](00218-plan-index-row-length-fast-loop/PLAN.md) - Complete (inverse DBF — the batch guard existed and the fast one did not: the 500-char index row cap lived only in a pytest test, so the feedback loop was a full-suite run. Now an `index-row-length` check on all three `plan_qa` surfaces, reading the same single constant the test reads.)

- [00217: supervisor deployed into client owned path](00217-supervisor-deployed-into-client-owned-path/PLAN.md) - Complete (the report's premise was wrong: `ruff --isolated` passes the supervisor clean; its findings need `BLE`/`DTZ` selected. So the fix is the ownership boundary, not the rules — a DAEMON-OWNED banner on each deployed asset, a manifest, client docs, and a guard keeping them default-clean.)

- [00213: planlib plan folder orchestrator tooling](00213-planlib-plan-folder-orchestrator-tooling/PLAN.md) - Complete (adopts a client project's `planlib` bash library behind a `plan_workflow.scripts` block shipping OFF, deployed through the same seam as `mkplan.bash`. `root_marker` is deliberately defaultless and `.git` is rejected as a marker, since `.git` is the walk's boundary. Supersedes Plan 00199.)

- [00215: readme repositioning guardrails not hook tooling](00215-readme-repositioning-guardrails-not-hook-tooling/PLAN.md) - Complete (README leads with "why guardrails?"; every figure re-measured — three of the request's own were wrong; origin story left blank until the maintainer supplied facts)

- [00214: magic number scanner blindness](00214-magic-number-scanner-blindness/PLAN.md) - Complete (DBF: `check_magic_values.py` only implemented string-shaped rules; numeric enforcement measured and the standard reworded rather than overclaiming)

- [00207: ban squash merge to preserve ancestry](00207-ban-squash-merge-preserve-ancestry/PLAN.md) - Complete (widened to "mandate ancestry-preserving merges" — rebase merges sever ancestry identically; 10/10 spellings verified through the production forwarder)

- [00212: generic command hint handler](00212-generic-command-hint-handler/PLAN.md) - Complete (one config-driven PostToolUse handler mapping command patterns to hints, rather than a handler per command; TTL cooldown per (session, hint), extend-or-replace project config. Live-verified post-merge: fires on `agent-browser`, and three repeat probes were all suppressed.)

- [00211: plan-size guidance missing extract remedy](00211-plan-size-guidance-missing-extract-remedy/PLAN.md) - Complete (adds EXTRACT — relocate durable detail into a named supporting doc — as the first-listed oversized-plan remedy; a staged new `.md` in the plan folder counts as relocation, not deletion)

- [00208: comment changelog and size handlers](00208-comment-changelog-and-size-handlers/PLAN.md) - Complete (blocks `Prior <version>:`/dated entries in comments; caps comment length with plan-doc-size-style tiering. A whole-repo self-scan demoted 3 of 5 planned blocking signals to advisory after measuring real false positives.)

- [00206: safe branch delete deterministic proof](00206-safe-branch-delete-deterministic-proof/PLAN.md) - Complete (`hooks-daemon delete-branch`: four tiers proven cheapest-first on blob identity, never path presence, since a rewrite leaves no ancestor route for `git branch -d`. `unproven` abandonment is human-gated at an interactive terminal.)

- [00202: Sensitive content git metadata surfaces](00202-sensitive-content-git-metadata-surfaces/PLAN.md) - Complete (all 7 sensitive-term entry surfaces guarded — file contents/paths plus 5 git-metadata surfaces entering via Bash; 7×2 write-time/batch guard matrix)

- [00201: Sensitive Content Secret-Word Blocking](00201-sensitive-content-secret-word-blocking/PLAN.md) - Complete (guard against recurrence of the ~160-place employer/client identifier leak found by the presentation-quality audit; five leak vectors closed, not the four scoped, and the live dogfood confirms the term reaches no log or capture.)

- [00200: QA Gate Integrity and Dogfooding False Positives](00200-qa-gate-integrity-and-dogfooding-false-positives/PLAN.md) - Complete (began as "a QA gate reports PASSED while checking nothing" and ended having found 11 handler defects, two of them live bypasses rather than the false positives the brief anticipated; durable outcome is the guards, not the fixes.)

- [00198: Installer Self-Destroying Symlink Fix](00198-installer-self-destroying-symlink-fix/PLAN.md) - Complete (presentation-quality audit found two git-tracked symlinks with absolute, author-local `/workspace` targets, one self-referential and dangling right now.)

- [00197: Journal Day-File Today-Only Guard](00197-journal-dayfile-today-only-guard/PLAN.md) - Complete (cheap journal hygiene, automated: a Write/Edit targeting a plan `JOURNAL/NNNNN-Journal-YY-MM-DD.md` day-file dated anything other than TODAY -- including yesterday -- is now BLOCKED, closing the …)

- [00196: `absolute_path` acceptance tests assert an unreachable premise](00196-absolute-path-acceptance-tests-stale-premise/PLAN.md) - Complete (raised by the v3.51.0 acceptance gate and fixed immediately after the release per RELEASING.md "Never Drop Findings".)

- [00194: `bin/hooks-daemon` targets a daemon by CWD, not by its own anchor](00194-wrapper-cwd-vs-anchor-daemon-targeting/PLAN.md) - Complete (the **behaviour** half of the Plan 00192 wrapper; the documentation half shipped in 00193.)

- [00193: Extend the `$PYTHON` guidance sweep to living docs](00193-python-var-guidance-sweep-living-docs/PLAN.md) - Complete (follow-up to Plan 00192, raised by the v3.50.0 release code-review gate and tracked rather than dropped per RELEASING.md "Never Drop Findings".)

- [00192: Replace `$PYTHON` guidance with real bash wrapper UX](00192-python-invocation-ux-bash-wrappers/PLAN.md) - Complete (diagnosed from a real misdiagnosis: an agent reported plan QA as "not installed" when it was fully functional.)

- [00130: Plan-Scaffolding Script Distribution (`mkplan.bash`)](00130-plan-scaffolding-script-distribution/PLAN.md) - Complete (closed out during Plan 00190 housekeeping after a `staleness-nag` sweep finding surfaced it 42 days quiet: every task and success criterion was already ticked and the work had shipped in **v3.23.0** …)

- [00190: PLAN-vs-JOURNAL separation & tiered plan size enforcement](00190-plan-journal-separation-and-size-enforcement/PLAN.md) - Complete (agents conflate `PLAN.md` with `JOURNAL/`, appending narrative into the plan until it exceeds 100 KB.)

- [00188: Hook event semantic response audit](00188-hook-event-semantic-response-audit/PLAN.md) - Complete (Plan 00170 gave **structural** hook coverage — every event dispatchable with a `{}` fail-open passthrough — but never verified each event's *semantic* response contract.)

- [00187: Socket discovery split-brain — CLI reconciliation](00187-socket-discovery-split-brain-cli-reconciliation/PLAN.md) - Complete (field report `FIELD-REPORT-socket-mixup-upgrade.md`: after a v3.47→v3.48 upgrade, `status`/`health`/`restart` reported `NOT RUNNING` while hooks fired fine, because a stale git-tracked …)

- [00186: Review follow-ups from Plan 00185 (DRY + hardening)](00186-review-followups-plan-00185-dry-hardening/PLAN.md) - Complete (closed the loop on the 3 non-blocking findings from the v3.48.0 code-review gate per RELEASING.md "Never drop a finding".)

- [00185: Installer/Upgrade settings.json SSoT reconciliation + plan-workflow provisioning](00185-installer-upgrade-settings-ssot-and-plan-provisioning/PLAN.md) - Complete (root-caused + fixed the session-start "Missing hook registration for {Event}" flood on installed/upgraded projects: settings.json hook reconciliation was neither SSoT-derived on every path nor …)

- [00184: venv accounting is symlink-aware and protects the live venv](00184-venv-accounting-symlink-aware/PLAN.md) - Complete (live dogfooding data-loss incident: `prune-venvs --legacy --force` deleted the venv the running daemon + hook forwarders were actually using, because `untracked/venv-py311-66bbc57c` was a **symlink** …)

- [00183: Supervisor dry-run fires once per session](00183-supervisor-dry-run-fire-once/PLAN.md) - Complete (live dogfooding bug: in **dry-run** mode the ccy PTY supervisor looped, re-emitting "would send [esc]" / "compact suggestion fired" markers on every tick and flooding the session with fake prompts.)

- [00181: disk usage time bomb audit](00181-disk-usage-time-bomb-audit/PLAN.md) - Complete (audit confirmed a systemic pattern: many `untracked/` writers grew unbounded with NO retention primitive anywhere in the codebase.)

- [00182: supervisor compact stacking / double-inject](00182-supervisor-compact-stacking-double-inject/PLAN.md) - Complete (live dogfooding bug: the ccy PTY supervisor injected TWO `/compact` commands back-to-back — the second no-op'd with "Not enough messages to compact." Code-VERIFIED root cause (review sub-agent + …)

- [00180: supervisor injection cap — reset on successful compaction](00180-supervisor-injection-cap-lifetime-reset/PLAN.md) - Complete (dogfooding bug caught live on a ~6.5h production session via its `decision.log`: the ccy PTY supervisor stopped driving `/compact` at CRITICAL context, logging \`noop: injection cap reached …)

- [00179: git upstream — drop auto-prune, add gone-branch advisory](00179-git-upstream-no-autoprune-gone-branch-advisory/PLAN.md) - Complete (follow-up to 00178: a session-start handler must never do anything potentially lossy automatically.)

- [00178: git upstream sync checker (fetch + pull policy on session start)](00178-git-upstream-sync-checker/PLAN.md) - Complete (new `SessionStart` handler `git_upstream_checker`: on new sessions runs a full `git fetch --all --prune`, computes ahead/behind vs `@{upstream}`, then applies a configurable `mode` — `warn` (default …)

- [00177: Stop hook false "daemon not running" on long sessions](00177-stop-hook-transcript-timeout-false-daemon-down/PLAN.md) - Complete (downstream field report, verified upstream at v3.44.0 and fixed TDD-first.)

- [00176: settings.json merge — preserve client customizations on upgrade](00176-settings-json-merge-preserve-on-upgrade/PLAN.md) - Complete at `d23b836d`…`74f640c2` + the archiving commit (all three deploy routes copied the daemon's `settings.json` over the client's, so every upgrade discarded a custom `statusLine`, a `permissions` block, an extra hook and any deliberate override; `merge_settings` now deep-copies the CLIENT document and edits only the daemon-owned wired-hook block, and an unmergeable file changes nothing and leaves a `.merge-proposal` beside it rather than aborting mid-upgrade)

- [00173: Supervisor Ctrl+Z guard + status-line message channel](00173-supervisor-ctrlz-guard-and-status-message/PLAN.md) - Complete (neutralises the Ctrl+Z-suspends-Claude footgun (upstream anthropics/claude-code#43596): the ccy PTY supervisor strips the `0x1a` SUSP byte from its forwarded stdin so it never reaches Claude's PTY …)

- [00172: Close the HandlersConfig ↔ wired-events coverage gap](00172-handlerconfig-wired-events-coverage-gap/PLAN.md) - Complete at `a22fe679`, `bd3e68b7` and `e7974c5c` + the archiving commit (`HandlersConfig` and `PluginConfig.event_type` are locked to the wired-event catalogue; the dead 3-event `ConfigSchema` stub is removed so config has one validation path, and the generators' intentional event subsets are documented as such)

- [00171: supervisor_indicator /proc-scan negative caching](00171-supervisor-indicator-proc-scan-negative-caching/PLAN.md) - Complete (fast follow-up closing the three non-blocking v3.43.0 release code-review findings per Plan 00157 "never drop a finding".)

- [00169: Prior-Art / SOTA Research and Feature Brainstorm](00169-prior-art-sota-research-and-feature-brainstorm/PLAN.md) - Complete (pre-release research + ideation pass — no code shipped.)

- [00167: Statusline Wrap & Upgrade Notifier](00167-statusline-wrap-and-upgrade-notifier/PLAN.md) - Complete (the status line now wraps onto multiple rows on narrow terminals instead of dropping right-hand segments off the edge.)

- [00165: Install Permission Bug Fixes](00165-install-permission-bug-fixes/PLAN.md) - Complete (two upstream install-path bugs surfaced by a php-qa-ci field report, fixed here TDD-first.)

- [00164: Supervisor lifecycle and upgrade clarity](00164-supervisor-lifecycle-and-upgrade-clarity/PLAN.md) - Complete (shipped as **v3.41.0** (MINOR), all 7 phases in one release. (1) truthful upgrade transition messaging — client upgrades read the venv `.daemon-version` stamp so they report the real installed→target …)

- [00161: Idle Housekeeping Mode](00161-idle-housekeeping-mode/PLAN.md) - Complete at `127c3a3c` + `4f99de53` + the archiving commit (the beta `idle_housekeeping_advisor` turns repeated no-op failsafe ticks into bounded, report-first housekeeping dispatched to sub-agents; ships OFF by default, dogfooded here, with a project-supplied guidance doc as an additive or replacing override. Found shipped-but-unticked 55 days later — the third such plan in one session)

- [00157: Review Followups — Perf Wave](00157-review-followups-perf-wave/PLAN.md) - Complete (closes the loop on the v3.38.0 release-review findings so no review value is lost as tech debt.)

- [00156: Performance Tuning Wave 2 — drop `jq`, slim `init.sh`](00156-performance-tuning-wave-2-drop-jq-slim-init/PLAN.md) - Complete (`Themes: performance`; Wave 2 off Plan 00154, the forwarder-side wins.)

- [00155: Performance Tuning Wave 1 (daemon-side, safe)](00155-performance-tuning-wave-1-daemon-side/PLAN.md) - Complete (`Themes: performance`; first implementation wave off Plan 00154 — pure-Python daemon-side wins, no transport-contract risk.)

- [00154: Daemon Performance — Rust vs Python Research](00154-daemon-performance-rust-vs-python-research/PLAN.md) - Complete (research-only, delegated to a Fable agent; five write-ups + reproducible benchmark harness/results in-folder.)

- [00153: Plan-QA Extensible Root Files](00153-plan-qa-extensible-root-files/PLAN.md) - Complete (additive `plan_workflow.qa.extra_root_files` allowlist threaded through `QaPolicy` → `PlanTree.scan` so clients can permit a legitimate non-plan file such as a sourced `_planlib.bash` at the plan …)

- [00152: Supervisor Graduated Compaction Bands](00152-supervisor-graduated-compaction-bands/PLAN.md) - Complete (split the ccy supervisor's compaction into three context bands — lower red `[red,mid)` waits for child output to settle before `/compact` (restores pre-00151 "blocked whilst busy"), elevated …)

- [00151: Supervisor tick starvation + CRITICAL tier](00151-supervisor-tick-starvation-and-critical-tier/PLAN.md) - Complete (fixed ccy supervisor `on_poll` starvation during child output streaming so context can no longer climb past red unchecked; added a CRITICAL tier above red — 200k ≥90%, 1000k ≥60% — surfaced as a …)

- [00150: Client-configurable exclude_paths for content-scanning blockers](00150-client-configurable-exclude-paths-for-content-blockers/PLAN.md) - Complete (shared stdlib glob-exclusion utility wired into security_antipattern / qa_suppression / error_hiding_blocker + project-wide `daemon.exclude_paths`; error_hiding_blocker gains sibling default skips …)

- [00149: ccy Supervisor — Sidecar Path + Empty-Box Guard](00149-ccy-supervisor-sidecar-path-and-empty-box/PLAN.md) - Complete

  - Two High-severity supervisor bugs surfaced once v3.34.0 made the ccy supervisor run in clients.

- [00148: ccy Supervisor Arm on Deploy](00148-ccy-supervisor-arm-on-deploy/PLAN.md) - Complete

  - Made the v3.33.0 ccy supervisor auto-deploy actually work end-to-end. v3.33.0 copied `claude-supervise.py` but never **armed** it (never wrote the `CCY_CLAUDE_WRAPPER` export the launcher sources) …

- [00147: ccy Supervisor Auto-Deploy](00147-ccy-supervisor-auto-deploy/PLAN.md) - Complete

  - Config-gated auto-deploy of the Plan 00135 PTY supervisor (`claude-supervise.py`) into a project's `.claude/ccy/` on install/upgrade.

- [00146: Hard-block rhetorical continue questions in explained stops](00146-stop-hard-block-rhetorical-continue/PLAN.md) - Complete

  - Dogfooding fix from live evidence: `auto_continue_stop` Branch 2 (`STOPPING BECAUSE:` -> ALLOW) short-circuited before confirmation-question detection, so rhetorical "want me to build slice 2 next?" …

- [00143: Loud Project-Handler Load-Failure Alert](00143-loud-project-handler-load-failure-alert/PLAN.md) - Complete

  - Closed a silent fail-open on the observability axis: when a project handler under `.claude/project-handlers/` fails to load (e.g. an upgrade made `get_claude_md` required and an older handler …

- [00142: Background-Shell Harvester & Root-Recursion Guard](00142-background-shell-harvester-and-root-recursion-guard/PLAN.md) - Complete

  - Two-layer defence from a post-incident report (an orphaned `ugrep -rl … /` ran ~115 min at >1000% CPU, surviving a compaction).

- [00141: `release-notes` CLI subcommand + skill route](00141-release-notes-subcommand/PLAN.md) - Complete

  - New `release-notes` daemon CLI subcommand + `/hooks-daemon release-notes` skill route (Plan 00141).

- [00140: Deep Code Review & Fix (Workflow-Orchestrated)](00140-deep-code-review-fix-workflow/PLAN.md) - Complete

  - Dynamic-Workflow deep review of the daemon source: 13 Opus reviewers + adversarial Opus verification → **101 findings, 77 confirmed** (`FINDINGS.md`).

- [00139: Failsafe Recovery Cron](00139-failsafe-recovery-cron/PLAN.md) - Complete

  - New opt-in `recovery_cron_advisor` PostToolUse handler: across a plan's lifecycle (create → progress → complete) it prompts the agent to run a **non-durable hourly failsafe recovery cron** that …

- [00138: Fix Plan-Number Handler False Positives](00138-plan-number-helper-false-positives/PLAN.md) - Complete

  - TWO plan-number handlers wrongly fired on a SPECIFIC, already-known plan folder (same disease).

- [00137: Install/Upgrade SSoT + KISS Audit & Remediation](00137-install-upgrade-ssot-kiss-audit/PLAN.md) - Complete

  - Remediated all six remaining findings from the Opus SSoT/KISS audit spawned by 00136.
  - Delivery commits `defe9fb`, `faa53e2`, `026dde9`, `18c4a65`, `d5c95cd`, `a7ef263`. The plan-workflow opt-in flip is a behaviour change — staged `config-changes`/`truth-changes` manifests under `UNRELEASED/` for the next release. 13/13 QA

- [00136: mkplan deployment driven by config SSoT](00136-mkplan-deploy-config-ssot/PLAN.md) - Complete

  - Fixed a v3.24.0 field bug (client `client-a-infra`): `mkplan.bash` (Plan 00130) was only deployed by `install_version.sh` behind the opt-in `PLAN_WORKFLOW=yes` and never deployed on upgrade, while …
  - Shipped in **v3.25.0** (release commit `a6f0717`, tag `v3.25.0`). Spawned the Opus SSoT/KISS audit → remaining findings tracked in Plan 00137

- [00134: Format CLAUDE.md After Handler-Guidance Injection](00134-format-claude-md-after-injection/PLAN.md) - Complete

  - Extracted the mdformat+gfm transform into `utils/markdown_format.format_markdown_text` (SSoT) and pointed the `markdown_table_formatter` handler, the `format-markdown` CLI, and `ClaudeMdInjector` at it (removed two duplicate copies)
  - The injector now formats CLAUDE.md after writing its `<hooksdaemon>` block (fail-safe; content-loss guard runs on the pre-format replace result), so a later edit no longer churns the injected block.

- [00133: Suggest Enabling New Features on Upgrade](00133-suggest-enabling-new-features-on-upgrade/PLAN.md) - Complete

  - Revived/strengthened/wired the abandoned config-changes upgrade advisory so upgrades actively recommend enabling dormant opt-in features (`recommended`/`dormant`/`recommended_value`; `changed`-value …
  - Added `Handler.get_default_enabled()` opt-in/opt-out SSoT (concrete, drift-guarded against the template); flipped `allow_untracked_claude_memory` default `true→false` (opt-out, with `critical` …
  - Shipped in **v3.24.0** (release commit `8248c40`, tag `v3.24.0` = `18caf51`)

- [00128: Lean SessionStart — silent-when-healthy + verbose `check` command](00128-lean-session-start/PLAN.md) - Complete

  - SessionStart printed ~80 lines every session (40-line dogfooding reminder, container banner, "all good" status lines).
  - `git_filemode_checker` + `hook_registration_checker` now emit only on problems; `optimal_config_checker` suppresses its 6-setting audit at session start (keeps silent settings-sync) …
  - New `cli check` subcommand + `/hooks-daemon check` skill sub-command surface the full verbose env/config audit (output tokens, bash working dir, container runtime, git fileMode, hook registration) on …
  - A fresh in-container SessionStart dropped from ~80 lines to 2. QA 13/13 (8628 tests, 95.1%); daemon RUNNING; live-verified both directions. Commits `4344d46` (Phase 1), `5490f24` (Phase 2), `a8fe650` (format)

- [00127: Parallel-Session Daemon Isolation & Reuse (+ LXC detection)](00127-parallel-session-daemon-isolation/PLAN.md) - Complete

  - Fixed the parallel-session bug (user report): multiple Claude Code processes sharing one `(hostname, project root)` — e.g. several agents in a single LXC container — fought over the daemon socket …
  - REUSE fix (Decision 1) across all layers: `init.sh` stops removing a live socket; `cli.cmd_start` runs a three-state liveness gate (LIVE/NOT_LIVE/INDETERMINATE) FIRST and reuses a live-or-busy …
  - LXC/LXD detection (Phase 4): cgroup-v2-safe via `/run/systemd/container` + `container=lxc` env + cgroup-v1 token + `/dev/lxd/sock` (no subprocess); 🧊 status icon; desktop invariant (Plan 00126) preserved
  - Two ultracode workflows (spec → TDD → QA → adversarial review); review caught 5 real bugs, all fixed. QA 13/13 (8617 tests, 95.1%); daemon restart + live parallel-start test verified. Commits `0176767` (lifecycle), `75c755c` (LXC)

- [00126: Container-detection conflation fix + status-line env indicator + memoisation](00126-statusline-env-indicator-and-memoisation/PLAN.md) - Complete

  - Root cause: container detection scored the tautological `CLAUDECODE=1` / `CLAUDE_CODE_ENTRYPOINT=cli` signals as container evidence — but this daemon ONLY runs under Claude Code, so those are always true and classified every desktop session as a container
  - Rewrote `container_detection` around three honest, separated predicates: `running_under_claude_code()`, `is_yolo_sandbox()`, and `detect_container_runtime()` / `in_container()` (honest OS markers …
  - New `EnvironmentIndicatorHandler` (status priority 11) shows 💻 desktop / 🐳 docker / 📦 podman, reading the runtime cached ONCE on `ProjectContext` at daemon startup — no per-render probing
  - Memoisation: container fact via `ProjectContext` startup cache; new shared `settings_reader` (mtime-cached) ends the `model_context` + `thinking_mode` double-parse of `~/.claude/settings.json`. …
  - QA 13/13 (8561 tests, 95.1%); daemon restarts RUNNING; live status line renders `📦 podman`

- [00125: Auto-detect containers → uv copy mode](00125-uv-container-copy-mode/PLAN.md) - Complete

  - Follow-up to v3.19.1: container installs/upgrades printed the `uv hardlink failed (likely overlay-fs) — retrying with UV_LINK_MODE=copy` warning on every run
  - Root cause: `create_venv_at_path`'s proactive copy-mode detection probed only the TARGET fs type (`overlay`/`nfs`); in a container the target is bind-mounted from the host (a normal fs) while uv's …
  - Fix: added `_uv_in_container` helper (signals: `container` env var, `/run/.containerenv`, `/.dockerenv`; marker paths overridable for tests) and wired it into the `first_link_mode` decision …
  - 4 new tests; QA 13/13 (8543 tests, 95.1%); live-verified detection in the Podman dev container

- [00124: ensure_venv missing project-path slug](00124-ensure-venv-missing-slug/PLAN.md) - Complete

  - Hotfix: `ensure_venv` (`scripts/install/venv.sh`) computed the venv fingerprint without passing its `daemon_dir`, so the venv was keyed by the bare slug-less `venv-py{MM}-{hash}` instead of the slugged `venv-{slug}-py{MM}-{hash}`
  - A desktop host and a containerised session sharing a bind-mounted project + the same Python (same `sys.version`/`base_prefix`/arch) collided on one venv and fought over it — the project-path slug …
  - Fix: pass `$daemon_dir` to `python_venv_fingerprint`; broadened the venv-discovery glob in `scripts/upgrade.sh` and four acceptance tests from `venv-py*` to `venv-*py3*` (matches both slugged and …
  - 1 new isolation test in `test_ensure_venv.py`; QA 13/13 (8539 tests, 95.1%); daemon RUNNING

- [00123: macOS Portability Follow-ups](00123-macos-portability-followups/PLAN.md) - Complete

  - Discovered during v3.19.0 release prep by a dedicated macOS-gotcha hunt agent — four further BSD/bash-3.2 incompatibilities Plan 00122 did not cover
  - **BUG 1 (critical)** — `init.sh` ran `_abs_project_path=$(realpath "$PROJECT_PATH")` under `set -euo pipefail` on every hook; `realpath` is absent on macOS < 12.3 so the substitution aborted every hook. The variable was dead → deleted
  - **BUG 2 (high)** — `resolve_venv.sh` hot-path cache used GNU `stat -c %Y` (sourced by init.sh per hook); returned empty on macOS so the cache never hit → 50-100ms Python fingerprint spawn every hook.
  - **BUG 3 (medium)** — `daemon_control.sh` used GNU BRE `\|` alternation in `pgrep -f` AND `grep -qi`; BSD treats it literally so neither matched on macOS.
  - **BUG 4 (medium)** — `hooks_deploy.sh` self-install short-circuit used `readlink -f` (no `-f` on BSD) → never fired on macOS; replaced with bash `-ef` (same-inode) operator
  - Repo-wide sweep confirmed no other executable `\|`, `readlink -f`, unguarded `stat -c`, `date -d`, `base64 -w`, `grep -P`, or `sed -i` in shell scripts.

- [00122: macOS Portability Fixes](00122-macos-portability/PLAN.md) - Complete

  - Downstream macOS field report (`untracked/mac-issues/`): the daemon was non-functional on macOS; six bugs reproduced and fixed (not yet released)
  - **BUG 1 (critical)** — when `$HOSTNAME` is unset (default on macOS/zsh, minimal containers), BOTH the Python daemon (`paths.py`) and the bash forwarder (`init.sh`) derived the runtime-file suffix …
  - **BUG 2** — `venv.sh` `stat -f -c %T` fs probe is GNU-only; now gated on `uname -s = Linux` (overlayfs is Linux-only), no stray BSD error
  - **BUG 3** — skill `install.sh` "already installed" guard now health-checks (venv python imports) and auto-escalates a broken dir to `--force` repair instead of bailing
  - **BUG 4** — `health-check.sh` EXIT trap makes silent non-zero exits honest; `debug_info.py` detects the client project root (not the daemon clone) and degrades gracefully (dumps runtime files/venv/processes) when init.sh detection fails
  - **BUG 5/6** — docs reconciled (CLAUDE.md Hostname-Based Isolation); user-facing scripts confirmed bash-3.2 clean (lone `mapfile` in dev-only `run_shell_check.sh` de-bash-4'd), with a regression-guard test scanning all repo shell scripts
  - bash↔Python suffix parity test pins the end-to-end fix; QA 13/13 (8527 tests, 95.1%); daemon RUNNING. Delivery commits `8d72594`, `e71df0c`, `28745d2`, `ec27240`, `a48dcb0`

- [00121: Additive extra_allowed_markdown_paths](00121-additive-markdown-paths/PLAN.md) - Complete

  - New `extra_allowed_markdown_paths` option for `markdown_organization`: additive allowed-location patterns layered on top of the built-in defaults (and over the legacy `allowed_markdown_paths` …
  - Generalised `is_adhoc_instruction_file` to allow all markdown inside `.claude/skills/` (not just `SKILL.md`); `.claude/rules/` already covered (commit 38d7d5d)
  - Dogfooded by migrating this repo's own config from a 17-pattern override to a 2-entry additive list; docs (HANDLER_REFERENCE, per-handler doc, get_claude_md, init_config installer comment) updated to prefer additive
  - Staged a post-upgrade-task + truth-change (anticipated v3.19.0) so upgrading projects migrate override → additive
  - 13 new unit tests; full QA 13/13 (8508 tests, 95.1%); live daemon probe verified allow/deny behaviour

- [00120: Git Hooks Executable Fixer Handler](00120-git-hooks-executable-fixer/PLAN.md) - Complete

  - New `GitHooksExecutableFixerHandler` (PostToolUse, priority 27, non-terminal): detects git's `hint: The '...' hook was ignored because it's not set as executable` in Bash output and auto-remediates it
  - Resolves the active hooks dir via `git rev-parse --git-path hooks` (worktree/`core.hooksPath` safe) and `os.chmod`s every non-`.sample`, non-executable hook with least-privilege exec bits (execute …
  - 23 unit tests, 100% handler-file coverage; full QA 13/13; live socket test verified 644 → 755 on a real pre-push hook through the running daemon

- [00119: Scope Single-Daemon Enforcement to Actual Daemon Server Processes](00119-enforcement-scope-to-daemon-server/PLAN.md) - Complete

  - Root-cause follow-up to the v3.18.2 "exit 143" upgrade false-failure: `find_all_daemon_processes` matched **any** `claude_code_hooks_daemon` cmdline, so single-daemon enforcement could SIGTERM …
  - Now matches only daemon **server** cmdlines (cli module + `start`/`restart` launch subcommand) via `_is_daemon_server_process`; broad name/substring match + `DAEMON_PROCESS_NAME` removed
  - Allowlist proven complete (os.fork/os.setsid/HooksDaemon/asyncio.run live only in cmd_start, reachable only via start/restart) → zero false negatives; guarded by a unit test. Project-root scoping preserved
  - QA 13/13 (8470 tests, 95.0%); daemon restart RUNNING with no enforcement errors

- [00118: Truth-Changes — Project Doc Reconciliation on Upgrade](00118-docs-upgrade-guidance-mechanism/PLAN.md) - Complete

  - Per-version `was → now` truth-changes list (`now: ~` = remove all reference); the project LLM reconciles its own docs against it at upgrade time
  - Delivered through the existing upgrade flow (`upgrade.md` step reads `check-truth-changes` over the `(from, to]` range from `UPGRADE_METADATA`) — no marker, no staleness detection, no SessionStart push (deliberately simplified)
  - `install/truth_changes.py` range loader + `check-truth-changes` CLI; proof entry = v3.16.0 plan-number folder-scan → git-counter; fixed `plan_number_helper.get_claude_md()` (was `None`); RELEASING.md Step 6/7 governance
  - Delivered in commits `7aed50e`, `14f77c9`, `a4e49c0`, `090d47f`; exploration history archived under `Completed/00118-docs-upgrade-guidance-mechanism/archive/design1/`

- [00115: Parallel-Batch Cancellation Footgun Mitigation](00115-parallel-batch-cancellation-footgun/PLAN.md) - Complete

  - Delivered in commits `e7b02c2` (G1+G3) and `11d5eeb` (CLAUDE.md warning); not yet released
  - Root cause (dogfooding gold): when a daemon PreToolUse hook denies one tool call in a turn, Claude Code cancels every sibling tool call — batched Edit/Write/commit are silently lost; the lagged cancellations read like harness flakiness
  - **G1+G3**: every PreToolUse DENY now appends a warning that batched siblings were cancelled and must be re-issued separately (`core/hook_result.py` `_DENY_CONTINUATION_SUFFIX`), replacing the old "do …
  - **G4**: brief permanent footgun warning added to hand-authored `CLAUDE.md`; the generated-`<hooksdaemon>`-clause variant deferred to Plan 00116's single meta-rule to avoid re-bloat
  - **G2 SKIPPED** by maintainer decision: the static suffix is accurate without a transcript-derived sibling count, which would add hot-path I/O

- [00114: Fully Robust Upgrade System](00114-robust-upgrade-system/PLAN.md) - Complete

  - Field report `untracked/hooks-daemon-upgrade-broken.md`: a client several versions behind saw BOTH documented upgrade paths fail; only `HOOKS_DAEMON_SKIP_BOOTSTRAP=1` worked. Merged to main (not yet released)
  - **F1** — Layer 1 `scripts/upgrade.sh` now accepts-and-ignores `--already-bootstrapped` (heals pre-v3.15 skill shims; breaks the bootstrap deadlock)
  - **F2** — Layer 1 self-contained: fetches `python_discovery.sh` when no installed/`/tmp` copy exists (fixes documented curl-to-`/tmp` flow)
  - **F3** — `scripts/install/venv.sh` detects overlay-fs/NFS up front and chooses copy mode proactively (no failed hardlink attempt, no warning) while keeping hardlink speed on real disks
  - **F4** — recovery hints (`HOOKS_DAEMON_SKIP_BOOTSTRAP=1` + manual fallback) surfaced in the abort messages; `CLAUDE/LLM-UPDATE.md` stuck-client troubleshooting subsection added
  - Regression tests for F1-F4; H-1 acceptance gate count bumped 23→24 in RELEASING.md; QA 13/13

- [00113: First-Class GitRepo Utility](00113-git-repo-utility/PLAN.md) - Complete

  - Delivered in commits `59b06f1`, `9acf120` (not yet released — release deferred by user)
  - Extracts the git-config access introduced in Plan 00112 into a reusable SOLID `GitRepo` value object (`utils/git_repo.py`): `resolve_for(path)`, `read_config(key)`, `write_config(key, value)` over …
  - Migrated both present-day config consumers onto it: `plan_numbering` (deleted its private `_git_output`; the three delegators now call `GitRepo`) and `git_filemode_checker._get_filemode_setting` (own subprocess block → `GitRepo.read_config`)
  - Pure refactor — no behavioural change; 14 new `GitRepo` tests (100% module coverage), 283 consumer tests green, QA 13/13, daemon RUNNING
  - Scope deliberately narrow: other git subprocess sites (`project_context`, `git_context_injector`, `git_branch`) keep their existing helpers — they can adopt `GitRepo` later if it earns more methods (YAGNI)

- [00112: Git-Anchored Plan Numbering](00112-git-anchored-plan-numbering/PLAN.md) - Complete

  - Delivered in commits `2da5013`, `69fbb21`, `8853f1e`, `87f21db` (not yet released — release deferred by user)
  - Persists the latest plan number per-repository in `git config --local hooksdaemon.latestPlanNumber`, trusted on read (`counter + 1`), bootstrapped from a filesystem scan only when absent — stable across branch switches (fixes the branch-traversal problem)
  - Resolves the nearest enclosing git repo of the target path (`git -C <dir> rev-parse --show-toplevel`), so a plan created inside a nested/vendor repo uses THAT repo's counter and `CLAUDE/Plan/` (fixes vendor-subdir interception)
  - High-water-mark write on real plan creation (`max(counter, N)`) — self-heals drift without ever lowering the next number; non-git targets fall back to the project-root scan
  - Consolidated the duplicate scan in `validate_plan_number` onto the shared `highest_plan_number` primitive
  - New canonical helpers in `handlers/utils/plan_numbering.py`; dogfood-verified live (daemon seeded counter=112 to `.git/config`, answered next=00113)

- [00111: Stop Hook — Context-Limit Guidance Clause](00111-stop-hook-context-limit-guidance/PLAN.md) - Complete

  - Shipped as commit `7d1b9b8`
  - User dogfooding interrupt mid-Plan-00110: agent voluntarily stopping near the context-window limit to "checkpoint" before auto-compact, when auto-compact handles it automatically
  - Branch 4 `_EXPLAIN_OR_CONTINUE_REASON` extended with an explicit paragraph telling the agent that context-window pressure is never a valid stop reason — auto-compact triggers automatically and preserves state
  - Two new regression tests in `TestExplainOrContinueReasonContent` pin the new clause and assert the existing `STOPPING BECAUSE:` / `AUTO-CONTINUE` clauses remain present
  - `test_handle_reason_is_concise` cap bumped from 500 → 1000 chars (load-bearing guidance, not prose)
  - Scope intentionally narrow — context-checkpoint detection branch and v2.1.114 delivery-gap follow-ups deferred (already covered by Plan 00101)

- [00109: Skill thin-shim + atomic upgrade commit](00109-skill-thin-shim-and-atomic-upgrade-commit/PLAN.md) - Complete

  - Shipped as v3.15.0 in commit `2ab78df`
  - **Phase 1** — Layer 1 `scripts/upgrade.sh` emits 10-field `UPGRADE_METADATA` block (sentinels `<<<UPGRADE_METADATA` / `UPGRADE_METADATA>>>`) on every successful upgrade; agent parses block and writes …
  - **Phase 2** — Skill-pushed `scripts/upgrade.sh` collapsed from ~280 lines of frozen logic to a ~23-line thin shim that walks for `.claude/hooks-daemon.yaml`, fetches the canonical script from …
  - **Phase 3** — Skill `upgrade.md` rewritten as 5-step agent workflow (run upgrade, parse metadata, verify RUNNING, stage daemon-owned paths only, commit with metadata in body)
  - **Phase 4** — Four new acceptance gates: `test_upgrade_metadata_emission.py`, `test_skill_upgrade_shim.py`, `test_upgrade_md_metadata_contract.py` (4 sub-tests), `test_skill_upgrade_end_to_end.py` …
  - **Phase 5** — MINOR release v3.15.0 published with all 5 release artifacts (`upgrade.sh`, `daemon-cli.sh`, `health-check.sh`, `init-handlers.sh`, `bootstrap-checksums.txt`); manifest verified consistent
  - Long-term review of pull-from-`main` source vs `releases/latest/download` tracked in [gh issue #31](https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/issues/31)

- [00101: Recap-Stoppage Investigation](00101-recap-stoppage-investigation/PLAN.md) - Complete

  - Re-opened post-v3.13.0 after silent stop recurred with `preventedContinuation: false, level: suggestion` — same signature Phases 5/6/7 thought they had closed
  - **Phase 9** (commit `f08a2ff`) — bash wrappers `.claude/hooks/stop` and `.claude/hooks/subagent-stop` now translate daemon JSON `decision: block` into exit code 2 + reason on stderr (the contract …
  - **Phase 10** (commit `4c2688f`) — `SocketLimit.REQUEST_BUFFER_BYTES = 16 MiB` passed as `limit=` kwarg to `asyncio.start_unix_server` in `server.py`; eliminates \`LimitOverrunError("Separator is …
  - Closes the suggestion-level delivery gap and the PostToolUse separator-error class — both regression vectors that landed silent stops on top of Phases 5/6/7's `tool_use_error` Branch 2.5

- [00107: Batch Delivery Meta Plan — v3.12.0 Release Bundle](00107-batch-delivery-meta/PLAN.md) - Complete

  - Six-wave audit-and-close of the v3.x backlog shipped as v3.12.0 in commit `6c5c869`
  - **Closed in bundle**: 00063, 00077, 00081 (Superseded by 00082), 00086, 00089, 00096, 00099, 00101, 00106
  - **Residue Scope**: 00100 (Phases 0–3.9 shipped; 3.5/4/5/6 deferred to v3.13.0)
  - **Deferred**: 00085 (reminder pseudo-event system — 8-phase fresh-TDD scope, future release)

- [00063: FAIL FAST — Plugin Handler Bug & Error Hiding Audit](00063-fail-fast-plugin-handler-audit/PLAN.md) - Complete (Already Shipped)

  - Phase 1 (plugin handler suffix bug + crash-on-misconfigured-handler) delivered in original sprint
  - Phases 2–5 audited and found already-shipped during Plan 00107 Wave 2: `scripts/qa/audit_error_hiding.py` + `error_hiding_exclusions.json`; `error_hiding` registered as one of the 12 QA gates; live …
  - Closed out without further code action

- [00096: Live Daemon Smoke Tests in QA Stack](00096-live-daemon-smoke-tests/PLAN.md) - Complete (Already Shipped)

  - Delivered in commit `bce66248` — pre-dated Plan 00107 Wave 2 audit
  - `scripts/qa/run_smoke_test.sh` (3 probes: Stop no-explanation, Stop loop-guard, PreToolUse destructive git) + `llm_qa.py` integration + `tests/unit/qa/test_smoke_test.py` all in place
  - Plan 00107 Wave 2 audit confirmed every Phase 1/2/3 task satisfied; closed out without further code action

- [00099: Python-Fingerprint Venv Isolation](00099-python-fingerprint-venv-isolation/PLAN.md) - Complete (Already Shipped)

  - Every Phase 1–8 deliverable in tree across v3.7.0 / v3.10.0 / v3.11.0: fingerprint-keyed venv paths (`paths.py::project_path_slug` + `python_venv_fingerprint`); `ensure_venv()` auto-bootstrap with …
  - Phase 9 (Release) effectively executed across three releases; "In Progress" status was stale documentation. Closed during Plan 00107 Wave 4 audit.

- [00077: TranscriptReader Enhancement & AskUserQuestion Bug Fix](00077-transcript-reader-askuser-bugfix/PLAN.md) - Complete (Already Shipped)

  - Phase 1 (`ContentBlock` parsing + `tool_use` content blocks in `core/transcript_reader.py`) delivered in original sprint
  - Phases 2–5 audited and found already-shipped during Plan 00107 Wave 3: `utils/stop_hook_helpers.py` exists; all three Stop handlers (`auto_continue_stop`, `dismissive_language_detector` …
  - Closed out without further code action

- [00086: Plan Redirect System Improvement](00086-plan-redirect-system-improvement/PLAN.md) - Complete

  - **Handler fix**: `markdown_organization._handle_plan_write` now returns `Decision.ALLOW` (was `DENY`) so Claude Code's flat plan write succeeds and ExitPlanMode displays full plan content to the user for approval
  - **Empirical verification**: `plansDirectory: "./CLAUDE/Plan"` setting in `.claude/settings.json` causes Claude Code to write plans directly to project — proved by `idempotent-chasing-wadler.md` (Apr 10) sitting at the configured directory root
  - **Doc/impl sync**: `handle_planning_mode_write` docstring already said "Returns ALLOW" — Plan 00086 brings impl in line with the documented intent (pre-existing mismatch)
  - **Phase 2 sync check**: `_check_claude_code_sync()` already implemented at line 354 — no action needed
  - **Tests rewritten**: `TestPlanWriteDenyBehaviour` class replaced with `TestPlanWriteAllowBehaviour` (4 tests verifying ALLOW + context messaging for rename/cleanup after approval); integration test …
  - Delivered in Plan 00107 Wave 1

- [00106: Bypass-Permissions-Aware Auto-Approve](00106-bypass-permissions-aware-auto-approve/PLAN.md) - Complete

  - **Security fix**: `auto_approve_reads` now gates on `permission_mode == "bypassPermissions"` via new shared `utils/permission_mode.py::is_bypass_mode()` — defers to Claude Code's normal approval flow in default/plan/acceptEdits/dontAsk modes
  - **Sibling bug fixed under same umbrella (dogfooding)**: `HelloWorldPermissionRequestHandler` was silently auto-approving every PermissionRequest by emitting `Decision.ALLOW` from a non-terminal …
  - 5 new unit tests guard the hello_world wire-output contract; integration tests updated; HooksSystem.md cross-references the bypass-mode gate
  - Delivered in Plan 00107 Wave 1; no upgrade guide owed (security bug fix, not a breaking change)

- [00089: Fix auto_approve_reads Schema Mismatch + AskUserQuestion YOLO Bypass](00089-fix-auto-approve-reads-and-askuserquestion-bypass/PLAN.md) - Complete

  - **Bug 2 fix**: `auto_approve_reads` now matches on `tool_name` (the real PermissionRequest event field), not the non-existent `permission_type`. Handler is no longer dead code.
  - **Bug 1 fix**: new `ask_user_question_blocker` PreToolUse handler (disabled by default) blocks `AskUserQuestion` for fully unattended workflows where YOLO mode auto-dismisses with empty answers.
  - Delivered in commit `eb74e4a`; closed out during Plan 00107 Wave 1.

- [00071: Plan Number Validation Hook Bug Fixes](00071-triage-plan-race-report/PLAN.md) - Complete

  - Triaged two false positives in plan validation hook (TOCTOU race + archive trigger) and shipped fixes
  - Delivered in commit `957f97b1`; moved to Completed/ in commit `4d6dc78d` (Plan 00107 housekeeping pass)

- [00105: v3.11.0 — Stability Hardening (close gaps that let v3.10.0 ship a SEV-1)](00105-v3.11.0-stability-hardening/PLAN.md) - Complete

  - Released as v3.11.0 — closes the structural gaps that let v3.10.0 ship a SEV-1 print-on-stdout regression
  - **Phase 1**: H-1 acceptance gate now runs `install.sh` and `upgrade_version.sh` end-to-end against fresh fixture projects (would have caught v3.10.0)
  - **Phase 2**: 13th QA gate — `audit_capture_corruption.py` static check + integration matrix for `VAR=$(fn ...)` capture sites
  - **Phase 3**: All 16 `scripts/install/*.sh` helpers certified clean — 0 violations on every QA run
  - **Phase 4**: Parameterised self-bootstrap stanza now serves all four diagnostic scripts (`upgrade.sh`, `daemon-cli.sh`, `health-check.sh`, `init-handlers.sh`) with sha256 verification + per-(basename, sha) cache marker
  - **Phase 5**: `venv.sh::create_venv_at_path` hardlink→copy fallback now uses `print_warning` (silent fallback antipattern removed); pinned by `test_venv_sh_hardlink_fallback_loud.py`
  - **Phase 6**: Plan 00103 housekeeping (moved to `Completed/`, README index updated)
  - Bonus latent-bug fix: `install_version.sh:243` now reads `pyproject.toml` instead of `git rev-parse --short HEAD` (sister-bug to v3.10.0 SEV-1 — silent metadata-write skip)

- [00103: v3.9.1 — venv resolution fail-fast (narrow hotfix)](00103-v3.9.1-venv-resolution-failfast/PLAN.md) - Complete

  - Released as v3.9.1 — narrow hotfix for v3.9.0 regression where `paths.py:22 import tomllib` crashed under `python3 → 3.9` (RHEL/CentOS hosts); silent `2>/dev/null` + legacy fallback hid the crash
  - Five resolver sites fixed in place (no DRY consolidation — deferred to Plan 00104): `_resolve-venv.sh`, `venv-include.bash`, `venv_resolver.sh`, `init.sh::_resolve_python_cmd`, `venv.sh:261`
  - Bootstrap probe replaces `${HOOKS_DAEMON_PYTHON:-python3}` with explicit `python3.13/3.12/3.11` + open-ended `compgen` discovery (no Python-version ceiling)
  - **v1 superseded**: ambitious version bundled patch + DRY consolidation, returned three FATAL Opus reviews; split per reviewer recommendation
  - Closed out by Plan 00105 Phase 6 housekeeping

- [00104: v3.10.0 — venv resolver DRY + upgrade-flow resilience + production bug fixes](00104-v3.10.0-venv-resolver-dry-consolidation/PLAN.md) - Complete

  - Released as v3.10.0 — see GitHub releases for the published artifacts
  - Canonical resolver library `scripts/lib/resolve_venv.sh` — five resolver sites collapsed to thin shims
  - 12th QA gate: canonical-callers static-check prevents future drift
  - H-1 acceptance gate (`tests/acceptance/test_diagnostic_scripts.py`) wired into `RELEASING.md` Step 12.0 as BLOCKING
  - Issue #4 root-cause fix: `cli.py:1415` `.resolve()` drop (the bug that produced every `ModuleNotFoundError` in the field report)
  - Skill `upgrade.sh` self-bootstrap with sha256 verification (Issue #1)
  - Multi-host NFS fail-fast + `requires-python` cross-check (Phase 7)
  - Hot-path cache for `_resolve_python_cmd` (Phase 8)
  - QA: 12/12 PASSED, 8125 tests, 95.0% coverage

- [00098: Human-Friendly Markdown Tables](00098-human-friendly-markdown/PLAN.md) - Complete

  - PostToolUse handler `markdown_table_formatter` auto-formats .md files after Write/Edit via mdformat + mdformat-gfm
  - CLI subcommand `format-markdown` for ad-hoc batch formatting (file/directory/--check modes)
  - Batch-formatted 257 existing project markdown files
  - Gitignore safety for `.CLAUDE.md.pre-inject` added to installer and session-start checker

- [00097: Project Handler Upgrade Resilience](00097-project-handler-upgrade-resilience/PLAN.md) - Complete

  - Hotfix: daemon no longer crashes when project handlers miss abstract methods after upgrade
  - Actionable version-specific error messages, CLI exit code 1, upgrade guide v2.29→v2.30
  - Handler ABC checklist added to release process Step 6.5

- [00095: /optimise Skill for Config Analysis](00095-config-optimise-skill/PLAN.md) - Complete

  - New `/optimise` skill analyzing hooks-daemon config across 5 domains: Safety, Stop Quality, Plan Workflow, Code Quality, Daemon Settings
  - Generates prioritised recommendations with enable/disable commands for each finding
  - Bash-driven invoke.sh iterating handler domains and scoring against active config

- [00094: Stop Explainer & Auto-Continue](00094-claude-code-introspection-debug-agent/PLAN.md) - Complete

  - `auto_continue_stop` redesigned: `matches()` always fires (except `stop_hook_active=True`), routing in `handle()`
  - 4 branches: STOPPING BECAUSE → ALLOW; confirmation question → DENY+auto-continue; QA failure → DENY+fix; default → DENY+explain-or-continue
  - Stop event JSONL logger (`_log_stop_event()`); camelCase `stopHookActive` field support
  - Full TDD with regression tests; 8/8 QA; daemon verified live

- [00093: Fresh-Clone Install Guidance](00093-fresh-clone-install-guidance/PLAN.md) - Complete

  - Distinguish "daemon not installed" from "daemon not running" in init.sh
  - Fresh clones now see "read CLAUDE/LLM-INSTALL.md" instead of wrong "run restart" advice
  - New `_is_daemon_installed()` helper + `_HOOKS_DAEMON_NOT_INSTALLED` flag, 2 new tests

- [00092: CI Environment Graceful Degradation](00092-ci-environment-graceful-degradation/PLAN.md) - Complete

  - Config-based `ci_enabled` setting for daemon-unavailable behaviour
  - Default: fail open with one-time noise + state file; `ci_enabled: true`: fail closed with STOP message
  - Fixes broken Claude Code triage in GitHub Actions for projects with hooks daemon installed

- [00090: Command Redirection for Blocking Handlers](00090-snappy-greeting-cloud/PLAN.md) - Complete

  - Core command_redirection utility module with execute_and_save(), format_redirection_context(), cleanup_old_files()
  - Retrofitted gh_issue_comments, npm_command, pipe_blocker handlers with per-handler toggle
  - Fixed markdown_organization plan folder bug (ALLOW→DENY to prevent duplicate flat files)
  - Config, docs, and acceptance test infrastructure updated

- [00088: Hooks Daemon Install Bugs](00088-hooks-daemon-install-bugs/PLAN.md) - Complete

  - Fixed 6 install bugs: git remote prereq check, daemon error surfacing, version SSOT, effort level default, plan workflow bootstrap, handler profiles
  - New installer Steps 14-15: PLAN_WORKFLOW=yes and HANDLER_PROFILE=recommended|strict env vars

- [00084: Fix Inplace-Edit Blocker xargs Bypass](00084-fix-inplace-edit-blocker-xargs-bypass/PLAN.md) - Complete

  - Fixed `grep | xargs sed -i` bypassing the blocker via overly broad grep safety check
  - Clarified handler intent: block destructive file modification, allow read-only pipelines

- [00083: Fix validate_plan_number Hardcoded Plan Directory](00083-fix-validate-plan-number-hardcoded-dir/PLAN.md) - Complete

  - Fixed handler hardcoding `CLAUDE/Plan` instead of using configurable `track_plans_in_project`
  - Added `shares_options_with="markdown_organization"` for config inheritance

- [00082: Pseudo-Events & Nitpick Handler](00082-pseudo-events-nitpick-handler/PLAN.md) - Complete

  - Pseudo-event infrastructure: synthetic events triggered by real events with frequency control
  - Nitpick pseudo-event with dismissive/hedging language handlers reusing Stop handler patterns
  - PseudoEventDispatcher with setup functions, handler chains, and result merging
  - Integrated into DaemonController lifecycle (initialise + process_event)

- [00080: Generated HOOKS-DAEMON.md + Version Cache Flush](00080-generate-hooks-daemon-docs/PLAN.md) - Complete

  - `generate-docs` CLI command producing `.claude/HOOKS-DAEMON.md` from live config + handler metadata
  - Version cache flush fix in upgrade script + stale cache defense in daemon_stats
  - Installer integration (Step 13) and CLAUDE.md update to reference generated docs

- [00079: DismissiveLanguageDetectorHandler](00079-dismissive-language-detector-handler/PLAN.md) - Complete

  - Stop event advisory handler detecting dismissive language (pre-existing issue, out of scope, not our problem, defer/ignore)
  - Follows hedging_language_detector pattern, 57 unit tests, priority 58 (advisory range)

- [00078: Integrate SecurityAntipatternHandler](00078-integrate-security-antipattern-handler/PLAN.md) - Complete

  - Blocks Write/Edit of files containing hardcoded secrets (AWS, Stripe, GitHub tokens) and injection patterns (PHP eval/exec, JS innerHTML/eval)
  - Strategy Pattern: SecurityStrategy Protocol with per-language strategies (Secrets, PHP, JavaScript) and registry
  - 60 handler tests + ~40 strategy tests, OWASP A02/A03 coverage

- [00076: TDD Collocated Test Support](00076-tdd-collocated-test-support/PLAN.md) - Complete

  - Added `test_locations` config option with 3 styles: separate, collocated, __tests__/ subdir
  - Fixes false blocking of Go, React/Vitest/Jest, Dart collocated test conventions
  - Handler-only change (zero strategy modifications), 27 new tests

- [00075: LSP Enforcement Handler](00075-lsp-enforcement-handler/PLAN.md) - Complete

  - PreToolUse handler detecting Grep/Bash(grep/rg) symbol lookups, steers toward LSP tools
  - Configurable modes: block_once (default), advisory, strict; no_lsp_mode: block/advisory/disable
  - 59 unit tests, 96.28% coverage, 3 acceptance tests, all QA passing

- [00072: Bug Report Generator](00072-bug-report-generator/PLAN.md) - Complete

  - Added `bug-report` CLI subcommand generating structured markdown reports with full diagnostics
  - Skill integration via `/hooks-daemon bug-report` routing
  - 18 TDD unit tests, all QA checks passing

- [00070: Fix NoneType Priority Comparison Crash](00070-none-priority-crash/PLAN.md) - Complete

  - Fixed daemon crash when handler has `priority: null` in config (TypeError during chain sort)
  - Multi-layer defence: chain sort fallback, registry skip, project loader validation, Priority.DEFAULT constant
  - 4 regression tests, TDD implementation

- [00069: Restart Mode Preservation Advisory](00069-restart-mode-advisory/PLAN.md) - Complete

  - Prints advisory when daemon restarts with non-default mode active (e.g. unattended)
  - Shows lost mode and exact restore command; no output for default mode
  - 11 new tests, TDD implementation

- [00068: Daemon Modes System](00068-daemon-modes-system/PLAN.md) - Complete

  - Runtime-mutable daemon modes with "unattended" mode that blocks all Stop events unconditionally
  - ModeManager + ModeInterceptor pre-dispatch pattern, Controller/Server/CLI integration, /mode skill
  - 6 phases: constants, interceptor, controller, IPC, CLI, skill + config

- [00067: Fix Upgrade Early-Exit Skips Skill/Slash-Command Deployment](00067-fix-upgrade-early-exit-skips-deployments/PLAN.md) - Complete

  - Replaced minimal early-exit (daemon restart only) with full idempotent deployment sequence
  - Now re-deploys hook scripts, settings.json, .gitignore, slash commands, and skills when already at target version
  - Fixes projects on v2.16.0 that couldn't get skills deployed (added in Plan 00061) via re-running upgrade

- [00058: Fix PHP QA Suppression Pattern Gaps](00058-php-qa-suppression-pattern-gaps/PLAN.md) - Complete

  - Added 8 missing PHP suppression patterns (@phpstan-ignore, phpcs:disable/enable/ignoreFile, @codingStandards\*)
  - All patterns now blocked via strategy pattern; acceptance tests verified

- [00045: Proper Language Strategy](00045-proper-language-strategy/PLAN.md) - Complete

  - Unified three inconsistent language-aware systems into ONE canonical strategy pattern
  - Single `qa_suppression.py` handler with 11 language strategies (Python, Go, PHP, JS, Rust, Java, C#, Kotlin, Ruby, Swift, Dart)
  - Removed old individual QA suppression handlers; TDD handler updated to use `_project_languages`
  - Backward-compat config mapping in registry; old handlers fully deprecated and removed

- [00038: Library Handler Over-fitting](00038-library-handler-over-fitting/PLAN.md) - Cancelled

  - Superseded by Plan 00045 which resolved the core issue via unified language strategy pattern

- [00065: Version-Aware Config Migration Advisory System](00065-version-aware-config-migration/PLAN.md) - Complete

  - Machine-readable YAML manifests per version tracking all config changes (19 manifests v2.2.0→v2.15.2)
  - New `check-config-migrations` CLI command: compares user config against version range, reports new options
  - Integration tests against real manifests (31 tests) + unit TDD suite
  - LLM-UPDATE.md updated with Method 4 for version-specific advisory step

- [00066: Fix Plan File Race Condition](00066-plan-file-race-condition/PLAN.md) - Complete

  - Fixed TOCTOU race: `handle_planning_mode_write()` returned `ALLOW` after writing the redirect stub, causing Claude's Write tool to detect file modification and loop infinitely
  - Fix: return `DENY` (content already saved; block the Write tool from overwriting the stub)
  - Acceptance tested: single write attempt, DENY + "PLAN SAVED SUCCESSFULLY", content saved correctly

- [00064: PipeBlocker Strategy Pattern Redesign](00064-pipe-blocker-strategy-redesign/PLAN.md) - Complete

  - Replaced over-eager whitelist-only logic with three-tier whitelist/blacklist/unknown system
  - Added pipe_blocker strategy domain: 8 language strategies (Universal, Python, JS, Shell, Go, Rust, Java, Ruby)
  - Differentiated messages: blacklisted → "expensive command"; unknown → "unrecognized, add to extra_whitelist"
  - Full TDD coverage, QA suite green, daemon verified running

- [00062: Breaking Changes Lifecycle](00062-breaking-changes-lifecycle/PLAN.md) - Complete

  - Fixed systemic breaking changes documentation gap causing unknown handler errors during upgrades
  - Created historical upgrade guides for v2.10 through v2.13
  - Automated breaking changes detection in release process with upgrade guide template generation
  - Implemented smart upgrade validation with pre-flight checks and guide reading enforcement
  - Updated release notes format with BREAKING CHANGES sections
  - Total: 5842+ lines, 25 files created, 27 tests added, 7 phases completed

- [00061: Hooks Daemon User-Facing Skill](00061-hooks-daemon-user-skill/PLAN.md) - Complete

  - Deployed `/hooks-daemon` skill to user projects with 4 subcommands (upgrade, health, dev-handlers, logs)
  - Fixed v2.13.0 breaking change: enhanced error messages for plugin handler abstract method violations
  - Single skill with bash routing to wrapper scripts deployed during install/upgrade
  - Enhanced error formatter detects abstract method violations and provides version-aware guidance

- [00060: Release Blocker Handler](00060-release-blocker-handler/PLAN.md) - Complete

  - PROJECT HANDLER that blocks session ending during releases until acceptance tests complete
  - Detects release context by checking git status for modified version files
  - Priority 12 with terminal behaviour and infinite loop prevention
  - Addresses AI acceptance test avoidance behaviour from v2.13.0 release

- [00059: Fix MarkdownOrganizationHandler Completed/ Folder](00059-fix-markdown-handler-completed-folder/PLAN.md) - Complete

  - Fixed handler to allow edits to CLAUDE/Plan/Completed/, Cancelled/, Archive/ folders
  - Added \_PLAN_SUBDIRECTORIES constant for known subdirectories
  - Comprehensive test coverage with backward compatibility verified
  - Updated documentation in 5 affected plans (00048-00052)

- [00057: Single Daemon Process Enforcement](00057-single-daemon-process-enforcement/PLAN.md) - Complete

  - System-wide daemon process enforcement with automatic container detection
  - 40 new tests added, 95.1% coverage maintained, 0 regressions

- [00056: Fix DaemonLocationGuardHandler Whitelisting](00056-fix-daemon-location-guard-whitelisting/PLAN.md) - Complete

  - Removed incorrect official upgrade command whitelisting pattern
  - Updated guidance with correct upgrade process using curl and bash upgrade script
  - Test count reduced from 15 to 14 tests, acceptance tests from 2 to 1
  - All QA checks pass, daemon loads successfully

- [00055: Fix TDD Handler Path Detection — Support Multiple Test Directory Conventions](00055-tdd-handler-multi-path-detection/PLAN.md) - Complete

  - TDD enforcement handler now tries multiple candidate test paths (Python `tests/unit/`, PHP PSR-4 mirror, Java `src/test/`, Go co-located, Ruby `spec/`) before blocking, eliminating false positives …

- [00054: Lint-on-Edit Handler with Strategy Pattern](00054-lint-on-edit-strategy-pattern/PLAN.md) - Complete

  - Language-aware lint validation handler using Strategy Pattern (9 languages)
  - Shell/bash support added (default: bash -n, extended: shellcheck)
  - Per-language default and extended lint commands with config overrides
  - Full TDD, 145 tests (119 strategy + 26 handler), QA passing, daemon verified

- [00041: Project-Level Handlers First-Class DX](00041-project-handlers-first-class-dx/PLAN.md) - Complete

  - First-class project-level handler system: auto-discovery, CLI scaffolding/validation/testing, examples, docs
  - All 5 phases complete: core infrastructure, CLI DX, documentation, dogfooding, release prep

- [00048: Repository Cruft Cleanup](00048-repo-cruft-cleanup/PLAN.md) - Complete

  - Spurious files deleted, empty plans removed, auto-named folders renamed

- [00026: generate-playbook CLI (completes Plan 00025)](00026-generate-playbook-cli/PLAN.md) - Complete

  - Implemented the missing `generate-playbook` CLI command that closed out Plan 00025's programmatic acceptance-testing system

- [00022: System Package Safety Handlers](00022-system-package-safety-handlers/PLAN.md) - Complete

  - Five safety handlers blocking dangerous system-package patterns (pip `--break-system-packages`, `sudo pip`, `curl | bash`, `chmod 777`, global npm advisory); GitHub Issue #11

- [00053: LLM QA Wrapper Script](00053-llm-qa-wrappers/PLAN.md) - Complete

  - Unified `scripts/qa/llm_qa.py` producing ~16 lines vs 200+ from run_all.sh
  - Fixed run_type_check.sh ANSI color codes breaking JSON error parsing
  - Fixed Handler missing \_project_languages in __slots__/type annotation

- [00052: LLM Command Wrapper Guide & Handler Integration](00052-llm-command-wrapper-guide/PLAN.md) - Complete

  - Language-agnostic guide shipped with daemon, utility for path resolution, handler advisory references guide

- [00051: Critical Thinking Advisory Handler](00051-critical-thinking-advisory/PLAN.md) - Complete

  - UserPromptSubmit handler with multi-gate filter (length + random + cooldown)

- [00050: Display Config Key in Handler Block/Deny Output](00050-handler-config-key-in-errors/PLAN.md) - Complete

  - Append fully-qualified config path to every DENY/ASK message (PHPStan-inspired UX)
  - Implemented at FrontController/EventRouter level (zero handler modifications)

- [00049: NPM Handler - LLM Command Detection & Advisory Mode](00049-npm-handler-llm-detection/PLAN.md) - Complete

  - Convert NPM handlers from hard blocking to smart advisory based on llm: command detection
  - Created shared utils/npm.py detection utility, updated both handlers

- [00047: User Feedback Resolution (v2.10.0)](00047-user-feedback-resolution/PLAN.md) - Complete

  - Fixed ghost stats_cache_reader handler in default config (caused DEGRADED MODE)
  - Deduplicated all handler priorities in yaml.example (18+ duplicates resolved)
  - Auto-create .claude/.gitignore, non-fatal installer exit, UV_LINK_MODE=copy
  - Socket path discovery file for init.sh/Python fallback path agreement
  - Documentation consistency fixes in LLM-INSTALL.md and LLM-UPDATE.md

- [00037: Daemon Data Layer](00037-daemon-data-layer/PLAN.md) - Complete

  - Persistent state and transcript access for daemon data layer

- [00046: Upgrade System Overhaul](00046-upgrade-system-overhaul/PLAN.md) - Complete (2026-02-11)

  - Fixed Layer 1 checkout ordering, dropped legacy fallback, Python 3.11+ version detection
  - AF_UNIX socket path length validation with XDG_RUNTIME_DIR fallback chain
  - Config validation UX with user-friendly Pydantic error formatting
  - Updated LLM-UPDATE.md documentation

- [00043: Robust Upgrade Detection & Repair](00043-robust-upgrade-detection/PLAN.md) - 🟢 Complete (2026-02-10)

  - Added fallback detection signal (`.claude/hooks-daemon/.git`) for broken installs missing config
  - Updated both `project_detection.sh` and `upgrade.sh` with multi-signal detection
  - `NEEDS_CONFIG_REPAIR` flag set when config missing, Layer 2 auto-repairs during upgrade
  - **Completed**: 2026-02-10

- [00034: Library/Plugin Separation and QA Sub-Agent Integration](00034-library-plugin-separation-qa/PLAN.md) - Complete (2026-02-10)

  - Moved dogfooding_reminder from library to plugin system
  - Created CLAUDE/QA.md documenting complete QA pipeline
  - Updated run_all.sh with sub-agent QA reminder
  - Plugin accidentally deleted by 3642c29, restored from git history
  - **Completed**: 2026-02-10

- [00041: DRY Install/Upgrade Architecture Refactoring](00041-dry-install-upgrade-architecture/PLAN.md) - 🟢 Complete (2026-02-10)

  - Eliminated ~800 lines of duplication between install.sh, install.py, and upgrade.sh
  - Two-layer architecture: Layer 1 (curl-fetched stable) + Layer 2 (version-specific modular)
  - Config preservation engine: Python diff/merge/validate with 82 tests
  - 14 composable bash modules in scripts/install/
  - install.sh: 307→116 lines, upgrade.sh: 612→134 lines
  - **Completed**: 2026-02-10

- [00042: Fix Auto-Continue Stop Handler Bug](00042-auto-continue-stop-bug/PLAN.md) - 🟢 Complete (2026-02-10)

  - Fixed camelCase `stopHookActive` field not detected (infinite loop risk)
  - Added diagnostic logging throughout `matches()` for future debugging
  - 7 new integration tests covering full DaemonController flow
  - **Completed**: 2026-02-10

- [00039: Handler Config Key Consistency](00039-handler-config-key-consistency/PLAN.md) - 🟢 Complete (2026-02-10)

  - Fixed design flaw where HandlerID constants were ignored by registry
  - Made HandlerID constants actual SSOT for config keys (eliminated auto-generation)
  - Fixed 5 mismatches: python/php/go QA suppressions, suggest_statusline, session_cleanup
  - Added validation with audit script (0 mismatches found post-fix)
  - Bonus: Eliminated ALL duplicate priority warnings in daemon logs
  - **Completed**: 2026-02-10

- [00033: Status Line Enhancements (PowerShell Port)](00033-statusline-enhancements/PLAN.md) - 🟡 Complete with reduced scope (2026-02-09)

  - Scope reduced: OAuth tokens blocked from third-party API use since Jan 2026
  - API-based features (progress bars, usage tracking, reset times) all cancelled
  - Delivered: ThinkingModeHandler with thinking On/Off + effortLevel display
  - **Completed**: 2026-02-09

- [00040: Playbook Generator Plugin Support](00040-playbook-generator-plugin-support/PLAN.md) - 🟢 Complete (2026-02-09)

  - Added plugin handler support to acceptance test playbook generator
  - Modified cli.py to load plugins via PluginLoader and pass to PlaybookGenerator
  - Updated PlaybookGenerator to iterate both library and plugin handlers, sorted by priority
  - Fixed plugin loader to handle Handler suffix (tries ClassName and ClassNameHandler)
  - Fixed plugin config format for dogfooding plugin
  - Verified: 68 handlers in playbook (67 library + 1 dogfooding plugin)
  - **Completed**: 2026-02-09

- [00039: Progressive Verbosity & Data Layer Handler Enhancements](00039-progressive-verbosity-data-layer/PLAN.md) - 🟢 Complete (2026-02-09)

  - Implemented count_blocks_by_handler() in HandlerHistory
  - Added progressive verbosity to PipeBlocker, SedBlocker, DestructiveGit (3 tiers each)
  - Added block count display in DaemonStats status line
  - Saves tokens by being terse on first block, verbose only when needed
  - All 5 phases complete with full 3-layer QA verification
  - **Completed**: 2026-02-09

- [00021: Language-Specific Handlers](00021-language-specific-handlers/PLAN.md) - 🟢 Complete (2026-02-06)

  - Refactored Python, Go, PHP QA suppression handlers to use LanguageConfig
  - Eliminated ~18 lines of hardcoded pattern duplication
  - Created single source of truth for language-specific patterns
  - All handlers now uniform structure (128 lines each)
  - 4-Gate verification: All gates passed (Gate 4 veto overridden)
  - **Completed**: 2026-02-06 (GitHub Issue #12)

- [003: Planning Mode Integration](003-planning-mode-project-integration/PLAN.md) - 🟢 Complete (2026-02-06)

  - Implemented planning mode write interception in markdown_organization handler
  - Auto-calculates plan numbers, creates folders, writes PLAN.md to project structure
  - Config integration with track_plans_in_project and plan_workflow_docs options
  - 28 comprehensive tests covering planning mode detection and integration
  - **Completed**: 2026-02-06 (all 8 phases implemented)

- [00031: Lock File Edit Blocker Handler](00031-lock-file-edit-blocker/PLAN.md) - 🟢 Complete (2026-02-06)

  - Implemented PreToolUse handler to block direct editing of package manager lock files
  - 225-line handler, 564-line test suite with 45 tests
  - Protects 14 lock file types across 8 ecosystems (npm, pip, composer, cargo, etc.)
  - Priority 10 safety handler with educational error messages
  - **Completed**: 2026-02-06 (GitHub Issue #19)

- [00030: Agent Team Workflow Documentation](00030-agent-team-documentation/PLAN.md) - 🟢 Complete (2026-02-06)

  - Created comprehensive CLAUDE/AgentTeam.md (752 lines)
  - Documented worktree isolation, daemon management, and merge protocol
  - Captured lessons from Wave 1 parallel execution POC
  - Cross-referenced Worktree.md throughout for complete workflow
  - **Completed**: 2026-02-06

- [00029: Fix Markdown Handler to Allow Memory Writes](00029-fix-markdown-handler-memory/PLAN.md) - 🟢 Complete (2026-02-06)

  - Fixed markdown_organization handler blocking Claude Code auto memory
  - Scoped enforcement to project-relative paths only
  - Allows writes to `/root/.claude/projects/` (outside project root)
  - Added comprehensive tests for path scoping logic
  - **Completed**: 2026-02-06

- [00028: Daemon CLI Explicit Paths for Worktree Isolation](00028-daemon-cli-explicit-paths/PLAN.md) - 🟢 Complete (2026-02-06)

  - Added --pid-file and --socket CLI flags to all daemon commands
  - Fixes worktree daemon cross-kill issue with explicit path overrides
  - Maintains backward compatibility (flags are optional)
  - Enables safe multi-daemon worktree workflows
  - **Completed**: 2026-02-06

- [00025: Programmatic Acceptance Testing System](00025-programmatic-acceptance-tests/PLAN.md) - 🟢 Complete (2026-02-06)

  - Created AcceptanceTest dataclass with validation
  - Made Handler.get_acceptance_tests() REQUIRED (@abstractmethod)
  - Implemented playbook generator with plugin discovery
  - Migrated ALL 63 handlers to programmatic tests
  - CLI command outputs to STDOUT (ephemeral playbooks)
  - Full plugin support with automatic discovery
  - Replaced manual PLAYBOOK.md with GENERATING.md
  - **Completed**: 2026-02-06 (GitHub Issue #18)

- [00027: Plan Completion Move Advisor](00027-plan-completion-move-advisor/PLAN.md) - 🟢 Complete (2026-02-06)

  - Added PreToolUse handler to detect plan completion markers
  - Advisory reminder for git mv to Completed/ folder
  - Reminds about README.md updates and plan statistics
  - **Completed**: 2026-02-06

- [00023: LLM Upgrade Experience Improvements](00023-llm-upgrade-experience/PLAN.md) - 🟢 Complete (2026-02-06)

  - Created location detection and self-locating upgrade script
  - Improved LLM-UPDATE.md with clear copy-paste instructions
  - Softened error messages during upgrade to avoid investigation loops
  - **Completed**: 2026-02-06 (GitHub Issue #16)

- [00020: Configuration Validation at Daemon Startup](00020-config-validation-startup/PLAN.md) - 🟢 Complete (2026-02-06)

  - Implemented config validation at daemon startup with graceful fail-open
  - Added degraded mode for invalid configurations
  - Standardized error handling across all code paths
  - **Completed**: 2026-02-06 (GitHub Issue #13)

- [00019: Orchestrator-Only Mode](00019-orchestrator-only-mode/PLAN.md) - 🟢 Complete (2026-02-06)

  - Created optional handler to enforce orchestration-only pattern
  - Blocks work tools, allows only Task delegation
  - Configurable read-only Bash prefix allowlist
  - **Completed**: 2026-02-06 (GitHub Issue #14)

- [00016: Comprehensive Handler Integration Tests](00016-comprehensive-handler-integration-tests/PLAN.md) - 🟢 Complete (2026-02-06)

  - Achieved 100% handler coverage in integration tests
  - Used parametrized tests for multiple scenarios per handler
  - Catches initialization failures and silent handler failures
  - Added 2,270 lines across 10 test files
  - **Completed**: 2026-02-06

- [00014: Eliminate CWD, Implement Calculated Constants](00014-eliminate-cwd-calculated-constants/PLAN.md) - 🟢 Complete (2026-02-06)

  - Created ProjectContext singleton with all project constants calculated once at daemon startup
  - Eliminated all `Path.cwd()` calls from handler and core code (only CLI discovery remains, acceptable)
  - `get_workspace_root()` falls back to ProjectContext instead of CWD
  - FAIL FAST on uninitialized context (RuntimeError)
  - Comprehensive tests for singleton lifecycle, git URL parsing, mode detection
  - **Completed**: 2026-02-06

- [00008: Fail-Fast Error Hiding Audit](00008-fail-fast-error-hiding-audit/PLAN.md) - 🟢 Complete (2026-02-05)

  - Fixed all 22 error hiding violations across 13 files
  - Created unified daemon.strict_mode for all fail-fast behavior
  - Replaced bare except blocks with specific exception types
  - Added comprehensive logging and fail-fast paths
  - **Completed**: 2026-02-05

- [00007: Handler Naming Convention Fix](00007-handler-naming-convention-fix/PLAN.md) - 🟢 Complete (2026-02-04)

  - Fixed handler naming convention conflict (config keys without \_handler suffix)
  - Superseded and completed by Plan 00012 (comprehensive constants system)
  - All handlers now use HandlerID constants with correct naming
  - **Completed**: 2026-02-04 (via Plan 00012)

- [00017: Acceptance Testing Playbook](00017-acceptance-testing-playbook/PLAN.md) - 🟢 Complete (2026-01-30)

  - Created CLAUDE/AcceptanceTests/ directory structure
  - Evolved to programmatic acceptance testing approach (Plan 00025)
  - Initial manual playbook concept archived, replaced by dynamic generation
  - **Completed**: 2026-01-30

- [00013: Pipe Blocker Handler](00013-pipe-blocker-handler/PLAN.md) - 🟢 Complete (2026-01-29)

  - Implemented handler to block dangerous pipe operations (expensive commands piped to tail/head)
  - 70 comprehensive tests with 100% pass rate
  - Whitelist support for safe commands (grep, awk, jq, sed, etc.)
  - Clear error messages with temp file suggestions
  - **Completed**: 2026-01-29

- [00009: Status Line Handlers Enhancement](00009-abundant-puzzling-cray/PLAN.md) - 🟢 Complete (2026-02-05)

  - Fixed schema validation for null context_window fields
  - Implemented account_display and usage_tracking handlers
  - Added stats_cache_reader utility for ~/.claude/stats-cache.json
  - 73 tests passing with excellent coverage
  - **Completed**: 2026-02-05

- [00006: Daemon-Based Status Line System](00006-eager-popping-nebula/PLAN.md) - 🟢 Complete (2026-02-04)

  - Implemented STATUS_LINE event type and bash hook entry point
  - Created 6 status line handlers (git_repo_name, account_display, model_context, usage_tracking, git_branch, daemon_stats)
  - Added SessionStart suggestion handler
  - Full integration with special response formatting
  - **Completed**: 2026-02-04

- [00004: Final Workspace Test](00004-final-workspace-test/PLAN.md) - 🟢 Complete (2026-02-05)

  - Verified daemon.strict_mode implementation and testing
  - Confirmed single unified fail-fast configuration
  - Feature deployed and enabled in dogfooding configuration
  - **Completed**: 2026-02-05

- [00012: Eliminate ALL Magic Strings and Magic Numbers](00012-eliminate-magic-strings/PLAN.md) - 🟢 Complete (2026-02-04)

  - Created comprehensive constants system (12 modules: HandlerID, EventID, Priority, Timeout, Paths, Tags, ToolName, ConfigKey, Protocol, Validation, Formatting)
  - Built custom QA checker with AST-based magic value detection (8 rules)
  - Fixed 320 violations across entire codebase (179 tags, 51 handler names, 41 tool names, 39 priorities, 7 timeouts, 3 config keys)
  - Migrated all 54 handlers to use constants (zero magic strings/numbers remaining)
  - Centralized naming conversion utilities (eliminated \_to_snake_case duplication)
  - Integrated QA checker into CI/CD pipeline (runs first, fail fast)
  - **Completed**: 2026-02-04

- [00024: Plugin System Fix](00024-plugin-system-fix/PLAN.md) - 🟢 Complete (2026-02-04)

  - Fixed configuration format mismatch (PluginsConfig model is source of truth)
  - Integrated plugin loading into DaemonController lifecycle (THE CORE FIX)
  - Made duplicate priorities deterministic (sort by priority, then name)
  - Added helpful error messages for validation failures
  - Added acceptance test validation for plugin handlers
  - Updated all documentation with event_type requirement
  - **Completed**: 2026-02-04 (GitHub Issue #17)

- [00018: Fix Container/Host Environment Switching](00018-container-host-environment-switching/PLAN.md) - 🟢 Complete (2026-01-30)

  - Decoupled hook hot path from venv Python (bash path computation, system python3 socket client)
  - Added jq-based error emission with event-specific formatting
  - Added venv health validation with fail-fast and `repair` CLI command
  - Zero new runtime dependencies
  - **Completed**: 2026-01-30 (GitHub Issue #15)

- [00011: Handler Dependency System](00011-handler-dependency-system/PLAN.md) - 🟢 Complete (2026-01-29)

  - Implemented handler options inheritance via shares_options_with attribute
  - Added config validation to enforce parent-child dependencies (FAIL FAST)
  - Eliminated config duplication between markdown_organization and plan_number_helper
  - Removed YAML anchors, replaced hasattr() hack with generic options inheritance
  - Two-pass registry algorithm for proper options merging
  - **Completed**: 2026-01-29

- [00010: CLI and Server Coverage Improvement to 98%](00010-cli-server-coverage-improvement/PLAN.md) - 🟢 Complete (2026-01-29)

  - Improved cli.py coverage from 74.31% to 99.63%
  - Improved server.py coverage from 88.83% to 96.95%
  - Overall project coverage improved from 93.72% to 97.04%
  - Added 62 new tests covering fork logic, exception paths, async operations
  - **Completed**: 2026-01-29 (Opus agent execution)

- [002: Fix Silent Handler Failures](002-fix-silent-handler-failures/PLAN.md) - 🟢 Complete

  - Fix broken handlers (BashErrorDetector, AutoApproveReads, Notification)
  - Add input schema validation (toggleable)
  - Add sanity checks for required fields

- [001: Test Fixture Validation Against Real Claude Code Events](001-test-fixture-validation/PLAN.md) - 🟢 Complete (2026-01-27)

  - Validated all test fixtures against real daemon logs
  - Identified critical handler failures
  - Implemented HOOKS_DAEMON_LOG_LEVEL env var
  - Generated verification reports
  - **Completed**: 2026-01-27 in ~1 hour (parallel execution)
