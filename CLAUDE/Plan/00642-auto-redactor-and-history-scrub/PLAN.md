# Plan 00642: auto redactor and history scrub

**Status**: Blocked
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration (worktree, TDD)
**GitHub Issue**: #108 (taken over from Plan 00516; `gh` could not resolve it in this repository at filing, so confirm
it before commenting or closing)

## Overview

Owner request, verbatim: "the private names stuff - is it a hooks daemon feature? We need some kind of auto redactor
which can be used to auto fix this kind of stuff without this dance every time - you keep making mistakes, so the guards
are leaky, we need a way to fix."

Yes, it is a daemon feature. `sensitive_content` (Plans 00201, 00202, 00514) only DENIES: a Write/Edit carrying a
listed term is refused, and a file written by a Bash command is checked only when a `git commit` records it. Nothing
REMOVES a term once it is on disk or in history. The incident behind the request: a private name reached a PUBLIC repo
(fedora-desktop) on 25 Nov, in one journal file at the tip and in 66 hits across 37 older commits. Fixing that by hand is
the "dance": find every hit without printing it, edit each file, get past the journal immutability guard, then rewrite
history for the older commits.

The building blocks exist. `utils/secret_redaction.py` is the one reader of the secret word list, and already has
`redact_text` with the same spelling variants (`_term_variants`) the matcher uses, and the `[REDACTED]` placeholder
(`REDACTED_PLACEHOLDER`). `write_protected_paths` (Plan 00499) lists the files an agent must never change.
`destructive_git` blocks `git filter-repo` for agents (R-GIT-FILTER-HISTORY), so a history rewrite is a human's step.

Plan 00516 (journal in place redaction, #108) is folded in as Phase 3 and marked Superseded by this plan: a tip sweep
that cannot fix a past journal entry would leave the exact file that leaked in fedora-desktop unfixable. Its three
owner questions carry over as Q5-Q7 below. Completed prior art: 00201 (secret word list), 00202 (git metadata surfaces),
00252 (a file that arrives by `mv` escaped the write-time guard), 00514 (deny reasons never echo a match).

**No-echo rule for every task here.** A listed term never appears in any output, log, commit message, test fixture,
journal entry or PR body. Tests use a synthetic term written to a temporary secret list. Output reports counts, file
paths and the word-list entry index only. No agent opens `.claude/block-words.secret`.

## Goals

- (1) Auto-redact: when a write or commit is denied for a listed term, the fix is applied or offered without the agent
  ever seeing or retyping the term, within the bounds the owner sets in Q1.
- (2) `hooks-daemon redact`: sweeps tracked files at the tip for secret-list terms (all variants) and public patterns,
  replaces each hit with a placeholder, makes ONE commit, prints counts only, and refuses must-not-edit files.
- (3) `hooks-daemon history-scrub`: for the case where the term is already in pushed history, prints the exact
  `git filter-repo` invocation, or (per Q4) runs it on a fresh clone with a backup ref. It never pushes.
- (4) The route the fedora-desktop leak took is identified and closed, test first.

## Non-Goals

- Pushing or force-pushing anything. A rewritten history is pushed by a human.
- Redacting Claude Code's own session transcripts (the known gap recorded in `secret_redaction.py`, Plan 00233).
- Relaxing `sensitive_content`, `journal-dayfile-is-today` or `plan_journal_guard`; Phase 3's journal route is an
  audited exception in the stamping tool, not a loosening.
- Editing the secret word list. That stays a human-only edit.

## Open questions for the owner

- **Q1 (CONFLICT with Plan 00514's ruling): what item (1) may do.** The 00514 ruling says a deny reason never names the
  matched characters, a snippet, or "a recoverable redaction". A deny that shows the redacted line would hand the agent
  a recoverable redaction, so that shape is out under every option. The options:
  - (a) Silent apply: the handler rewrites the tool input (PreToolUse `updatedInput`, support to be verified for
    Write/Edit on the current Claude Code) with every hit replaced by the placeholder, and allows it. The agent is told
    only that N hits were replaced at path:line. Risk: the written file differs from what the agent believes it wrote.
  - (b) Offer only: the deny stays as it is and adds one line naming the command to run (`hooks-daemon redact --paths <path>`). The deny text carries no redacted content; the fix happens out of band and prints counts only.
  - (c) Not at all: no change to the deny; item (1) is dropped and `redact` (item 2) is the only fix route.
  - At commit time (the Bash-write route) only (b) or (c) fit, since a commit's content is not tool input to rewrite.
- **Q2: placeholder.** The existing `[REDACTED]` constant everywhere, or a configurable string
  (`sensitive_content.options.redaction_placeholder`), for repositories where the placeholder should read as prose.
- **Q3: public patterns in `redact`.** Replace public-pattern hits as well (as requested), or report them as counts with
  path:line and leave them, since a pattern can match a test fixture or a regex that is meant to be there?
- **Q4: history-scrub mode.** Print-only, or also a `--run` that clones afresh, writes a backup ref, runs filter-repo
  and verifies? And how is "human-run only" enforced: refuse when the Claude Code environment is detected, rely on
  R-GIT-FILTER-HISTORY denying the agent's run, or both?
- **Q5 (from 00516 Q1): journal scope.** Redaction only, or a general replacement for past journal entries?
  Recommended: redaction only; a wrong fact gets an append-only `correction`.
- **Q6 (from 00516 Q2): journal size limit.** Recommended one run of up to 200 characters per call.
- **Q7 (from 00516 Q3): ledger 00474 N389.** Redact its two journal lines with the Phase 3 route once built, and add the
  name to the secret word list (human-only edit)?

## Tasks

### Phase 0: Owner decisions

- [ ] ⬜ **Task 0.1**: The owner answers Q1-Q7; record the rulings verbatim in an Owner Ruling section here.

### Phase 1: How the leak slipped past (item 4, investigation first)

- [ ] ⬜ **Task 1.1**: On a clone of fedora-desktop, list per leaking commit (counts and paths only, never the term):
  the file path, whether it is a journal entry, the commit shape (worktree commit, `git add ... && git commit` in one
  command, `git commit -a`, merge), and the daemon version deployed at that commit. Write the table to
  `INVESTIGATION.md` in this folder.
- [ ] ⬜ **Task 1.2**: Ask the owner (a human-only fact) whether the term was in that project's secret word list on
  25 Nov; the list is gitignored, so git cannot answer it.
- [ ] ⬜ **Task 1.3**: Map each row to a route: a Bash-authored file with no write-time check (the journal is written
  by `mkplan.bash --journal`, which does not scan its body), a commit gate judging the wrong checkout (Plan 00464), a
  commit gate reading the index before same-command staging (Plan 00465), an excluded path, or a term not yet listed.
- [ ] ⬜ **Task 1.4**: For each route found that no open plan owns: a RED test reproducing it with a synthetic term,
  then the fix, then GREEN. Routes owned by 00464 or 00465 are not rebuilt here; record the dependency and raise their
  priority in the README instead.
- [ ] ⬜ **Task 1.5**: Known gap, test first regardless of Task 1.3: `mkplan.bash --journal` refuses a body file
  carrying a listed term or public-pattern match, naming only the entry index or pattern name, so a journal entry can
  no longer be the first place a term lands.
- [ ] ⬜ **Task 1.6**: Add the defect class to `CLAUDE/Security/` (a guard that denies but cannot repair, and a
  write route no write-time guard sees), naming the Defence built in this plan.

### Phase 2: `hooks-daemon redact` (item 2)

- [ ] ⬜ **Task 2.1**: RED tests on a temporary repo with a synthetic listed term (plus a slug and a separator
  variant) in tracked files at the tip: after `redact`, no tip hit remains for any variant; stdout, stderr and the
  commit message carry no term; exactly one commit is made; the output names files and counts.
- [ ] ⬜ **Task 2.2**: RED tests for refusals: a path in `write_protected_paths`, the secret list itself, a
  secret-file-guard protected path, a binary file, a dirty worktree, and a file over the commit-scan size limit; each is
  reported by path and left untouched.
- [ ] ⬜ **Task 2.3**: Implement the sweep on top of `secret_redaction.redact_text` and `_term_variants` (no second
  matcher), plus public patterns per Q3; `--dry-run` prints the counts and changes nothing; `--paths` limits the sweep.
- [ ] ⬜ **Task 2.4**: The one commit passes every commit gate, including `sensitive_content` itself; journal files go
  through the Phase 3 route, not around the immutability guard.

### Phase 3: Past journal entries (folded in from Plan 00516)

- [ ] ⬜ **Task 3.1**: Re-verify 00516's blockers against current main (Plan 00543 made entries one file each and
  denies any change to an existing entry file).
- [ ] ⬜ **Task 3.2**: RED then GREEN: `mkplan.bash --journal-redact <plan> <YY-MM-DD/HH:MM> --reason <text>`
  replaces listed terms in that entry's body with the placeholder and appends a stamped `correction` entry (`--ref` set
  to that entry) naming the entry, reason and placeholder, never the removed text. Extracting one entry's body is new
  work: the existing `--ref` check only confirms an entry exists. Under the recommended Q5 answer (redaction only) there
  is no free-text `--from` argument: the term comes from the list, so the agent never types it. If the owner picks
  general replacement, add `--from <text> --to <text>` and its tests. Refusals, each tested: no such entry, no listed
  term (or `--from` text) found in that entry, a replacement that would touch a `## HH:MM · category · REF` heading, and
  a run over the Q6 size limit.
- [ ] ⬜ **Task 3.3**: Tests that a hand edit of a past entry is still denied by `journal-dayfile-is-today` and
  `plan_journal_guard`, and that the tool's own run is not, including a `--reason` (and any `--from`) containing
  `JOURNAL` and one containing `-Journal-` (the guard's Bash prefilter and fail-closed path).
- [ ] ⬜ **Task 3.4**: Docs in `CLAUDE/PlanJournalling.md` and its install template
  (`src/claude_code_hooks_daemon/install/templates/PlanJournalling.md`), resolving their "never edit" versus
  "redacting within a line" wording; update the `today_only_mode` config comment in `.claude/hooks-daemon.yaml`
  (which records the Plan 00201 flip to `advise`) to point at the new mode as the escape hatch it asked for.
- [ ] ⬜ **Task 3.5**: Per Q7, redact ledger 00474 N389's two lines with the new route.

### Phase 4: `hooks-daemon history-scrub` (item 3)

- [ ] ⬜ **Task 4.1**: RED test on a temporary repo with a synthetic listed term at the tip and in older commits:
  following the printed instructions (or `--run`, per Q4) on a fresh clone leaves `git log -p --all` with no hit for any
  variant, a backup ref exists, and no remote was pushed to.
- [ ] ⬜ **Task 4.2**: Implement: write a filter-repo replacements file from the secret list into a mode-0600 file
  outside the repo's tracked tree, print the clone, backup-ref, filter-repo, verify and (for the human) push commands;
  the term never reaches stdout. A missing `git filter-repo` is reported with how to install it.
- [ ] ⬜ **Task 4.3**: The human-only enforcement per Q4, with a test that an agent invocation is refused or
  print-only.

### Phase 5: Auto-redact on deny (item 1, per Q1)

- [ ] ⬜ **Task 5.1**: Implement the option the owner picks in Q1, test first: Write, Edit, and the commit-time scan.
  Under option (c) this task is struck and the rationale recorded here.

### Phase 6: Docs and delivery

- [ ] ⬜ **Task 6.1**: Handler guidance (`sensitive_content.get_claude_md`), the rules table, the CLI help and
  `docs/guides/HANDLER_REFERENCE.md` name the new commands.
- [ ] ⬜ **Task 6.2**: Release note in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` for the new commands and the
  `mkplan.bash` mode.
- [ ] ⬜ **Task 6.3**: Targeted QA per `CLAUDE/QA.md`; the coordinator runs the full gate and merges.
- [ ] ⬜ **Task 6.4**: Hand the owner the fedora-desktop remediation: `redact` at the tip (an agent may run it) and the
  `history-scrub` output for the human to run and push.

## Success Criteria

- [ ] On a test repo with a listed term at the tip and in history, `redact` leaves no tip hit and prints no term.
- [ ] On the same repo, `history-scrub` yields a history with no hit on a fresh clone, with a backup ref, and pushes
  nothing.
- [ ] Every route the fedora-desktop leak took is either closed here with a test or owned by a named open plan.
- [ ] A past journal entry carrying a listed term can be fixed without a hand edit, and a hand edit is still denied.
- [ ] Release-bound consequences are in `CLAUDE/UPGRADES/UNRELEASED/` (Task 6.2).

## Delivery & Milestones

- Filed from the owner's request via the coordinator; supersedes Plan 00516.
- Related (via 00516): Plan 00163 (journalling), Plan 00197 (today-only), Plan 00461 (stamping-tool guard).
