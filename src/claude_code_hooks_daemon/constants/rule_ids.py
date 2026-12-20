"""Rule identifier constants — single source of truth for all rule IDs.

Rule IDs are a PUBLIC CONTRACT (Decision D, Plan 00116): they appear in
user CLAUDE.md and in block messages. Once assigned, a rule ID MUST NOT be
renamed without a breaking-change upgrade guide entry.

Naming convention: ``R-`` prefix, then SCREAMING-KEBAB-CASE.
Example: ``R-GIT-RESET-HARD``.

Usage::

    from claude_code_hooks_daemon.constants.rule_ids import RuleID

    rule = Rule(
        rule_id=RuleID.GIT_RESET_HARD,
        blocked="`git reset --hard`",
        ...
    )
"""


class RuleID:
    """Single source of truth for all rule identifiers.

    All values follow the ``R-SCREAMING-KEBAB-CASE`` convention and must be
    unique across the entire codebase.  Any rename is a breaking change and
    MUST be documented in the upgrade guide.
    """

    # ------------------------------------------------------------------
    # destructive_git handler — 14 rules (Decision B: per-rule granularity).
    # The last five close spellings Plan 00412 class 6 measured as reachable:
    # the handler already denied `git checkout -- <file>`, so discarding the
    # working tree was judged worth guarding, and `git checkout -f` reached the
    # same outcome untouched.
    # ------------------------------------------------------------------

    #: git reset --hard — permanently destroys all uncommitted changes.
    GIT_RESET_HARD: str = "R-GIT-RESET-HARD"

    #: git clean -f — permanently deletes untracked files.
    GIT_CLEAN_FORCE: str = "R-GIT-CLEAN-FORCE"

    #: git checkout [REF] -- <file> — discards all local changes to a file.
    GIT_CHECKOUT_DISCARD: str = "R-GIT-CHECKOUT-DISCARD"

    #: git restore <file> — discards working-tree changes (--staged is allowed).
    GIT_RESTORE: str = "R-GIT-RESTORE"

    #: git stash drop — permanently destroys a stash entry.
    GIT_STASH_DROP: str = "R-GIT-STASH-DROP"

    #: git stash clear — permanently destroys all stash entries.
    GIT_STASH_CLEAR: str = "R-GIT-STASH-CLEAR"

    #: git push --force — can overwrite remote history and destroy team work.
    GIT_PUSH_FORCE: str = "R-GIT-PUSH-FORCE"

    #: git branch -D — force-deletes a branch without checking if it is merged.
    GIT_BRANCH_FORCE_DELETE: str = "R-GIT-BRANCH-FORCE-DELETE"

    #: git worktree remove — loses dirty files, ignored work or an unheld HEAD.
    GIT_WORKTREE_REMOVE_FORCE: str = "R-GIT-WORKTREE-REMOVE-FORCE"

    #: A patch saved where git does not track it, then the worktree/branch destroyed.
    GIT_EVACUATE_THEN_DESTROY: str = "R-GIT-EVACUATE-THEN-DESTROY"

    #: git worktree prune, or worktree remove of a record the other side of a shared
    #: checkout may own — deletes that side's live worktree registration.
    GIT_WORKTREE_PRUNE_OTHER_SIDE: str = "R-GIT-WORKTREE-PRUNE-OTHER-SIDE"

    #: A raw git commit, merge or push run in the plans meta worktree (hybrid
    #: storage) — skips the plan gates that `plans commit` / `plans push` run.
    GIT_META_WORKTREE_RAW: str = "R-GIT-META-WORKTREE-RAW"

    #: a typed `git update-ref` of a ref under `refs/hooks-daemon/`, or a force-reset of an
    #: existing branch whose old tip the new revision does not contain.
    GIT_REF_REWRITE: str = "R-GIT-REF-REWRITE"

    #: git commit --amend — rewrites the previous commit.
    GIT_COMMIT_AMEND: str = "R-GIT-COMMIT-AMEND"

    #: creating a branch while the open work branches are past ``branches.wip.cap`` plus
    #: ``wip.creation_grace`` (up to the grace past the cap it only warns; with a grace
    #: of 0 it denies at the cap).
    BRANCH_WIP_CAP: str = "R-BRANCH-WIP-CAP"

    #: creating a named branch in a ``branches.mode: single-branch`` repository.
    BRANCH_SINGLE_BRANCH_MODE: str = "R-BRANCH-SINGLE-BRANCH-MODE"

    #: a staged-only rescue creation past ``branches.rescue.staged_cap`` standing rescues.
    BRANCH_RESCUE_CAP: str = "R-BRANCH-RESCUE-CAP"

    #: creating a branch while an unmerged, unparked branch is at the dormancy block stage.
    BRANCH_DORMANT: str = "R-BRANCH-DORMANT"

    #: creating a branch while the parked pool is past its cap or holds a stale parked branch.
    BRANCH_PARKED_POOL: str = "R-BRANCH-PARKED-POOL"

    #: creating a branch while the merged-not-deleted pool is past its cap or holds a stale branch.
    BRANCH_MERGED_POOL: str = "R-BRANCH-MERGED-POOL"

    #: a stop that leaves a dirty worktree, unpushed commits or a merged branch behind.
    BRANCH_STOP_GUARD: str = "R-BRANCH-STOP-GUARD"

    #: a sub-agent stop that leaves a dirty worktree, unpushed commits or a merged branch behind.
    BRANCH_SUBAGENT_STOP_GUARD: str = "R-BRANCH-SUBAGENT-STOP-GUARD"

    #: git checkout -f/--force — discards the working tree without naming a file.
    GIT_CHECKOUT_FORCE: str = "R-GIT-CHECKOUT-FORCE"

    #: git switch -f/--discard-changes — the `switch` spelling of the same loss.
    GIT_SWITCH_FORCE: str = "R-GIT-SWITCH-FORCE"

    #: git reflog expire --expire=now — cuts the recovery net other rules rely on.
    GIT_REFLOG_EXPIRE: str = "R-GIT-REFLOG-EXPIRE"

    #: git gc --prune=now — drops unreachable objects immediately.
    GIT_GC_PRUNE_NOW: str = "R-GIT-GC-PRUNE-NOW"

    #: git filter-branch / filter-repo — rewrites every commit in the history.
    GIT_FILTER_HISTORY: str = "R-GIT-FILTER-HISTORY"

    #: git push --delete / git push <remote> :<name> — deletes a ref on the remote; refused as typed, use delete-branch --remote-only.
    GIT_PUSH_DELETE_REMOTE: str = "R-GIT-PUSH-DELETE-REMOTE"

    #: A git command that may destroy changes and that no specific rule could name
    #: (fail closed: the command could not be read in full).
    GIT_DESTRUCTIVE_UNREADABLE: str = "R-GIT-DESTRUCTIVE-UNREADABLE"

    # ------------------------------------------------------------------
    # sed_blocker handler
    # ------------------------------------------------------------------

    #: sed -i / sed -e — in-place file editing via Bash; use Edit tool instead.
    SED_FILE_MODIFICATION: str = "R-SED-FILE-MODIFICATION"

    # ------------------------------------------------------------------
    # pipe_blocker handler
    # ------------------------------------------------------------------

    #: Piping to tail — truncates output and causes information loss.
    PIPE_TO_TAIL: str = "R-PIPE-TO-TAIL"

    #: Piping to head — truncates output and causes information loss.
    PIPE_TO_HEAD: str = "R-PIPE-TO-HEAD"

    # ------------------------------------------------------------------
    # dangerous_permissions handler
    # ------------------------------------------------------------------

    #: chmod 777 / chmod a+w / chmod o+w — world-writable permissions.
    CHMOD_WORLD_WRITABLE: str = "R-CHMOD-WORLD-WRITABLE"

    # ------------------------------------------------------------------
    # curl_pipe_shell handler
    # ------------------------------------------------------------------

    #: curl URL | bash — executes untrusted remote code without inspection.
    CURL_PIPE_SHELL: str = "R-CURL-PIPE-SHELL"

    # ------------------------------------------------------------------
    # git_stash handler (stash push — distinct from stash drop/clear above)
    # ------------------------------------------------------------------

    #: git stash / git stash push — stashes get forgotten; use WIP commits.
    GIT_STASH_PUSH: str = "R-GIT-STASH-PUSH"

    # ------------------------------------------------------------------
    # root_recursion_guard handler
    # ------------------------------------------------------------------

    #: A recursive scanner (grep -r, find, rg, ...) rooted at /, /proc, /sys,
    #: /home, /root, ~ or $HOME — walks the entire filesystem.
    ROOT_RECURSION_CATASTROPHIC: str = "R-ROOT-RECURSION-CATASTROPHIC"

    # ------------------------------------------------------------------
    # dangerous_permissions handler (sudo_pip/pip_break_system are separate)
    # ------------------------------------------------------------------

    #: sudo pip install — installing as root corrupts the OS-managed Python.
    SUDO_PIP_INSTALL: str = "R-SUDO-PIP-INSTALL"

    #: pip install --break-system-packages — bypasses PEP 668 protection.
    PIP_BREAK_SYSTEM_PACKAGES: str = "R-PIP-BREAK-SYSTEM-PACKAGES"

    # ------------------------------------------------------------------
    # host_command_guard handler (Plan 00483 Task 2.2, owner ruling A6)
    # ------------------------------------------------------------------

    #: docker run -v /:/host — mounts the host root into a container.
    DOCKER_ROOT_MOUNT: str = "R-DOCKER-ROOT-MOUNT"

    #: gh auth token — prints the GitHub OAuth token into the transcript.
    GH_AUTH_TOKEN: str = "R-GH-AUTH-TOKEN"

    #: pip install --index-url / -i / --extra-index-url naming a non-PyPI index; human only.
    PIP_NON_PYPI_INDEX: str = "R-PIP-NON-PYPI-INDEX"

    #: crontab -r — deletes every scheduled job with no undo; human only.
    CRONTAB_REMOVE: str = "R-CRONTAB-REMOVE"

    # ------------------------------------------------------------------
    # plan_time_estimates handler
    # ------------------------------------------------------------------

    #: Time/date estimates in a plan document — plans describe WHAT, not WHEN.
    PLAN_TIME_ESTIMATE: str = "R-PLAN-TIME-ESTIMATE"

    # ------------------------------------------------------------------
    # ask_user_question_blocker handler
    # ------------------------------------------------------------------

    #: AskUserQuestion missing the required 'ASKING BECAUSE:' justification prefix.
    ASK_USER_QUESTION_UNJUSTIFIED: str = "R-ASK-USER-QUESTION-UNJUSTIFIED"

    # ------------------------------------------------------------------
    # plan_qa_edit / plan_qa_commit_gate handlers (gate-level granularity)
    # ------------------------------------------------------------------

    #: A PLAN.md/README.md Write/Edit violates a block-level plan QA check.
    PLAN_QA_EDIT: str = "R-PLAN-QA-EDIT"

    #: A git commit violates a block-level plan QA cross-file invariant.
    PLAN_QA_COMMIT: str = "R-PLAN-QA-COMMIT"

    # ------------------------------------------------------------------
    # plan_close_approval handler (Plan 00367)
    # ------------------------------------------------------------------

    #: A PLAN.md flip to Complete/Cancelled/Superseded while
    #: plan_workflow.close_requires_human_approval is on and no human has
    #: recorded a one-shot approval for that plan.
    PLAN_CLOSE_APPROVAL: str = "R-PLAN-CLOSE-APPROVAL"

    # ------------------------------------------------------------------
    # merge_to_main_approval handler (Plan 00367 Phase 4)
    # ------------------------------------------------------------------

    #: A git merge in the main checkout on the default branch while
    #: worktree.merge_to_main_requires_human_approval is on and no human has
    #: recorded a one-shot approval for that branch.
    MERGE_TO_MAIN_APPROVAL: str = "R-MERGE-TO-MAIN-APPROVAL"

    #: A coordinator team seat's push, delete, world-writable chmod or merge
    #: into main with no cited questions-room line a declared human sent.
    HUMAN_APPROVAL_MISSING: str = "R-HUMAN-APPROVAL-MISSING"

    #: A test, build, lint or QA command in a session holding a teamchat seat
    #: with duty host (or with a probe that stops answering in a session that
    #: resolved a seat).
    HOST_SEAT_LANE: str = "R-HOST-SEAT-LANE"

    #: AskUserQuestion in a session holding a teamchat seat (#843).
    SEAT_ASK_QUESTION: str = "R-SEAT-ASK-QUESTION"

    #: EnterPlanMode in a session holding a teamchat seat (#843).
    SEAT_PLAN_MODE: str = "R-SEAT-PLAN-MODE"

    #: A permission prompt in a session holding a teamchat seat (#843).
    SEAT_PERMISSION_PROMPT: str = "R-SEAT-PERMISSION-PROMPT"

    # ------------------------------------------------------------------
    # docs_qa_edit / docs_qa_commit_gate handlers (gate-level granularity)
    # ------------------------------------------------------------------

    #: A documentation Write/Edit violates a block-level docs QA check.
    DOCS_QA_EDIT: str = "R-DOCS-QA-EDIT"

    #: A git commit violates a block-level docs QA staged-tree check.
    DOCS_QA_COMMIT: str = "R-DOCS-QA-COMMIT"

    # ------------------------------------------------------------------
    # staged_lint_gate handler
    # ------------------------------------------------------------------

    #: A staged file fails its cheap syntax check (a workflow: actions-qa) at commit time.
    STAGED_LINT_FAILURE: str = "R-STAGED-LINT-FAILURE"

    # ------------------------------------------------------------------
    # conflict_marker_commit_gate handler (Plan 00466 N211)
    # ------------------------------------------------------------------

    #: A commit whose added lines carry a merge-conflict marker.
    CONFLICT_MARKER_COMMIT: str = "R-CONFLICT-MARKER-COMMIT"

    #: git ran out of time reading what a commit records (ledger 00474 N346):
    #: an advisory, never a deny: nothing was checked and nothing was found.
    CONFLICT_MARKER_SCAN_TIMED_OUT: str = "R-CONFLICT-MARKER-SCAN-TIMED-OUT"

    # ------------------------------------------------------------------
    # auto_continue_stop handler (stop event; concept-level granularity)
    # ------------------------------------------------------------------

    #: Stop attempted with no 'STOPPING BECAUSE:' explanation.
    STOP_NO_REASON: str = "R-STOP-NO-REASON"

    #: Stop attempted by smuggling a rhetorical/tautological continue question.
    STOP_TAUTOLOGICAL_QUESTION: str = "R-STOP-TAUTOLOGICAL-QUESTION"

    #: Stop attempted right after an unresolved tool_use_error.
    STOP_AFTER_TOOL_ERROR: str = "R-STOP-AFTER-TOOL-ERROR"

    #: Stop attempted while a goal-ledger entry is still live/unexplained.
    STOP_GOAL_LEDGER: str = "R-STOP-GOAL-LEDGER"

    #: A main-thread stop that leaves workable issues for the next cron tick.
    STOP_IDLE_WITH_WORKABLE_ISSUE: str = "R-STOP-IDLE-WITH-WORKABLE-ISSUE"

    #: A coordinator's waiting stop with an owner-facing thread not recently bumped, notifying.
    STOP_OWNER_WAIT_UNBUMPED: str = "R-STOP-OWNER-WAIT-UNBUMPED"

    #: Stop attempted right after a QA tool's own output indicated failure.
    STOP_QA_FAILURE: str = "R-STOP-QA-FAILURE"

    #: An [awaiting-human] stop with no one-off stand-in cron scheduled.
    STOP_STAND_IN_MISSING: str = "R-STOP-STAND-IN-MISSING"

    #: Stop attempted after asking a non-rhetorical confirmation question.
    STOP_CONFIRMATION_QUESTION: str = "R-STOP-CONFIRMATION-QUESTION"

    # ------------------------------------------------------------------
    # ancestry_preserving_merge handler — 12 rules (one per route, issue #629)
    # ------------------------------------------------------------------

    #: git merge --squash — severs ancestry, git branch -d refuses forever.
    GIT_MERGE_SQUASH: str = "R-GIT-MERGE-SQUASH"

    #: gh pr merge --squash — GitHub's squash-merge integration button.
    GH_PR_MERGE_SQUASH: str = "R-GH-PR-MERGE-SQUASH"

    #: gh pr merge --rebase — GitHub's rebase-merge integration button.
    GH_PR_MERGE_REBASE: str = "R-GH-PR-MERGE-REBASE"

    #: git rebase rewriting its todo list (--autosquash, scripted sequence editor, --exec).
    GIT_REBASE_SQUASH: str = "R-GIT-REBASE-SQUASH"

    #: git commit --fixup / --squash — a commit made only to be folded away.
    GIT_COMMIT_SQUASH: str = "R-GIT-COMMIT-SQUASH"

    #: git reset --soft/--mixed then git commit, or a bare reset --soft on the default branch.
    GIT_RESET_SQUASH: str = "R-GIT-RESET-SQUASH"

    #: git merge/pull fast-forwarding the default branch onto other work (issue #629).
    GIT_MERGE_FF_DEFAULT: str = "R-GIT-MERGE-FF-DEFAULT"

    #: git push adding a non-merge commit to the default branch (issue #629).
    GIT_PUSH_NON_MERGE_DEFAULT: str = "R-GIT-PUSH-NON-MERGE-DEFAULT"

    #: git cherry-pick / rebase / rebasing pull while the default branch is checked out.
    GIT_REAPPLY_DEFAULT: str = "R-GIT-REAPPLY-DEFAULT"

    #: git push landing a cherry-picked or rebased copy of another branch's commit (Plan 00655).
    GIT_PUSH_RELANDED_TOPIC: str = "R-GIT-PUSH-RELANDED-TOPIC"

    #: gh command switching on squash/rebase merges, linear history or force pushes.
    FORGE_LINEAR_SETTING: str = "R-FORGE-LINEAR-SETTING"

    #: gh api write to git/refs/heads/<default> — moves the default branch like a force push.
    GH_API_DEFAULT_REF_WRITE: str = "R-GH-API-DEFAULT-REF-WRITE"

    # ------------------------------------------------------------------
    # git_message_backtick handler
    # ------------------------------------------------------------------

    #: Unescaped backtick in a double-quoted git commit/tag message — executed, not quoted.
    GIT_MESSAGE_BACKTICK: str = "R-GIT-MESSAGE-BACKTICK"

    # ------------------------------------------------------------------
    # github_auto_close_keywords handler
    # ------------------------------------------------------------------

    #: A GitHub closing keyword + issue reference in a git/gh message — auto-closes on merge.
    GH_AUTO_CLOSE_KEYWORD: str = "R-GH-AUTO-CLOSE-KEYWORD"

    # ------------------------------------------------------------------
    # gh_issue_comments handler
    # ------------------------------------------------------------------

    #: gh issue view that does not request the comments — misses issue discussion context.
    GH_ISSUE_VIEW_NO_COMMENTS: str = "R-GH-ISSUE-VIEW-NO-COMMENTS"

    # ------------------------------------------------------------------
    # github_issue_assignment_guard handler (ships disabled for clients)
    # ------------------------------------------------------------------

    #: Issue-tied work on an issue nobody has claimed yet.
    GH_ISSUE_UNASSIGNED: str = "R-GH-ISSUE-UNASSIGNED"

    #: Issue-tied work on an issue that is assigned to someone else only.
    GH_ISSUE_ASSIGNED_ELSEWHERE: str = "R-GH-ISSUE-ASSIGNED-ELSEWHERE"

    #: Issue-tied work on an issue opened by an author nobody approved.
    GH_ISSUE_AUTHOR_NOT_APPROVED: str = "R-GH-ISSUE-AUTHOR-NOT-APPROVED"

    # ------------------------------------------------------------------
    # gh_pr_comments handler
    # ------------------------------------------------------------------

    #: gh pr view that does not request the comments — misses PR review discussion context.
    GH_PR_VIEW_NO_COMMENTS: str = "R-GH-PR-VIEW-NO-COMMENTS"

    # ------------------------------------------------------------------
    # worktree_create handler
    # ------------------------------------------------------------------

    #: a WorktreeCreate the handler refuses: an unplaceable seed entry or the branch cap.
    WORKTREE_CREATE_REFUSED: str = "R-WORKTREE-CREATE-REFUSED"

    # ------------------------------------------------------------------
    # worktree_file_copy handler
    # ------------------------------------------------------------------

    #: cp/mv/rsync between a worktree and the main repo — breaks isolation.
    WORKTREE_FILE_COPY: str = "R-WORKTREE-FILE-COPY"

    # ------------------------------------------------------------------
    # project_containment handler — 2 rules
    # ------------------------------------------------------------------

    #: A write whose target is named outside the repository root. Every other
    #: path rule is expressed in repo-relative coordinates, so such a target
    #: escapes them all rather than violating any one of them.
    WRITE_OUTSIDE_PROJECT_ROOT: str = "R-WRITE-OUTSIDE-PROJECT-ROOT"

    # ------------------------------------------------------------------
    # plan_number_helper handler — 2 rules
    # ------------------------------------------------------------------

    #: A bash discovery scan (ls/find/sort+tail) for the next plan number.
    PLAN_NUMBER_DISCOVERY: str = "R-PLAN-NUMBER-DISCOVERY"

    #: mkdir of a new NNNNN-name plan folder — claims a number unsynchronised.
    PLAN_FOLDER_MKDIR: str = "R-PLAN-FOLDER-MKDIR"

    # ------------------------------------------------------------------
    # plan_journal_guard handler
    # ------------------------------------------------------------------

    #: A journal entry written by hand rather than through mkplan.bash --journal.
    JOURNAL_HAND_WRITTEN_ENTRY: str = "R-JOURNAL-HAND-WRITTEN-ENTRY"

    # ------------------------------------------------------------------
    # tdd_enforcement handler
    # ------------------------------------------------------------------

    #: Creating a production source file with no corresponding test file yet.
    TDD_TEST_FIRST: str = "R-TDD-TEST-FIRST"

    # ------------------------------------------------------------------
    # qa_suppression handler
    # ------------------------------------------------------------------

    #: A QA suppression directive (noqa, type: ignore, eslint-disable, ...).
    QA_SUPPRESSION: str = "R-QA-SUPPRESSION"

    # ------------------------------------------------------------------
    # security_antipattern handler — 6 category rules (real category
    # structure: 5 OWASP-named mechanisms plus Rust's unsafe-memory outliers,
    # which fit none of the five).
    # ------------------------------------------------------------------

    #: eval/exec/new Function/__import__/instance_eval/yaml.load — code injection.
    SEC_CODE_INJECTION: str = "R-SEC-CODE-INJECTION"

    #: os.system/shell=True/shell_exec/proc_open/Runtime.exec/... — command injection.
    SEC_CMD_INJECTION: str = "R-SEC-CMD-INJECTION"

    #: pickle.load/Marshal.load/unserialize/ObjectInputStream/... — unsafe deserialisation.
    SEC_DESERIALISATION: str = "R-SEC-DESERIALISATION"

    #: innerHTML/dangerouslySetInnerHTML/document.write/template.HTML|JS|URL — XSS.
    SEC_XSS: str = "R-SEC-XSS"

    #: AWS/GitHub/Stripe keys, private key blocks — hardcoded credentials.
    SEC_HARDCODED_CREDS: str = "R-SEC-HARDCODED-CREDS"

    #: Rust from_raw_parts/transmute — unsafe memory/type-safety bypass.
    SEC_UNSAFE_MEMORY: str = "R-SEC-UNSAFE-MEMORY"

    # ------------------------------------------------------------------
    # error_hiding_blocker handler
    # ------------------------------------------------------------------

    #: A language-specific error-hiding pattern (bare except, || true, _ = err, ...).
    ERROR_HIDING: str = "R-ERROR-HIDING"

    # ------------------------------------------------------------------
    # comment_changelog handler
    # ------------------------------------------------------------------

    #: Changelog narrative (Prior/Previously <version>:, a dated entry) in a comment.
    COMMENT_CHANGELOG: str = "R-COMMENT-CHANGELOG"

    # ------------------------------------------------------------------
    # comment_size handler
    # ------------------------------------------------------------------

    #: A comment line or block growing past the configured size limit.
    COMMENT_SIZE: str = "R-COMMENT-SIZE"

    # ------------------------------------------------------------------
    # npm_command handler — 2 rules (distinct deny shapes)
    # ------------------------------------------------------------------

    #: A piped npm run/npx command — llm: caches make piping pointless.
    NPM_PIPED_COMMAND: str = "R-NPM-PIPED-COMMAND"

    #: A raw npm run/npx command when llm: wrapper scripts exist in package.json.
    NPM_NON_LLM_COMMAND: str = "R-NPM-NON-LLM-COMMAND"

    # ------------------------------------------------------------------
    # lsp_enforcement handler
    # ------------------------------------------------------------------

    #: A symbol-like Grep/Bash grep lookup LSP tools would serve better.
    LSP_SYMBOL_LOOKUP: str = "R-LSP-SYMBOL-LOOKUP"

    # ------------------------------------------------------------------
    # reference_repo_freshness handler
    # ------------------------------------------------------------------

    #: A read of a governed reference clone known to be behind its upstream or
    #: sitting off its default branch.
    REFERENCE_REPO_STALE: str = "R-REFERENCE-REPO-STALE"

    #: A read of a governed reference clone with no in-date freshness reading.
    #: Deliberately its own rule: "nobody checked" and "this is out of date"
    #: call for different responses, so they must not share an explanation.
    #: An advisory only: nobody checked, and nothing was found.
    REFERENCE_REPO_NOT_VERIFIED: str = "R-REFERENCE-REPO-NOT-VERIFIED"

    # ------------------------------------------------------------------
    # issue_filing_gate handler
    # ------------------------------------------------------------------

    #: A `gh issue create` against the daemon's own PUBLIC tracker carrying a
    #: body no generator produced. One rule rather than several, because every
    #: shape of it — inline text, a hand-written file, an edited report — is the
    #: same fact: nothing checked what is about to become permanent.
    UPSTREAM_ISSUE_UNVERIFIED_BODY: str = "R-UPSTREAM-ISSUE-UNVERIFIED-BODY"

    # ------------------------------------------------------------------
    # lint_on_edit handler (post_tool_use)
    # ------------------------------------------------------------------

    #: A written/authored file fails its language's lint check.
    LINT_FAILURE: str = "R-LINT-FAILURE"

    # ------------------------------------------------------------------
    # validate_eslint_on_write handler (post_tool_use) — 3 rules (distinct
    # failure shapes: reported errors, a timeout, and a run failure).
    # ------------------------------------------------------------------

    #: ESLint ran and reported errors on a written/authored TS/TSX file.
    ESLINT_ERRORS: str = "R-ESLINT-ERRORS"

    #: ESLint did not finish within the configured timeout.
    ESLINT_TIMEOUT: str = "R-ESLINT-TIMEOUT"

    #: ESLint failed to run at all (exception raised invoking it).
    ESLINT_RUN_FAILURE: str = "R-ESLINT-RUN-FAILURE"

    # ------------------------------------------------------------------
    # secret_file_guard handler — 3 rules (Decision B: per-route granularity)
    # ------------------------------------------------------------------

    #: Read/Write/Edit/NotebookEdit/Grep targeting a protected path directly.
    SECRET_READ: str = "R-SECRET-READ"

    #: A Bash command whose text mentions a protected path.
    SECRET_BASH_MENTION: str = "R-SECRET-BASH-MENTION"

    #: A script authored via Write/Edit whose content references a protected path.
    SECRET_SCRIPT_AUTHOR: str = "R-SECRET-SCRIPT-AUTHOR"

    # ------------------------------------------------------------------
    # sensitive_content handler — 2 rules (two independent sources)
    # ------------------------------------------------------------------

    #: Content matches a configured public pattern (the reason names the pattern
    #: and the location, never the matched text).
    SENSITIVE_PUBLIC_PATTERN: str = "R-SENSITIVE-PUBLIC-PATTERN"

    #: Content matches a gitignored secret word list term (never echoed).
    SENSITIVE_SECRET_TERM: str = "R-SENSITIVE-SECRET-TERM"

    # ------------------------------------------------------------------
    # markdown_organization handler — 3 rules
    # ------------------------------------------------------------------

    #: A new .md file written to a location outside the allowed set.
    MARKDOWN_WRONG_LOCATION: str = "R-MARKDOWN-WRONG-LOCATION"

    #: A write to an untracked Claude auto-memory file (policy: forbidden).
    MARKDOWN_UNTRACKED_MEMORY: str = "R-MARKDOWN-UNTRACKED-MEMORY"

    # ------------------------------------------------------------------
    # remote_docs_provenance handler (Plan 00326) — 1 rule
    # ------------------------------------------------------------------

    #: A remote-docs write whose content lacks valid provenance frontmatter.
    REMOTE_DOCS_PROVENANCE: str = "R-REMOTE-DOCS-PROVENANCE"
    REMOTE_DOCS_VENDORED_COPY: str = "R-REMOTE-DOCS-VENDORED-COPY"
    REMOTE_DOCS_STAGED_PROVENANCE: str = "R-REMOTE-DOCS-STAGED-PROVENANCE"

    #: plansDirectory misconfigured/out of sync with the daemon's plan_workflow config.
    MARKDOWN_PLAN_SYNC: str = "R-MARKDOWN-PLAN-SYNC"

    # ------------------------------------------------------------------
    # validate_instruction_content handler — 8 rules (one per content category)
    # ------------------------------------------------------------------

    #: Implementation-log sentence ("created the file X") in CLAUDE.md/README.md.
    INSTRUCTION_IMPLEMENTATION_LOG: str = "R-INSTRUCTION-IMPLEMENTATION-LOG"

    #: Status emoji + completion word (e.g. checkmark + 'Done') in an instruction file.
    INSTRUCTION_STATUS_INDICATOR: str = "R-INSTRUCTION-STATUS-INDICATOR"

    #: ISO-format timestamp/date in an instruction file.
    INSTRUCTION_TIMESTAMP: str = "R-INSTRUCTION-TIMESTAMP"

    #: LLM summary section heading ('## Summary', '## Key Points') in an instruction file.
    INSTRUCTION_LLM_SUMMARY: str = "R-INSTRUCTION-LLM-SUMMARY"

    #: Test output count ('3 tests passed') in an instruction file.
    INSTRUCTION_TEST_OUTPUT: str = "R-INSTRUCTION-TEST-OUTPUT"

    #: Changelog-style file listing (e.g. 'created src/Foo.php') in an instruction file.
    INSTRUCTION_FILE_LISTING: str = "R-INSTRUCTION-FILE-LISTING"

    #: Change summary ('added 15 lines') in an instruction file.
    INSTRUCTION_CHANGE_SUMMARY: str = "R-INSTRUCTION-CHANGE-SUMMARY"

    #: Completion indicator ('ALL DONE!', 'Task complete!') in an instruction file.
    INSTRUCTION_COMPLETION_INDICATOR: str = "R-INSTRUCTION-COMPLETION-INDICATOR"

    # ------------------------------------------------------------------
    # lock_file_edit_blocker handler
    # ------------------------------------------------------------------

    #: Direct Write/Edit of a package manager lock file.
    LOCK_FILE_EDIT: str = "R-LOCK-FILE-EDIT"

    # ------------------------------------------------------------------
    # scratch_keep_marker_guard handler (Plan 00627)
    # ------------------------------------------------------------------

    #: An agent creating, changing or removing a `.scratch-keep` marker.
    SCRATCH_KEEP_MARKER: str = "R-SCRATCH-KEEP-MARKER"

    # ------------------------------------------------------------------
    # scratch_cap_guard handler (Plan 00627 Task 5.4)
    # ------------------------------------------------------------------

    #: A directory-creating command into scratch while scratch is at its block cap.
    SCRATCH_CAP: str = "R-SCRATCH-CAP"

    # ------------------------------------------------------------------
    # scratch_unowned_entry handler (Plan 00627 Task 4.5)
    # ------------------------------------------------------------------

    #: A new entry made directly in a scratch root, outside a session directory
    #: (denied only when ``scratch.sweep.unowned_entry`` is ``block``).
    SCRATCH_UNOWNED_ENTRY: str = "R-SCRATCH-UNOWNED-ENTRY"

    # ------------------------------------------------------------------
    # subagent_context_budget / subagent_handoff_gate handlers (Plan 00471)
    # ------------------------------------------------------------------

    #: A subagent tool call outside the handoff allowlist at or above the hard context budget.
    SUBAGENT_CONTEXT_BUDGET: str = "R-SUBAGENT-CONTEXT-BUDGET"

    #: A subagent stop over the hard context budget with no handoff file written.
    SUBAGENT_HANDOFF_MISSING: str = "R-SUBAGENT-HANDOFF-MISSING"

    #: A SendMessage that would resume a stopped, cold agent at or above max_resume_tokens.
    RESUME_COLD_LARGE: str = "R-RESUME-COLD-LARGE"

    # ------------------------------------------------------------------
    # write_protected_paths handler
    # ------------------------------------------------------------------

    #: A write, move onto, deletion or truncation of a path the project keeps read-only for agents.
    WRITE_PROTECTED_PATH: str = "R-WRITE-PROTECTED-PATH"

    # ------------------------------------------------------------------
    # write_clobber_guard handler
    # ------------------------------------------------------------------

    #: Write to an existing file not read this session — would clobber unread content.
    WRITE_CLOBBER: str = "R-WRITE-CLOBBER"

    # ------------------------------------------------------------------
    # absolute_path handler
    # ------------------------------------------------------------------

    #: Read/Write/Edit file_path is relative, not absolute.
    ABSOLUTE_PATH_REQUIRED: str = "R-ABSOLUTE-PATH-REQUIRED"

    # ------------------------------------------------------------------
    # daemon_location_guard handler
    # ------------------------------------------------------------------

    #: cd into .claude/hooks-daemon/ — daemon commands must run from project root.
    DAEMON_DIR_CD: str = "R-DAEMON-DIR-CD"

    # ------------------------------------------------------------------
    # artifact_publish_blocker handler
    # ------------------------------------------------------------------

    #: Artifact tool publish/update — an egress path the repo cannot audit.
    ARTIFACT_PUBLISH: str = "R-ARTIFACT-PUBLISH"

    # ------------------------------------------------------------------
    # subagent_cron_delete_blocker handler
    # ------------------------------------------------------------------

    #: CronDelete inside a subagent — a session cron belongs to the coordinator.
    SUBAGENT_CRON_DELETE: str = "R-SUBAGENT-CRON-DELETE"

    # ------------------------------------------------------------------
    # branch_reject_dispatch_gate handler (Plan 00620)
    # ------------------------------------------------------------------

    #: A branch-reject reviewer dispatch whose prompt, type, model or state fails the gate.
    BRANCH_REJECT_DISPATCH: str = "R-BRANCH-REJECT-DISPATCH"

    #: `git commit` while the target worktree's HEAD is detached and no operation is in progress.
    GIT_COMMIT_DETACHED_HEAD: str = "R-GIT-COMMIT-DETACHED-HEAD"

    # ------------------------------------------------------------------
    # subagent_worktree_write_guard handler
    # ------------------------------------------------------------------

    #: A subagent's Write/Edit/NotebookEdit into another checkout of its repository.
    SUBAGENT_CROSS_WORKTREE_WRITE: str = "R-SUBAGENT-CROSS-WORKTREE-WRITE"

    # ------------------------------------------------------------------
    # subagent_full_qa_blocker handler (ships disabled)
    # ------------------------------------------------------------------

    #: A full-suite QA run inside a subagent — the full gate is the coordinator's.
    SUBAGENT_FULL_QA: str = "R-SUBAGENT-FULL-QA"

    # ------------------------------------------------------------------
    # quarantine_artefact_read_guard handler (ships disabled)
    # ------------------------------------------------------------------

    #: Reading a quarantined *-opus-security-DETAIL* artefact back into the coordinator.
    QUARANTINE_ARTEFACT_READ: str = "R-QUARANTINE-ARTEFACT-READ"

    # ------------------------------------------------------------------
    # flaggable_content_channel_guard handler (ships disabled)
    # ------------------------------------------------------------------

    #: A content-revealing git/grep command shape over a configured flaggable path.
    FLAGGABLE_CONTENT_CHANNEL: str = "R-FLAGGABLE-CONTENT-CHANNEL"

    # ------------------------------------------------------------------
    # bash_safe_mode handler (ships disabled; block-mode deny path only)
    # ------------------------------------------------------------------

    #: A sequenced Bash invocation declares no required `set` safety prelude.
    BASH_SAFE_MODE_PRELUDE_MISSING: str = "R-BASH-SAFE-MODE-PRELUDE-MISSING"

    # ------------------------------------------------------------------
    # verification_result_gate handler (warn by default; block-mode deny path only)
    # ------------------------------------------------------------------

    #: A verifier's result is never consumed before a mutator runs.
    VERIFICATION_RESULT_NOT_CONSUMED: str = "R-VERIFICATION-RESULT-NOT-CONSUMED"

    # ------------------------------------------------------------------
    # self_matching_process_probe handler (Plan 00363)
    # ------------------------------------------------------------------

    #: A `pgrep -f`/`pkill -f`/`ps | grep` whose literal pattern matches the
    #: argv of the shell running it, so the probe always counts itself.
    PGREP_SELF_MATCH: str = "R-PGREP-SELF-MATCH"

    #: The same probe with a pattern built by expansion: unjudgeable, so
    #: advisory only.
    PGREP_UNRESOLVED_PATTERN: str = "R-PGREP-UNRESOLVED-PATTERN"

    #: A `while`/`until` liveness loop with a sleep-only body and no cap.
    UNBOUNDED_LIVENESS_LOOP: str = "R-UNBOUNDED-LIVENESS-LOOP"

    #: A wait on `$!` when the backgrounded command is a wrapper that forks:
    #: the pid names the wrapper, not the job. Denies for `setsid` (whose
    #: parent exits at once) and advises for the wrappers that stay alive.
    WAIT_ON_WRAPPER_PID: str = "R-WAIT-ON-WRAPPER-PID"

    # ------------------------------------------------------------------
    # long_running_command_guard handler (Plan 00602)
    # ------------------------------------------------------------------

    #: A foreground `until`/`while` loop that sleeps in the main thread.
    LONG_RUNNING_WAIT_LOOP: str = "R-LONG-RUNNING-WAIT-LOOP"

    #: A foreground `timeout N` wrapper with N above the threshold.
    LONG_RUNNING_TIMEOUT: str = "R-LONG-RUNNING-TIMEOUT"

    #: A foreground `sleep N` with N above the threshold.
    LONG_RUNNING_SLEEP: str = "R-LONG-RUNNING-SLEEP"

    #: A foreground run of a known-slow program (tests, QA, builds, installs).
    LONG_RUNNING_SLOW_COMMAND: str = "R-LONG-RUNNING-SLOW-COMMAND"

    #: ADVISORY ONLY: a foreground command of unknown length with no timeout.
    LONG_RUNNING_NO_TIMEOUT: str = "R-LONG-RUNNING-NO-TIMEOUT"

    # ------------------------------------------------------------------
    # failsafe_cron_blockage_suppressor handler (Plan 00298)
    # ------------------------------------------------------------------

    #: A delivered failsafe-cron tick suppressed by a still-valid
    #: blocked-only-on-human-input marker.
    FAILSAFE_CRON_SUPPRESSED: str = "R-FAILSAFE-CRON-SUPPRESSED"

    #: A delivered failsafe-cron tick dropped by the Plan 00337 backoff, which
    #: thins ticks out for a session producing nothing. Distinct from
    #: SUPPRESSED: that one needs a declaration and stops ticks entirely until
    #: a real prompt; this one needs no declaration and never stops them.
    FAILSAFE_CRON_BACKED_OFF: str = "R-FAILSAFE-CRON-BACKED-OFF"

    #: A delivered tick of a `persistent_crons` job, recognised by its
    #: `[tick:job:<id>]` sentinel, dropped by the same still-valid marker
    #: (Plan 00388 Task 2.4). No backoff: the goal ledger says nothing about
    #: whether a declared job has work.
    DECLARED_CRON_SUPPRESSED: str = "R-DECLARED-CRON-SUPPRESSED"

    # ------------------------------------------------------------------
    # usage pause gates (Plan 00479 Phase 4)
    # ------------------------------------------------------------------

    #: A prompt (cron tick, supervisor message or human) refused while the
    #: session is paused on its host usage ceiling.
    USAGE_PAUSE_PROMPT: str = "R-USAGE-PAUSE-PROMPT"

    #: A tool call other than CronList/CronDelete/CronCreate refused, and the
    #: turn halted, while the session is paused on its host usage ceiling.
    USAGE_PAUSE_TOOL: str = "R-USAGE-PAUSE-TOOL"

    #: A Stop refused while a usage-paused session's crons are not yet exactly
    #: the one resume cron.
    USAGE_PAUSE_STOP: str = "R-USAGE-PAUSE-STOP"

    #: A main-thread Agent/Task, Workflow or background Bash refused because a
    #: usage window is at or above its spawn cutoff (Plan 00479 Task 7.1).
    USAGE_SPAWN_CUTOFF: str = "R-USAGE-SPAWN-CUTOFF"

    # ------------------------------------------------------------------
    # lsp_noise_checker handler (Plan 00368) — both advisory
    # ------------------------------------------------------------------

    #: The pyright config has no `exclude` for a tree the daemon knows is not
    #: project code (its runtime dir, the plan directory, vendored/build dirs,
    #: the remote-docs tree), or there is no config at all.
    LSP_CONFIG_EXCLUDE: str = "R-LSP-CONFIG-EXCLUDE"

    #: A running `pyright-langserver` started before the pyright config was
    #: last written, so it is still analysing the OLD scope.
    LSP_SERVER_STALE: str = "R-LSP-SERVER-STALE"

    # ------------------------------------------------------------------
    # Deny paths that printed no identifier (Plan 00484 G5)
    # ------------------------------------------------------------------

    #: A `Task` dispatch prompt that declares neither a plan folder nor a
    #: "not plan work" destination, refused under `dispatch_declaration`'s
    #: opt-in `strict` option.
    DISPATCH_DECLARATION_MISSING: str = "R-DISPATCH-DECLARATION-MISSING"

    #: A subagent's final message over the size threshold, refused by
    #: `subagent_report_size_blocker` so the oversized inline report is not
    #: silently elided in transit.
    SUBAGENT_REPORT_TOO_LARGE: str = "R-SUBAGENT-REPORT-TOO-LARGE"

    #: A subagent's final message that claims a project file which is not on
    #: disk, refused by `subagent_report_path_verifier`.
    SUBAGENT_REPORT_PATH_MISSING: str = "R-SUBAGENT-REPORT-PATH-MISSING"

    #: A Stop refused while a declared `persistent_crons` job is missing from
    #: `session_crons` or due a refresh (`cron_stop_enforcer`).
    CRON_STOP_DECLARED: str = "R-CRON-STOP-DECLARED"

    #: The SubagentStop twin of CRON_STOP_DECLARED (`cron_subagent_stop_enforcer`).
    CRON_SUBAGENT_STOP_DECLARED: str = "R-CRON-SUBAGENT-STOP-DECLARED"

    #: A permission request for a tool that is not read-only reaching
    #: `auto_approve_reads`, which refuses it rather than approve it.
    PERMISSION_REQUEST_NON_READ_TOOL: str = "R-PERMISSION-REQUEST-NON-READ-TOOL"
