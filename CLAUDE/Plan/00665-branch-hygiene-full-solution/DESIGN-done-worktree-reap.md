SUPERSEDED FOR SCRATCH by the owner's ruling of 2026-12-23: see [DESIGN-scratch-ttl.md](DESIGN-scratch-ttl.md). Every
hold, archive, sealed-hold, verdict and expiry section below no longer applies. What survives here is the worktree
rule only: done tests 1a to 1h, the filesystem checks (2), the A1 pins, the A5 lock and the foreign-side rule (7).

Design note v2: a done worktree is reaped whole (owner ruling, 2026-12-23). v1 was reviewed adversarially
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
      pinning fails. Seen in the field: the current reaper, proving by the tip alone, reaped a detached worktree and
      lost the only reference to a commit whose content is regenerable. That was a clean merge of main into one
      daemon-regenerated CLAUDE.md line on no ref. Its pin was then refused by a path guard's false deny. This is
      the red test's first example (a reflog-only merge over a commit on no ref).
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
11. ONE SCRATCH RELEASE (owner, 2026-12-23): the groups the scratch table adds to this design. Each was ruled by the
    coordinator and goes to the reviewer's attack before its red tests \[S<n>\].
    - S1, G18, scratch follows the main checkout. A session's directory and every `scratch new` entry resolve to the
      MAIN checkout's `untracked/scratch/` through the git common dir, never to the worktree the cwd sits in. That
      covers the SessionStart handler (`handlers/session_start/scratch_sweep.py:226-238`) and the verb
      (`daemon/cli.py:7759-7768`). Measured cause: 55 of 69 worktrees here were kept only for their own inner scratch,
      and 25 of the 28 inner session directories were made by one long session. With no main checkout on this
      machine (a shared-checkout other side), the worktree's own scratch is used, and the SessionStart line says so.
      Existing inner scratch is never moved: it is held or reaped by section 3 only. The verb prints an absolute
      path, and briefs say "use the path the verb prints". The cap counts only the roots it judges: the main root,
      plus each named fallback root.
    - S2, G19, root scratch is held, never kept for ever. An entry past its TTL whose verdict is UNCERTAIN or
      REFERENCED goes into the hold (section 6's bounds and TTL), restorable by id. LIVE, STUCK, PROTECTED and a
      `.scratch-keep` entry stay. A full hold refuses the entry, says so, and never deletes it. This is what clears a
      machine whose pile is root scratch with no proof (1,067 UNCERTAIN and 107 REFERENCED on one client).
    - S3, P1 by name holds, never deletes. A file that is disposable only by its NAME (`CONSUMED_SHAPES`,
      `core/scratch_verdict.py:76-91`) is moved into the hold, not deleted. Probed on v3.80.17: a prose file named
      `journal-notes.md` was deleted for good by both the automatic and the manual apply, while a same-content
      `notes.txt` was kept. Every disposal line names its proof (P1..P5) [#1103, G10].
    - S4, a manifest honours its names. `retire --worktree-manifest` disposes only the entries its lines name.
      Anything else in that worktree it would have disposed is listed as "not named, left" [#1103, G13].
    - S5, G17, no worktree under scratch. A `git worktree add`, or a worktree move, whose target resolves into a
      scratch root is refused. The refusal prints the same command with the caller's own arguments under
      `<worktree_root>/<name>`. Detection reuses the shared segmenter and the cap guard's path logic, and an
      unparseable command gets an advisory, never a deny. A sweep root that contains a worktree root is refused in
      config. Existing worktrees under scratch are migrated by `git worktree move` only; locked, live and other-side
      ones are skipped, each named. The location is ONE setting, `worktree_root` (default `untracked/worktrees`). Our
      WorktreeCreate hook places Claude Code's worktrees there too: one constant today
      (`core/worktree_naming.py:25`), and accepted by Claude Code 2.1.353 in a live test.
    - S6, protected worktrees and a count cap at `worktree_root`. The reap honours protected, ledgered and release
      worktrees and branch policy [#694, #695]. A count advisory and a size advisory over `worktree_root` ship with
      it, so the pile cannot move there.
    - S7, the inventory finishes or says it did not. The P3 hashing budget and the walk deadline resume from a saved
      cursor across runs. An entry not yet judged is reported as "not yet judged", never as STUCK [G5].
    - S8, an abnormal exit is covered. A session that ends without WorktreeRemove (measured: an aborted headless
      session left its hook-made worktree registered) is caught by section 8's sweep. After the release, one
      observed session must show WorktreeRemove firing on a clean exit: an acceptance check, not a blocker.
12. THE DRAIN IS AUTOMATIC (2026-12-23: the archive needs no person to clean it). This section overrides sections 4,
    6 and 11's S2 wherever they differ. Nothing in the hold waits for a person.
    - D1, expiry runs on its own. The prompt-time hygiene runner (`core/branch_hygiene_runner.py`, once per
      interval) deletes every held entry past `hold_ttl_days` (default 14), along with its refs/reaped pins, on every
      run. It runs whatever `scratch.sweep.auto_apply` says, because it deletes only what has already served its
      hold. Each run is bounded by count and time and resumes on the next one. `purge-held` stays only as a way to
      clear the hold sooner.
    - D2, the sealed hold expires too. It uses `sealed_ttl_days` (default 30). The coordinator's pool line names it
      7 days before. Then it is deleted automatically, with only names logged. The owner can restore or purge sooner.
    - D3, a full hold never blocks the cleanup. When full, the oldest held entries are deleted first (each with a
      `scratch-hold-evicted` event) until the new batch fits. Only a single batch larger than the whole hold refuses,
      and that is named.
    - D4, the end state of every class: an entry is deleted (by its proof now, or by the hold's expiry later),
      restored by someone, or kept because it is real work (unmerged commits, uncommitted changes, a live process, a
      `.scratch-keep` marker). No entry is kept for ever merely because nothing judged it.
    - D5, required tests: expiry deletes with auto_apply false; the sealed hold expires; a full hold evicts the
      oldest and holds the new batch; the expiry run's budget resumes.
13. REVIEW OF SECTION 11 (reviewer's attack, binding for the red round) \[T<n>\]:
    - T1, S1 meets the path guards. Every guard that judges a path by the session's own project root must accept the
      main checkout's scratch root explicitly, with a red test per guard: project_containment
      (R-WRITE-OUTSIDE-PROJECT-ROOT), subagent_worktree_write_guard (R-SUBAGENT-CROSS-WORKTREE-WRITE), and every rule
      keyed on `untracked/scratch/`. Those are scratch_unowned_entry, the lint scratch exemption (#1080), the
      issue-report reproduction-path rule, the scratch-path-in-tracked-content guard and the secret guard's path
      classes.
    - T2, S1's main root must be real on THIS side. It exists, it is writable, and it is the same tree here. A shared
      checkout's common dir can name the other side's path, and a bare common dir has no checkout, so both fall back.
    - T3, S1 liveness: an entry in the main scratch whose owner session works in a worktree is in use while that
      session is live, not only while a process's cwd is inside the entry.
    - T4, S2 for REFERENCED: the hold line names the tracked file that references it. At expiry the reference is
      checked again: a still-referenced entry stays held, or the coordinator is warned before it is deleted.
    - T5, S2 volume: oldest first, a bounded count per run, a rename on the same filesystem (never copy then
      delete), and a full hold stops cleanly with a count.
    - T6, S3: the move into the hold comes before any delete, atomically. The upgrade notes tell every client to set
      `scratch.sweep.auto_apply` back to true, so the interim setting does not become permanent.
    - T7, S5 bounds: `worktree_root` is refused inside a scratch root, outside the repository, and equal to the
      repository root.
    - T8, S5 ownership: moving Claude Code's worktrees out of `.claude/worktrees/` breaks every place that reads that
      directory as the agent-worktree signal (agent_ownership's harness_directory, idle_agent_worktrees,
      live_agent_work, worktree_reaping). Ownership moves to a recorded marker FIRST, with red tests.
    - T9, S5 live test: the removal half too, covering ExitWorktree keep and discard, WorktreeRemove, and the
      isolation cleanup.
    - T10, S7: a saved cursor is re-validated against the tree (entries added, removed or replaced since), and an
      entry "not yet judged" is never disposed.
    - T11, missing groups: #1102 (setuid helper), #617 (other users' unreadable cwd), #801 (ctime resets the TTL on
      restart), #652 (host processes invisible from a container) and #1060's expiry half. Without them the machines
      with STUCK entries get nothing from this release, so they join section 11 as S9 to S13 at the freeze.
