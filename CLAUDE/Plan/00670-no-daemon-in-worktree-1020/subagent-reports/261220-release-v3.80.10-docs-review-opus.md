# v3.80.10 Step 7 Opus documentation review

- Worktree: /workspace/untracked/worktrees/release-3.80.10 (release/3.80.10, release commit ba93e6afe)
- Range reviewed: v3.80.9..HEAD (78 commits, 159 files)
- Checklist: CLAUDE/development/RELEASING.md, "Step 7: Opus Documentation Review"

## Verdict: CHANGES

There are two required fixes. F1 is blocking: no truth-changes manifest records the release's headline behaviour change. F2 is about marking: two closed guard gaps are not marked as security. Everything else passes. N1 and N2 are optional categorisation nits.

## Checklist results

| Item                                                                                             | Result                                                                                                                                                                                                                                                                                                                                                                 |
| ------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Version numbers (VERSION_DECLARATIONS)                                                           | PASS. pyproject.toml, version.py, the README badge, claude-supervise.py, .claude/HOOKS-DAEMON.md and uv.lock all say 3.80.10. No unregistered carrier exists outside the ignored trees; claude-code-versions.yaml is an allowed incidental mention.                                                                                                                    |
| README stats                                                                                     | PASS. Only the badge changed. No handler was added or removed: the only new src files are core/scratch_retire.py and the config-surface snapshot. The prose stats still hold.                                                                                                                                                                                          |
| CHANGELOG [3.80.10] accuracy                                                                     | PASS on content. Every issue cited (#817, #851, #858, #938, #952, #958, #961, #967, #968, #969, #970, #972, #973, #978, #979) is open, matches its title, and is named by at least one commit in the range. The entry sits above [3.80.9]. Categorisation issues: F2, N1 and N2.                                                                                       |
| RELEASES/v3.80.10.md comprehensive                                                               | PASS. It covers every merged fix and the maintainer items. The install and upgrade blocks pin v3.80.10.                                                                                                                                                                                                                                                                |
| Security / breaking marked                                                                       | Breaking: "No breaking changes" is correct. The config-surface snapshots for v3.80.9 and v3.80.10 are identical, and the yaml and init_config diffs change only comments. Security: marking is missing (F2).                                                                                                                                                           |
| Upgrade instructions clear                                                                       | PASS. There are no upgrade tasks. Add a truth-changes pointer once F1 lands.                                                                                                                                                                                                                                                                                           |
| UNRELEASED/{post-upgrade-tasks, pre-upgrade-tasks, config-changes, truth-changes, release-notes} | PASS. Each holds only README.md. No tasks were moved, so there is no task index to check.                                                                                                                                                                                                                                                                              |
| Callouts verbatim                                                                                | PASS. All 13 callouts (027-030, 040-048) appear in the notes with their bodies byte-verbatim. The only difference is in the headings, which capitalise the callout title's first letter.                                                                                                                                                                               |
| claude-code-versions.yaml                                                                        | PASS. The v3.80.10 entry exists (reviewed_through 2.1.353). Its review_report (CLAUDE/Plan/00474-niggles-ledger-seventeen/subagent-reports/261220-claude-code-review-v3.80.10.md) exists and is tracked.                                                                                                                                                               |
| config-changes needed?                                                                           | NO. No key was added, removed or renamed, and no default flipped (the surface snapshots are identical). Four additions are commands and behaviour, not opt-in config: scratch retire, the delete-branch own-copy proof, relay_deploy --version-tag and provision exit 4. Precedent agrees: config-changes v3.80.7, v3.80.8 and v3.80.9 each record a key or a default. |
| truth-changes needed?                                                                            | YES (F1).                                                                                                                                                                                                                                                                                                                                                              |
| Scratch paths / credentials / private names                                                      | PASS. Added lines mention untracked/scratch only in four places: the generic `untracked/scratch/s-<UTC>-<session id>/` placeholder (callout 042 and the release notes), a docstring, and test fixtures (`sess`, `_SESSION`). There are no tokens, key blocks, home paths or personal names. The only email address is test@example.com, in fixtures.                   |

## Findings

### F1 (blocking): no truth-changes/v3.80.10.yaml for documented truths this release changes

The release changes three documented truths, each with a recorded precedent.

- **Secret guard, Bash budget stops.**
  - Precedent: truth-changes/v3.80.1.yaml (`id: secret-guard-write-give-up`) recorded the Write/Edit give-up becoming a warning. Its `now` text says "Bash commands are not affected by this change."
  - Change: for budget stops, v3.80.10 makes that sentence false. These reads now warn instead of deny:
    - a recursive or link-reached read;
    - a word read after a directory move the guard cannot place.
  - The budget stops are the directory cap, the deadline, link-index overflow, a stale index and a missed verify (CHANGELOG.md:23, release notes lines 31-37).
  - Impact: this is the release's headline change, and any project doc saying the guard fails closed on Bash is now wrong.
- **delete-branch own remote copy.**
  - Precedent: truth-changes/v3.54.0.yaml records tier semantics under `topic: git-safety`.
  - Change: a pushed but unmerged branch whose only copy was its own `<remote>/<name>` used to be refused. That copy now proves a LOCAL delete when it is at exactly the local tip (CHANGELOG.md:18).
- **provision exit status.**
  - Precedent: truth-changes/v3.70.0.yaml (upgrade exit code 4) and v3.64.0.yaml (transport exit/no-op) record exit-code contracts.
  - Change: a failed relay step used to leave `provision.sh` exiting 0. It now exits 4 (CHANGELOG.md:31), so a script that gates on provision sees the failure.

Fix: create `CLAUDE/UPGRADES/truth-changes/v3.80.10.yaml`. Use the flat live directory, because Step 6 has already emptied UNRELEASED.

```yaml
# Added at the v3.80.10 release documentation review (Step 7): issues #938,
# #952 and #958 made the secret guard warn on Bash reads a budget stop could
# not judge, #817 let a branch's own remote copy prove a local delete, and
# #968 made a failed relay step fail provision.
version: "3.80.10"

truth_changes:
  - topic: secret-guard
    id: secret-guard-bash-budget-stop
    was: >
      The secret file guard denies a Bash command it could not finish judging;
      only a Write or Edit is allowed with a warning.
    now: >
      A Bash recursive or link-reached read, or a word read after a directory
      change the guard cannot place, that a budget stop left unjudged (the
      scan's directory cap or deadline, link-index overflow, a stale index or
      a missed verify) is allowed with a warning naming the word and why the
      scan stopped. A literal protected path is still denied, and the other
      stops (an unlistable directory, an untellable link target, a
      shell-only CDPATH entry, a corrupt index) still deny.
  - topic: git-safety
    id: delete-branch-own-remote-copy
    was: >
      `hooks-daemon delete-branch` refuses a pushed, unmerged branch even when
      its own `<remote>/<name>` is identical, because a branch's own remote
      copy is never a holder.
    now: >
      `delete-branch` deletes the LOCAL branch (tier `remote-held`) when
      `<remote>/<name>` is at exactly the local tip in the live `git
      ls-remote` listing. An agent-created branch is never proven this way,
      and deleting the remote copy still needs the default, a declared
      integration line, a `release/*` holder or a vote.
  - topic: install-and-upgrade
    id: provision-relay-failure-exit
    was: >
      `provision.sh` exits 0 when the relay binary step fails; a rerun at the
      same version reports nothing to do.
    now: >
      `provision.sh` exits 4 when the relay step fails (the daemon sync is
      kept and the daemon still starts), prints the step's output, and a
      rerun at the same version retries a missing, defective or stale relay.
```

Then add this line to RELEASES/v3.80.10.md:140 ("Upgrade Instructions"): "Three documented truths changed; see `CLAUDE/UPGRADES/truth-changes/v3.80.10.yaml` (`hooks-daemon check-truth-changes`)."

Two candidates do not need an entry:

- `scratch retire` adds a route and falsifies nothing. The `now` text of v3.80.6's `seat-removes-its-own-scratch` still holds: "a seat removes its own scratch itself ... the sweep stays the route for expired entries".
- The gh\_\*\_comments guidance change is already covered by the v3.73.0 truth. The handler also still accepts `--comments` (`_asks_for_comments` in gh_view_comments.py).

### F2 (marking): two guard-gap closures are not marked as security

CHANGELOG precedent (the "### Security" section at CHANGELOG.md:606, in the [3.76.0] era) files every closed secret_file_guard or destructive_git miss under `### Security`. This release closes two such misses:

- CHANGELOG.md:27 (#969, #972): authored source let through a protected file-name literal passed straight to `open(...)`, `os.ReadFile` or `path.join`. Callout 046 says secret_file_guard "missed it".
- CHANGELOG.md:29 (#973): a protected name after a `make -C "$(...)"` directory, or after a `-kC` cluster, was not refused.

Fix, in CHANGELOG.md:

1. Add a `### Security` section after `### Changed`.
2. Move the path-call half of line 27 into it, worded as: "`secret_file_guard`: a string literal inside the innermost call that opens a file or builds a path is judged as a path, closing a miss for protected file names passed to such calls (Addresses #972)".
3. Keep the dotted-id half of line 27 (#969, a loosening) under Changed.
4. Move line 29 (#973) into the Security section whole.

Fix, in RELEASES/v3.80.10.md: append " **Security fix.**" to the start of the sections at lines 109 and 120, or mark the two fixes in the Summary (line 8).

### N1 (optional): CHANGELOG.md:32 and CHANGELOG.md:41 belong under `### Internal`

[3.80.1] sets the precedent: it files release housekeeping and test-only changes under `### Internal`.

- Line 32, "Plan 00662 is archived", is not a shipped change.
- Line 41, the redaction log tests (#979), changes only a test helper, as release notes line 130 says.

Move both lines to `### Internal`. Also add two items there:

- "Release housekeeping: the vendored remote docs were refreshed for this release" (commit 36cffc38b);
- the check_startup_budget.py docstring example, which release notes line 132 already mentions.

### N2 (optional): CHANGELOG.md:18 is a widening, not an addition

The `remote-held` tier already existed (v3.73.0 callout 004), so the `delete-branch` own-copy line widens what the tier accepts. The release notes already say "This widens what proves a local delete." Moving the line to `### Changed` would match that.

## Re-review of b937f78e1 (with 0e139fe9a and f198bc483): APPROVE

- **F1 resolved.** `CLAUDE/UPGRADES/truth-changes/v3.80.10.yaml` holds the three entries, and RELEASES/v3.80.10.md "Upgrade Instructions" points to it.
- **F2 resolved.** CHANGELOG `### Security` holds #972 (the path-call half) and #973, and the #969 half stays under Changed. The release notes Summary marks both fixes, and the callout bodies are still verbatim.
- **N1 resolved.** `### Internal` holds #979, Plan 00662, the remote-docs refresh and the docstring example.
- **N2 resolved.** The delete-branch line now sits under Changed, worded as a widening.

Neither code-review commit needs a changelog line. Both refine features this release introduces (`scratch retire` and the relay version marker), and they change nothing a previous release shipped:

- Retire errors are now matched to entries by name.
- A TTL-held refusal now names the ladder's real reason.
- Swallowed errors are now logged.
- A failed write of the version marker no longer fails a deploy.

The existing entries still describe the shipped behaviour. "A successful deploy records the tag" still holds, and a marker that could not be written makes a rerun redeploy the binary as stale, which is the documented retry path.
