Design note v2: a done worktree is reaped whole (owner Q50, 2026-12-23). v1 was reviewed adversarially
(nine points, R) and by the coordinator (three, C); each is answered inline, marked \[R<n>\] or \[C<n>\].

01. DONE: all must hold, each read fresh, and all re-read after the moves (section 3):
    a. the tip is an ancestor of origin/main, fetched in this run; a failed fetch fails closed, never a stale ref [R9].
    A squash- or rebase-merged branch never qualifies, by design: its content is proven by the voted route, not
    here. main's protection (no force-push) is asserted in code, not assumed [R9];
    b. no commit on its branch is missing from origin;
    c. no tracked change, including hidden ones: `git ls-files -v` entries flagged assume-unchanged (lowercase) or
    skip-worktree (S) that differ from HEAD, intent-to-add entries, and a sparse checkout all refuse [R4];
    d. git state: no in-progress operation (MERGE_HEAD, CHERRY_PICK_HEAD, REVERT_HEAD, BISECT_LOG, rebase-merge/,
    rebase-apply/); no non-empty refs/worktree/\* or refs/bisect/\*; no config.worktree; no submodule gitdir under
    .git/worktrees/<n>/modules unless every commit in it is in history [R3b-d]; not `git worktree lock`ed [R7];
    e. reflog: every entry of the worktree's HEAD reflog is reachable from a ref. Otherwise refuse, naming the
    commits, or pin them under refs/reaped/<name>/<n> first (that choice is open, for review) [R3a];
    f. no registered worktree lies inside it: a hard refusal [R7];
    g. in use: no process cwd or open file inside it in this PID namespace, AND a quiet period: no file under it
    modified within `quiet_minutes` (default 60), AND no live session or agent record naming it (the seat's
    session record, an agent's WorktreeCreate record, an open plan work row). A seat idle in another container
    is caught by the record and the quiet period, not by the process check [R5, C1];
    h. not the calling session's own worktree, and not the main checkout.
02. FILESYSTEM: every path is lstat'd before the move. Any st_dev different from the worktree root's (a mount point,
    or a bind mount inside an entry) refuses the worktree with nothing moved; a rename that fails with EBUSY or EXDEV
    is a refusal with nothing moved [R2]. Expiry deletes are one-filesystem [R2]. An outside-root worktree on
    another filesystem from the hold store refuses with that reason named in its verdict; a per-filesystem hold is a
    later option [R8].
03. REAP, one verb, one batch record: each untracked or ignored top-level path is renamed into the hold store,
    recording origin, branch, tip and name. Then 1c and 1g are re-read; then `git worktree remove` (no force); then
    the branch delete through the merged proof. If any step after the first move fails, every moved entry is moved
    back, and a crash is rolled back from the batch record on the next run [R6]. Proof line: "REAPED <name>: tip
    <sha> merged; N entries held as <ids> until <date>; restore: scratch-sweep restore-held <id>" [R8].
04. SEALED, never deleted \[R1, C2\]: entries whose NAME matches the credential name list (the name only, never
    content; names alone are logged) go into a separate sealed hold: mode 0700 and outside any path an agent reads.
    They are restored only by the owner's command. A false match is therefore archived, never lost.
05. STILL REFUSES, by name and reason: everything in sections 1 and 2; a nested repository holding a commit not in
    history (one whose commits are all in history is held); and a full hold store, which refuses the whole worktree
    with nothing moved.
06. DRAIN \[C3, R8\]: today nothing expires held content (scratch_hold_store.py:69-74), so a full store would become
    the new "keeps everything". Add a hold TTL, `hold_ttl_days` (default 14, stated in every proof line). An expired
    entry is deleted one-filesystem, with a `scratch-hold-expired` event naming it. The sweep runs it, and so does
    `scratch-sweep purge-held --older-than`. The session-start pool report shows the store's fill (ids, bytes,
    oldest) and warns at 80% with the purge command. The sealed hold never expires by itself: its fill is shown and
    only the owner clears it.
07. SCOPE: every registered worktree of this repository at any path, so #1099's outside-root worktrees are judged.
    Other-side worktrees are never touched from this side. Every verdict is printed as it is reached, ending "judged
    N of M listed; K skipped, each named". No kill timer; a resumable batch record.
08. AUTOMATIC RUN \[C1\]: cleanup_after_merge reaps only the merged branch's own worktree, and only after a grace
    period since the merge (`reap_grace_minutes`, default 60) has passed with 1g still holding; a later sweep
    catches it otherwise. A run by hand covers every worktree, with the same checks.
09. CLOSES: #1096, #1062, #1099, and the worktree half of #1073; #1060 and #1046 are to confirm in review. Named retire
    (#1091) stays for scratch outside worktrees and is superseded only for worktrees [C].
10. APPROVED TO BUILD (second review), with these binding points \[A<n>\]:
    - A1: 1e PINS. Reflog-only commits go under refs/reaped/<name>/<n>, each tied to its hold id; the purge and the TTL
      that remove the held entries delete those refs too. The pins are listed in the proof line. Refuse only if
      pinning fails.
    - A2: one bounded walk serves both 1g's quiet period and section 2's st_dev check. A walk that cannot finish within
      its budget gives SKIPPED with the reason, never "quiet" or "same device" by default.
    - A3: after the moves, all of 1c to 1h are re-read. A move-back that fails because the name was recreated leaves
      the entry held, and the verdict names its restore id.
    - A4: `restore-held --to <dir>` (default: a fresh scratch entry). It never recreates a path inside a removed
      worktree.
    - A5: one reap lock per repository, the hold store's lock held for the whole batch, so the automatic run, a hand
      run and two seats sharing the repository cannot race.
    - A6: the sealed hold sits in the project's untracked tree (same filesystem), mode 0700, among the secret-guard's
      protected paths. Its fill is a pool warning to the coordinator.
    - A7: the credential match reuses the secret guard's own path classes, so there is one list. Only the name and the
      class are logged.
    - A8: required tests: a bind mount inside an entry; a reflog-only commit (pin, then restore of the ref);
      assume-unchanged with an edit; a nested registered worktree; a crash mid-batch, then the rollback on the next
      run; a full store (nothing moved); an expired entry with a mount below it (one-filesystem); and a squash-merged
      branch (not done).
