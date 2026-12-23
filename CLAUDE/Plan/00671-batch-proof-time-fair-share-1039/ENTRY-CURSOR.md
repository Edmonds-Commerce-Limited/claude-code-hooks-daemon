# Plan 00671: a cursor inside one scratch entry (Task 2.7)

**Status: superseded by [STUCK-ENTRIES.md](STUCK-ENTRIES.md).** Every STUCK entry measured
is a deadline case that the CLI budget walks whole, so the fix routes to the CLI instead of
adding a cursor.

Design note for Task 2.7: an entry larger than one walk budget is walked across runs
instead of staying STUCK. The invariant of [DESIGN.md](DESIGN.md) and
[LIVE-RECHECK.md](LIVE-RECHECK.md) holds: a saved record may save time or cause a refusal,
never by itself allow a delete. Line numbers are at `6049020b2`, in
`src/claude_code_hooks_daemon/`.

## 1. Current behaviour

- **Budget.** One `WalkBudget` (a deadline and an inode cap) is shared by every entry of a
  root (`core/scratch_walk.py:99-126`). `spend()` is charged once per inode, the entry
  root included (`:174`) and each child before its `lstat` (`:229`). The CLI default is
  300 s and 5,000,000 inodes (`core/scratch_apply.py:40-41`). The daemon's automatic apply
  uses 5 s and 100,000 inodes (`core/scratch_apply.py:44-45`, passed at
  `core/branch_hygiene_runner.py:148-149`). `scratch retire` takes the CLI default
  (`core/scratch_retire.py:355-356`), and the budget is built fresh per classification
  (`core/scratch_apply.py:306-309`).
- **Walk order.** Depth first from a stack: children are listed sorted, pushed in order and
  popped last first (`core/scratch_walk.py:182-184`, `:213`, `:237`), so the order is
  pre-order with children in descending name order. A spent budget, an unreadable node
  or a second device ends the walk with a reason (`:169`, `:199`, `:215`, `:229-236`).
  `walk_entry` returns it as `stopped` (`:310`), and nothing of the walk is kept.
- **STUCK.** `judge` returns STUCK with the walk's reason when the walk did not finish
  (`core/scratch_verdict.py:478-479`). Before that, an incomplete walk gets no idle time
  (`core/scratch_sweep.py:1268`) and no git classification (`:1286`). Its pointers are
  `unwalked` (`:848-849`), which also defers every git-holding actionable row of the root
  (`:918-968`, issue #608), and the root's report lists it as deferring (`:699-713`).
- **Root cursor.** The root-level cursor (`core/scratch_walk_cursor.py`) only rotates the
  entry order. The entry that spent the budget is retried only once the walk wraps round
  (`core/scratch_sweep.py:645-648`), so it does not stall its siblings. It starts from its
  first inode every time, though. An entry larger than one budget therefore stays STUCK
  in every run, and keeps its git-holding siblings deferred.
- **Task 2.6 record.** `PointerRecord` (`core/scratch_pointer_records.py:57-93`) proves an
  entry unchanged by an `lstat` of every directory and every pointer file, with
  (ino, mtime_ns, ctime_ns) equal, and has a 300 s life (`:50`). `is_racy` (`:116-126`)
  refuses to record a walk when any checked time is within `RACY_WINDOW_SECONDS` (2 s,
  `:54`) of it. The record is written only after a complete, clean walk (`core/scratch_sweep.py:1385-1407`).

## 2. Proposed design

**What a cursor records.** A cursor is kept per (scratch root, entry name). It holds:

- the entry root's identity: dev, ino, ctime_ns, kind;
- `resume_after`: the last path *recorded* by `_Walk._record`, in the walk's order;
- the **segments**: for each run that walked part of the entry, its wall-clock walk time and
  the checks of every node it recorded, as `(path, kind, ino, size, mtime_ns, ctime_ns)`.
  These are files as well as directories. A file rewritten in place moves only its own
  times, so a check list of directories alone, which is enough for Task 2.6's pointers,
  would miss it;
- the running facts `finish()` needs (`core/scratch_walk.py:283-292`): the counts and
  bytes, newest mtime and ctime, git markers, special files, and the hard-link table
  (dev, ino, nlink, names seen, the held-back times);
- `created_at`, for a maximum age (open question 3).

**Where it is stored.** One file per entry, `untracked/scratch-entry-cursors/<root key>/<entry>.json`.
`<root key>` is a digest of the root's path. The checks list is a JSON array of
fixed-shape rows. A file per entry keeps a large entry's checks out of the small files
the root cursor and the pointer records use. It is written like them: a temporary file,
then replace (`core/scratch_walk_cursor.py:72-83`). A missing, damaged or unwritable file
means "walk the entry from its start", with a log line, never a refusal.

**How a later run resumes.** The walk gains a start point: for each ancestor of
`resume_after`, from the entry root down, it re-lists the ancestor and pushes only the
children that come after the cursor's component in the walk's order. Each ancestor's
(ino, mtime_ns, ctime_ns) must equal its recorded check before its listing is used. The
walk then charges the run's budget as today. When the budget is spent again, the new nodes
become a new segment and `resume_after` moves forward. An entry is resumed only where the
root walk reaches it; the root cursor's wrap rule (`core/scratch_sweep.py:645-648`) is
unchanged.

**Recording a segment.** A segment is written only when none of its checks is racy under
the Task 2.6 rule (`is_racy`, 2 s). A racy segment is dropped, and `resume_after` stays
where it was. A segment whose walk stopped for any reason other than the budget
(unreadable, second device, vanished) is never recorded. That stop is the entry's verdict
reason, as today. Only the pass that acts records, as with the root cursor
(`core/scratch_apply.py:833-835`), so every classification of one run starts the entry
from the same point. A dry run reads cursors and writes none.

**Invalidation.** Any of these drops the whole cursor, and the next run walks the entry
from its first inode:

- the entry root's identity differs (the name was reused);
- a re-listed ancestor's check differs (a child was added, removed or renamed there);
- the final proof (below) finds any recorded path missing, or any check unequal;
- the cursor is older than its maximum age, or its format is unknown.

Dropping the whole cursor rather than the changed suffix keeps the rule single: there is
no partial trust.

**Completion.** When a segment reaches the end of the walk, the same run, before any
verdict, makes the **final proof**: one `lstat` of every check of every earlier segment,
with no listing, each equal to its record. Directory mtimes cover adds, removes and
renames; file times cover in-place writes. The proof is charged to the run's deadline but
not to its inode cap, since it holds no new node in memory. Only when the proof finishes
and every check is equal is the walk handed to `judge` as `finished`, with
`EntryStats` rebuilt from the segments plus the facts above. The cursor is then deleted.
A proof cut by the deadline leaves the cursor as it is and the entry STUCK (reason: "walked
across runs, final proof not finished").

## 3. Safety argument

- **A partial walk never yields a removable verdict.** Until the final proof passes,
  `walk_entry` still returns `stopped`. `judge` returns STUCK at
  `core/scratch_verdict.py:478-479` before any rung that could reach DISPOSABLE, and the
  row keeps `walk_complete=False`, so its pointers stay `unwalked` and the #608 deferral
  still holds. The STUCK reason changes only in wording: "walked across runs: N nodes,
  resumes at <path>".
- **Judged only on one complete, unchanged walk.** The verdict is computed only in the run
  that walked the last segment and proved every earlier check equal. So at that run every
  recorded node exists with its recorded identity and times, no directory gained or lost a
  child, and nothing changed within 2 s of the segment that read it. That is the state a
  single walk of that run would have read, up to the same non-atomicity a single walk
  already has between its first and last inode. The idle time, keep markers, specials, git
  markers and hard-link counts come from that proven state, never from a time the proof
  does not cover.
- **A cursor cannot add a fact that keeps an entry safe less.** It only stores nodes. A
  dropped or damaged cursor means walking more, never trusting more.
- **The delete paths still re-check live.** The sweep re-reads the keep marker and
  `in_use` just before each deletion (`core/scratch_deletion.py:151`, `:205-216`). Retire
  removes only its judged inventory, each node re-`lstat`ed and matched on dev, ino, kind,
  size and mtime (`core/scratch_own_plain.py:141-147`, `:196`). Neither reads a cursor.

## 4. Red tests to write first

01. An entry over the inode cap is STUCK on its first run, with the resume reason, and
    nothing in it is deleted.
02. Over enough runs at a fixed small cap, the same entry is judged, and gets the same
    verdict and stats as one walk at an unbounded cap (warm equals cold).
03. A file rewritten in place in an already-walked segment, keeping its size: the cursor is
    dropped, the entry is STUCK this run, and it is walked from its start.
04. The same with the mtime set back by `os.utime` (only ctime moves): the cursor is still dropped.
05. A child added, removed or renamed in an already-walked directory, and the same in a
    cursor ancestor: the cursor is dropped.
06. The entry removed and re-created under the same name between runs: the cursor is dropped.
07. A node changed within 2 s of its segment's walk: the segment is not recorded and the
    cursor does not move.
08. A final proof cut by the deadline: STUCK, no verdict, the cursor is kept unchanged.
09. A keep marker in a later segment: KEPT; a keep marker created in an earlier segment's
    directory after it was walked: the cursor is dropped.
10. A git marker in a later segment that points into a sibling: the sibling stays
    protected, and git-holding siblings stay deferred until the proof passes.
11. A hard-linked file with one name per segment counts its times as one inode would.
12. A dry run never writes a cursor; a damaged or unreadable cursor file walks from the start.
13. Retire of a cursor-judged entry removes nothing that changed after the proof.

## 5. Open questions for the reviewer

1. The final proof costs an `lstat` per node, which is near the walk's own cost. Should the
   proof be bounded by the deadline alone, as proposed? Or should it also grow like
   SLICE-ESCALATION.md in the CLI? Above a proof that fits one deadline, an entry is still STUCK.
2. Should a segment that finds a recent change, a keep marker or a special file give a
   keeping verdict (LIVE, KEPT) early, or stay STUCK until the proof, as proposed?
3. What is the cursor's maximum age? Task 2.6's 300 s is too short for automatic runs.
4. Should retire's scoped run, and the pointer-only walk of an unjudged entry
   (`core/scratch_sweep.py:1357`), also read and write entry cursors?
5. Should an entry with a live cursor be walked first in the next run, ahead of the root
   cursor's rotation?
6. Is a per-entry checks file of several megabytes acceptable for an entry with millions
   of inodes, or should cursors be capped and the entry left STUCK beyond that size?
