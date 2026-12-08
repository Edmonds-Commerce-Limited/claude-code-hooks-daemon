## 08:12 · action · — — Issues 485, 491 and 494 fixed and merged

Three more downstream-reported defects fixed and merged on 2026-12-08, each with an independent Opus review.

**#491, PR #492 (merge commit d35457cdc).** R-PGREP-SELF-MATCH denied `ps … | grep -v` and `ps -p/-g <literal>` probes that cannot self-match, and its suggested rewrite dropped the `-v`.

- Three review rounds. The first found a blocking regression: anchored or `-x` exclusions let real self-matching probes through, because the exclusion was tested only against the bare grep text and not the `bash -c` parent line. The second found that plain grep was read as ERE instead of BRE. Both are fixed: now only an exclusion that provably removes every line carrying the pattern exempts a later grep, and plain-grep patterns are read as BRE.
- CI then failed twice on QA `error_hiding`: first `return-none-on-error`, then `return-none-via-local`. The swallow of an uncompilable pattern must log at warning level or above. Lesson: run `scripts/qa/audit_error_hiding.py --path <file>` locally before pushing an `except` change, rather than guessing at the rule.
- Verified live after merge: the reported `ps -g $$ | cut | grep -v snapshot` command now runs.

**#485, PR #496 (merge commit e7646462d).** A remote-branch delete denied as "not merged" now says when the remote default has moved since the last fetch (or that the live check could not run), with a fetch-and-retry hint. Text only: a deny stays a deny, and the guard never fetches. The live check is load-scaled under a fixed ceiling.

**#494, PR #495 (merge commit 53a3991fc).** `worktree-reap --only` is repeatable, and a bare string is refused so that no substring can ever match.

- Its first CI run failed: 35 worktree-evacuate tests passed `only` as a single string, which the new refusal rejected. The reviewer had named two stale call sites, and I fixed only those without searching for the rest. Lesson: when a type contract is tightened, grep every caller before pushing.

Also filed today: #497 (human_approval_check ignores recorded standing authorisations; advise-only by the 2026-11-24 owner ruling, so it is a precondition for any block flip, for the owner to decide).

Two downstream reports did not reproduce on main and were dropped at the reporter's request: worktree-isolation refusals on `cd … && go get` and on `diff -r` with `go list`. #478 gained live reproductions of the quoted-text and nondeterministic link-index denies.
