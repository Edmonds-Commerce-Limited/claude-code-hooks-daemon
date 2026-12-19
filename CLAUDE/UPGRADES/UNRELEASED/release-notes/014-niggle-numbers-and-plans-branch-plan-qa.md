# Callout: Duplicate niggle numbers are caught, and plan QA on the plans branch now sees the plans

**Plan**: 00649
**Audience**: client projects

For projects with niggles ledgers, and projects trying `plan_workflow.storage: hybrid`.

**A new plan QA check, `niggle-number-unique`, blocks a commit that gives two entries in one niggles ledger the same
number.** It reads the ledger's index tables (`PLAN.md` and `STATUS-INDEX.md`, rows headed `N<number>`) and its write-up
headings (`### N<number> —` in `NIGGLES.md` and `PLAN.md`; a `### N<number> reopened —` heading keeps its number). Numbering may
restart in a new ledger; the rule is per ledger. A duplicate the commit only inherited is reported, not blocked.

**Hybrid storage (plans on the `plans` branch):**

- **Plan QA on the plans side now judges the plans.** Before this change it judged an empty tree, and its commit-scoped
  checks never recognised a plan the commit touched.
- **A new plan's index row goes in the same commit.** `mkplan.bash` writes the row into the plans index with
  `hooks-daemon plans index-add`, so a project that runs the plan QA commit gate in block mode can create plans there.
- **The plans index uses the same row grammar as the code-tree index** (`- [NNNNN: Title](NNNNN-name/PLAN.md) - Status`).
  The branch is also seeded with `Completed/README.md`.
- **`mkplan.bash --journal` reaches a plan archived under `Completed/` on the plans branch.**
- **Code commits record the plan state they were made against.** `plans mount` now also installs a `commit-msg` hook
  that adds a `Plan-Commit: <plans tip>` trailer, plus `Plan-Number: NNNNN` on a branch named `plan-NNNNN-*`. It warns
  when that plan has uncommitted edits and never refuses a commit. An existing `commit-msg` hook is kept as
  `commit-msg.local` and runs first. `hooks-daemon plans state <commit> [NNNNN]` prints the plan as that commit saw it.
- **A code push publishes the plans commits it names.** The daemon's `pre-push` hook runs `plans push` first when a
  pushed commit's `Plan-Commit` is not yet on the remote. If that fails it prints a warning and the code push goes
  ahead.

**A `plans` branch created by v3.79.0 is upgraded by the next `plans mount`.** The upgrade is one commit that adds
`Completed/README.md` and the new union-merge lines and removes the empty index table. The root commit is unchanged, so
clones on either version still share one history, and two clones that upgrade apart make the same commit. If the old
table already holds rows, or a seed file has uncommitted edits, mount changes nothing there and says so on stderr;
`plans index-add` then refuses until the rows are rewritten as `- [NNNNN: Title](NNNNN-name/PLAN.md) - Status`.
