# Red list for the branch-hygiene unit

The rows of this unit, agreed with the reviewer before any test is written. Each reads: state, act, what must hold.
"Stays" is green before and after. "Whole" means `worktree-reap --reap --whole --only <path>`. The rows were checked
against v3.81.0, which had already changed several states; the present release is checked again when a row is written.

## Worktrees

### A reused worktree (#1131)

- Stays, for whole: two commits of another line in the reflog, the worktree now on a merged branch. It goes, and the
  commits are pinned for 14 days.
- One more commit on the first topic, made after its judged tip. Whole pins it, names it and goes. A plain
  `git worktree remove` keeps the worktree and names whole as the route.
- Stays: a commit the present HEAD reaches counts only through a removal of that same branch.

### A worktree held by what the daemon wrote (#1073, #1140, #644)

- The only ignored content is the caller's session directory with `.scratch-session.json` in it: whole works at once.
- The session directory of a live session in another worktree: whole moves it and never deletes it.
- As above plus `untracked/.gitignore` with the daemon's exact text: goes. One changed byte: kept. Red on v3.81.0, with
  and without a session directory beside the file.
- The guard on a plain `git worktree remove` and the reap give the same answer on the trees of these rows.
- A tracked, changed file whose content equals the same path at a commit a live branch holds loses nothing. The same
  content at another path, or only at a commit no ref holds: kept. Red on v3.81.0.
- The same for an untracked file whose bytes equal the same path at HEAD or on a live branch.
- `CLAUDE.md` or `.claude/HOOKS-DAEMON.md` changed only where the daemon generates it (in `CLAUDE.md`: inside its marked
  block): goes. One changed line outside the block: kept.
- A worktree registered inside another: the outer one stays while the inner one holds unproven work, and the inner one is
  named.
- A detached worktree whose reflog alone holds a commit: a plain remove keeps it and names the commit with the command
  that gives it a ref.
- `worktree-reap --whole` without `--reap` lists what would go, stay and be pinned (#1140).
- A branch name that lives in a submodule: `delete-branch`, `branch-reject` and "No agent worktree named" say so (#644).
- Stays: a session directory with one work file is kept, and so is one whose process is alive.

## The vote

### A verdict that is lost (#903)

- The reviewer ends with a hand-back tool call that carries the verdict block, and its last text is other words or empty:
  the verdict is on file. Only the hand-back call of the last assistant message counts, no other tool call and no earlier
  message. A last text with a different verdict: not recorded. The fixture takes its shape from a real transcript, since
  the cause is not confirmed yet.
- The final message is split over two transcript records of one message id: recorded, not "reply-mismatch".
- The stop comes before the transcript is written to the end: a cause of its own.
- Each cause of "ignored" is named in the log, and `delete-branch` names the failure record of that tip. For a mismatch
  the log has both lengths and the first differing position, never the text.
- Stays: a reply that really differs from the transcript is not recorded.

### A vote for a repository without a session of its own (#895)

- A request recorded in repository B, its prompt dispatched unchanged from a session in A: admitted, and the verdict
  lands in B's store.
- One changed byte, or a repository in which no such request is on file: refused.
- The path is part of the digest, and B's stored request names the same path.
- The gate finds B's main checkout by git itself, with no link on the way, and B's store lies inside B. It looks in that
  store only, never also in A's.
- The stop recorder takes the store from the binding made at dispatch, never from the reviewer's text.
- B's store has another format version: refused, naming both versions.

### Two commands that send the operator to each other (#1123)

- An expired vote-3 removal for this tip, one already used, or one whose inventory no longer matches: `branch-reject
  request` opens a new round and quotes the old decision as evidence. The existing limits still count, so voting is not
  endless.
- The branch was removed at this tip and is there again: `delete-branch` says so, with the date of the removal record.
- One table over every refusal state of `delete-branch` on a verdict: the route it names is accepted by the command it
  names.
- Stays: a usable verdict keeps the vote closed; a used one deletes nothing a second time; a complete decision is final.

### A finished background command holds a worktree (#1126)

- A record younger than 24 hours names the worktree and no such process runs, or its pid now belongs to another process:
  `delete-branch` is not held.
- The record file cannot be read: not a refusal.
- Stays: a process with its folder or an open file in the worktree holds it, and so does one whose command line names it.
  A process table that cannot be read at all refuses.

### Prompts without a bound (#1127)

- 600 commits and 350 files: the prompt stays under a fixed size and names the inventory file and its sha256.
- The inventory file is changed after the request: the dispatch is refused. The answer names the sha256 the reviewer read,
  and a verdict on another inventory is not usable.
- One verdict line for a named group covers the group. An item in no group: not usable, and the item is named. A group
  that holds a test, plan, document or config file without a citation of its own: not usable.
- Commits a configured upstream remote holds are left out, with their count. The upstream is read live for this request; a
  stale tracking ref does not count. Remote not reachable: all are listed. Leaving commits out never proves a removal
  without a vote.

## A guard that refuses a read (#1026)

- `git cherry main "$b"` in a loop over `$(git branch -r)` writes no file: not refused by `write_protected_paths`.

## Last, as a release of their own: new features

- #1137, a complete verdict for work finished elsewhere. The author cites a commit in another repository: a new round
  opens, and the decider gets the citation. An unreadable citation, or the author's word alone: kept. The refusal names
  this route and the completion date.
- #1135, a finished standalone clone. A clean clone with two linked worktrees: one command removes the worktrees, then the
  clone. One unpushed commit, stash, untracked file, reflog-only commit or live process keeps everything and is named. A
  worktree of the outer project in the same folder is left alone.
