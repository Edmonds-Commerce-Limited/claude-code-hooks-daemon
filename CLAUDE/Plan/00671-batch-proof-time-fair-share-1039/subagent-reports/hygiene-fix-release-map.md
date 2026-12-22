# Branch, worktree and scratch hygiene issues: fix-release map

Built 2026-12-22, after the v3.80.15 release, for a client project that asked which release fixes
each hygiene issue.

## How the set was chosen

- Base set: a title keyword cut over the 200 newest open issues (116 numbers), made by
  seat .2.
- Removed as not hygiene: #971, #983, #934, #1029, #1030.
- Added (filed after the cut): #1045, #1046, #1048.
- Filed after this map and planned for v3.80.16, not in the table: #1050 (`scratch retire`
  cannot retire a plain file the session wrote; it alone holds the scratch-held
  worktrees) and #1051 (retire, and the reaper, pay a whole-root classification cost).
- #806 stays open: a lone proof time-out still happens on v3.80.15 (Plan 00671).
- Filed after this map, unscheduled: #1057 (the branch inventory's merge-proof cache
  is read by branch creation but never written, so a proven squash-merged branch
  always counts as open work).
- Not covered: older hygiene issues below #767. This list is not exhaustive.

## How to read the release column

- **v3.80.16 (planned)**: in the coordinator's v3.80.16 scope (2026-12-22): #895, #1039 part 2
  (Plan 00671), #1048, #1046, #1045, plus #1049 and #1047, which are not hygiene and are
  not listed. Planned is not promised: a release is human-gated.
- **vX.Y.Z (published)**: the newest published release note that names the issue. Work for it
  shipped in that release, but that does **not** mean the issue is fixed. Several of these
  shipped a part, a wording change or a related fix. A client-reported issue closes only on
  the reporter's re-run, so an open issue here is waiting for that re-run or for its remainder.
- **unscheduled**: no release note names it and it is not in the v3.80.16 scope.

Counts: 114 issues. 5 planned (three of them filed today), 55 with a published release-note
mention (3 already closed), 54 unscheduled.

| Issue | State  | Release              | Title (truncated)                                                                                                               |
| ----- | ------ | -------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| #1048 | open   | v3.80.16 (planned)   | A branch-removal vote request whose dispatching session died stays live forever and blocks new requests                         |
| #1046 | open   | v3.80.16 (planned)   | worktree-reap keeps a merged worktree for regenerable output one path per pass; prune-venvs can't remove a worktree's only venv |
| #1045 | open   | v3.80.16 (planned)   | The branch-removal pacing brake (branches.reject.refuse_after) is on by default with no off switch                              |
| #1040 | open   | v3.80.15 (published) | v3.80.14 regression: pre-push from a linked worktree is refused by the #1020 guard (GIT_DIR overrides -C)                       |
| #1039 | open   | v3.80.16 (planned)   | Branch-delete proofs share one time budget across a batch, and the refusal says retry (#806 follow-up)                          |
| #1038 | closed | v3.80.15 (published) | Rebuilt-merge proof: accept a chain of rebuilt merges, proven bottom up (#806 follow-up)                                        |
| #1035 | closed | v3.80.15 (published) | Branch-delete executor should own every proven ref delete (orphan_remote_refs repeats its protections)                          |
| #1032 | closed | v3.80.15 (published) | R-GIT-PUSH-DELETE-REMOTE reads a quoted argument to a non-runner program as a remote delete (#1024 class)                       |
| #1027 | open   | unscheduled          | A finished worktree or scratch entry whose only tracked changes are regenerable output has no agent route to removal            |
| #1025 | open   | v3.80.15 (published) | Remote-tracking refs of an unconfigured remote have no disposal route, even when proven merged                                  |
| #1024 | open   | v3.80.14 (published) | R-GIT-PUSH-DELETE-REMOTE denies a gh api POST to branch protection and a ruleset PUT --input                                    |
| #1021 | open   | unscheduled          | Sub-agent stop guard holds a merged branch checked out in the sub-agent's own worktree                                          |
| #1020 | open   | v3.80.15 (published) | A linked worktree of the daemon's own repository builds a venv and starts its own daemon; nothing refuses it                    |
| #1016 | open   | v3.80.13 (published) | branch-reject cannot review a branch whose commit subject holds an ANSI escape                                                  |
| #1014 | open   | v3.80.13 (published) | branch-sweep says 'not held' when a declared line holds the branch but its tracking ref is stale                                |
| #1012 | open   | v3.80.13 (published) | A failed integration ci branch cannot be parked as superseded by its topic, and its replacement is refused                      |
| #1010 | open   | v3.80.13 (published) | Stop-hook branch ladder does not see staleness: a stale pool under its cap refuses creation silently                            |
| #1009 | open   | v3.80.13 (published) | worktree_file_copy reads a directory named install inside a quoted path as the install command                                  |
| #1008 | open   | v3.80.13 (published) | Stop hook goal ledger reads plan status from a stale local checkout, not the default branch                                     |
| #1006 | open   | v3.80.14 (published) | worktree-reap keeps every merged worktree that ever ran its own daemon                                                          |
| #1005 | open   | v3.80.12 (published) | is_agent_branch treats a main-thread creator record as an agent branch                                                          |
| #1004 | open   | v3.80.12 (published) | delete-branch hides a skipped own-remote-copy proof behind the slow proof timeout                                               |
| #995  | open   | v3.80.13 (published) | branch-sweep deletes a remote branch seeded at a protected line tip before its commits are pushed                               |
| #993  | open   | unscheduled          | Warn a direct-commit repository before its first push is refused, naming single-branch mode                                     |
| #991  | open   | unscheduled          | branch-preflight exits 0 when it cannot count the open pool                                                                     |
| #981  | open   | v3.80.12 (published) | mkplan.bash hides a failed git common-dir lookup and falls back to the linked worktree config                                   |
| #980  | open   | unscheduled          | A conceded no-value verdict for a local branch does not cover its same-tip remote copy                                          |
| #975  | open   | v3.80.13 (published) | scratch retire refuses every named entry when the shared sweep budget runs out on other sessions first                          |
| #966  | open   | unscheduled          | Pool warning advises deleting remote branches merged only into a release line, which closes their pull request                  |
| #963  | open   | v3.80.9 (published)  | A branch removal vote that cannot read its extra bases measures against the local default alone                                 |
| #962  | open   | v3.80.9 (published)  | worktree-reap dry run offers a merged integration-line worktree, then --reap refuses it                                         |
| #960  | open   | unscheduled          | A merge can remove the config-changes manifest of an already-tagged release, and nothing refuses it                             |
| #959  | open   | unscheduled          | R-GIT-WORKTREE-REMOVE-FORCE does not deny a recursive rm whose target is a variable holding a worktree path                     |
| #957  | open   | unscheduled          | No proven route retires a hold tag that holds nothing the default branch lacks                                                  |
| #956  | open   | unscheduled          | Worktree removal should learn regenerable entries from the project's package-manager config                                     |
| #955  | open   | unscheduled          | Branch tools read one remote and its live default branch, so a pool on a second remote cannot prove anything merged             |
| #953  | open   | unscheduled          | The skill CLI run from a linked worktree looks for the daemon in that worktree and exits 5                                      |
| #947  | open   | v3.80.9 (published)  | branch-preflight keeps tagging a branch parked after branch-park --clear of a no-commit park                                    |
| #946  | open   | unscheduled          | worktree-reap: cache the parsed removal ledgers per run (PR #930 review nit 2)                                                  |
| #943  | open   | v3.80.13 (published) | worktree-reap --only labels other branches and crashes with a traceback when out of time                                        |
| #937  | open   | v3.80.9 (published)  | delete-branch approval refuses a verified human yes to a thread whose headline names the exact branch and tip                   |
| #931  | open   | v3.80.9 (published)  | secret_file_guard: git merge or status after a same-command ln read as a recursive read through the link                        |
| #918  | open   | v3.80.12 (published) | Upgrade gives no warning before a direct-commit repository is blocked at push                                                   |
| #917  | open   | v3.80.12 (published) | pre-push hook: worktree launcher venv error is printed even when the main checkout fallback judges the push                     |
| #909  | open   | v3.80.9 (published)  | Remote half of a branch cannot be removed when core.sshCommand is set                                                           |
| #908  | open   | v3.80.8 (published)  | branch-reject measures the inventory against a stale local default branch                                                       |
| #904  | open   | v3.80.8 (published)  | rm -rf of a worktree directory bypasses the worktree-remove guard                                                               |
| #903  | open   | unscheduled          | A conceding branch-reject verdict is dropped as ignored with no reason                                                          |
| #896  | open   | v3.80.7 (published)  | Upgrade with an unknown installed version skips the config merge                                                                |
| #895  | open   | v3.80.16 (planned)   | branch-reject dispatch gate only finds requests in the session project                                                          |
| #887  | open   | unscheduled          | Worktree removal guard counts a clean merge and regenerated generated docs as lost work                                         |
| #880  | open   | v3.80.7 (published)  | branch-reject prompts repeat every earlier review of a stack, growing with each vote                                            |
| #877  | open   | unscheduled          | Sub-agent stop guard files a no-value removal request for a branch the parent session owns                                      |
| #874  | open   | v3.80.12 (published) | scratch-sweep-apply removes nothing from worktree scratch although the dry run proves those entries disposable                  |
| #872  | open   | v3.80.8 (published)  | branch-reject measures only against the default branch, ignoring a declared integration line                                    |
| #868  | open   | v3.80.8 (published)  | Voted delete of a worktree-held branch refuses every holder for a non-root user                                                 |
| #866  | open   | unscheduled          | A local branch-reject remove verdict deletes only the local copy                                                                |
| #863  | open   | unscheduled          | ls-remote missing-agent hint names a daemon restart, but CLI verbs need SSH_AUTH_SOCK in the calling shell                      |
| #862  | open   | v3.80.6 (published)  | worktree-reap tells agents that removing a merged worktree needs a human decision                                               |
| #861  | open   | v3.80.6 (published)  | merged worktree disposal deletes unproven (UNCERTAIN/REFERENCED) scratch entries                                                |
| #860  | open   | unscheduled          | delete-branch approval accepts only the literal reply delete branch                                                             |
| #858  | open   | v3.80.10 (published) | No verb lets a session remove its own spent scratch entries                                                                     |
| #856  | open   | unscheduled          | scratch_keep_marker_guard advises scratch-sweep keep for a live entry, but keep takes only an archive id                        |
| #855  | open   | unscheduled          | A seeded worktree cannot be removed: the force route is refused over the seeded copy                                            |
| #851  | open   | v3.80.13 (published) | gh api GET of a branch protection endpoint is denied as a remote branch delete                                                  |
| #847  | open   | unscheduled          | delete-branch records a vote-3 removal as conceded by the defender, even when the defender voted to keep                        |
| #846  | open   | v3.80.9 (published)  | The branch-removal ledger is written under the Claude directory and is neither gitignored nor tracked                           |
| #845  | open   | unscheduled          | A branch handed over to an open pull request still counts toward the open-work cap                                              |
| #837  | open   | unscheduled          | destructive_git: gh api remote-ref delete spelled with bracket globs is not recognised                                          |
| #835  | open   | unscheduled          | delete-branch and worktree-reap refuse a local branch identical to its own pushed upstream                                      |
| #832  | open   | v3.80.13 (published) | worktree-reap and the stop hook treat a reflog-only commit as unsaved when its patch is already on the default                  |
| #830  | open   | unscheduled          | destructive_git denies branch-reject request when its quoted reasons text mentions git branch -d                                |
| #828  | open   | unscheduled          | Nothing stops a push that recreates a branch the removal ledger records as voted out                                            |
| #827  | open   | unscheduled          | provision says to read the upgrade documents it lists, then deletes the staging folder that holds them                          |
| #824  | open   | unscheduled          | When the branch-sweep budget runs out, unmeasured branches lose their parked status                                             |
| #823  | open   | unscheduled          | branch-reject request opens at vote 3 on a first request, citing a vote-2 verdict that is not on file                           |
| #822  | open   | v3.80.5 (published)  | scratch-sweep-apply does not re-read a scratch worktree's git status before deleting it                                         |
| #821  | open   | v3.80.9 (published)  | The open-branch cap refuses the branch that would save staged or reflog-only work                                               |
| #820  | open   | unscheduled          | A worker branch with no creator record can be removed by nobody                                                                 |
| #819  | open   | unscheduled          | R-WRITE-PROTECTED-PATH denies a read-only git branch listing with a glob pattern                                                |
| #818  | open   | unscheduled          | delete-branch over several branches prints nothing until it ends, so a timeout loses every verdict                              |
| #815  | open   | unscheduled          | Sequence-blind git guards refuse chained branch switches as a discard                                                           |
| #814  | open   | unscheduled          | Repositories without the daemon installed have no sanctioned route to remove stale branches                                     |
| #813  | open   | unscheduled          | A tracked file the daemon rewrites stays dirty in every checkout, so a merged branch cannot be left or deleted                  |
| #812  | open   | v3.80.7 (published)  | Branch tools advise routes the advised tool then refuses, or give contradictory verdicts                                        |
| #811  | open   | v3.80.13 (published) | branch-sweep prints a raw traceback and exits 0 when the superseded proof runs out of time                                      |
| #810  | open   | v3.80.8 (published)  | branch-park adds an unpushed commit to the branch and can leave a new worktree behind                                           |
| #809  | open   | v3.80.8 (published)  | A default branch tracking one remote while its current copy lives on another breaks merge proofs                                |
| #808  | open   | unscheduled          | delete-branch remote-only refuses a stranded bot branch as protected or exempt without naming bot_owned                         |
| #807  | open   | unscheduled          | Detached gate and landing worktrees under session scratch pile up with no daemon verb that removes them                         |
| #806  | open   | v3.80.15 (published) | delete-branch cannot prove a branch whose only unique commit is a merge of two default ancestors                                |
| #805  | open   | unscheduled          | seed-worktree is refused by secret_file_guard on a downstream project                                                           |
| #804  | open   | unscheduled          | scratch-sweep-apply pointed at a worktree writes the scratch inventory into it                                                  |
| #803  | open   | unscheduled          | Branch delete decisions run ls-remote against leftover ref namespaces that have no configured remote                            |
| #802  | open   | v3.80.7 (published)  | branch-preflight lists branches as merged that branch-sweep refuses as unmerged                                                 |
| #801  | open   | unscheduled          | Scratch entry age reads the root ctime, which a container restart resets                                                        |
| #800  | open   | v3.80.6 (published)  | Stop chain past its deadline is denied whenever a SAFETY+BLOCKING handler is loaded                                             |
| #797  | open   | v3.80.3 (published)  | A landing branch pushed at the protected line tip counts as merged from day 0                                                   |
| #796  | open   | unscheduled          | scratch-sweep-apply hangs on the CPU after judging 2 of 12 scratch entries                                                      |
| #795  | open   | unscheduled          | A clean detached worktree whose HEAD is on the remote is refused as 'would lose N commits'                                      |
| #794  | open   | unscheduled          | v3.80.2 follow-ups: branch-hygiene wording, test gaps and false refusals (20 items)                                             |
| #790  | open   | v3.80.2 (published)  | The branch-removal rate limit (refuse_after) stalls a reviewed bulk clean-up (see #1045, planned)                               |
| #785  | open   | unscheduled          | worktree-reap refusal for uncommitted paths points at a destructive route, not commit-and-land                                  |
| #784  | open   | v3.80.2 (published)  | Pre-push landing check is skipped for a worktree whose venv is not at untracked/venv-\*                                         |
| #781  | open   | unscheduled          | No documented way to give an existing worktree its own venv                                                                     |
| #780  | open   | v3.80.9 (published)  | WIP cap refuses an independent reviewer dispatch that creates no branch                                                         |
| #779  | open   | unscheduled          | delete-branch --remote-only refuses in a batch the branches it deletes one at a time                                            |
| #778  | open   | unscheduled          | Coordinator seat needs an owner citation even for a branch delete the daemon proves safe                                        |
| #777  | open   | unscheduled          | delete-branch --remote-only cannot prove a branch held by a published tag                                                       |
| #775  | open   | unscheduled          | Branch cap can be dodged by an integration branch or an unguarded worktree route                                                |
| #773  | open   | unscheduled          | Secret guard denies git add/commit in a linked worktree because of an ignored secret-named file outside it                      |
| #771  | open   | unscheduled          | Session action items ignore the project root they are given (scratch-sweep verifier)                                            |
| #770  | open   | unscheduled          | A checkout at its branch-pool cap cannot create the branch it needs to commit a daemon upgrade                                  |
| #767  | open   | v3.80.13 (published) | Branch stop guard runs out of its fixed 8 s git budget on every stop in a checkout with ~90 worktrees                           |
