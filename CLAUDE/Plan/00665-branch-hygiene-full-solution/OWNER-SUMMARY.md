# Scratch and done worktrees in v3.81.0: the one-page summary

For the owner, in plain words. The detail is in [DESIGN-scratch-ttl.md](DESIGN-scratch-ttl.md) and
[DESIGN-done-worktree-reap.md](DESIGN-done-worktree-reap.md).

## What changes for a seat

- Every piece of throwaway work declares how long it lives. A seat runs
  `bin/hooks-daemon scratch new <name> --ttl <1m|5m|60m|24h>`, which prints the path to use. There is
  no default: without `--ttl` the command is refused, and the refusal lists the four limits.
- Each session gets a directory for the day at its start, and a long-running session gets the next
  day's directory at its first prompt of that day. Both are announced in the session.
- Anything that must outlive a day goes in a plan folder, a commit or an issue.
- One kind of entry is not removed for you. A scratch entry holding a git repository (a clone, or
  anything with a `.git` inside) is never removed automatically, expired or not. The sweep logs it, and
  its seat removes it when done. No session line shows such entries yet; only the events file does.
- A finished worktree is removed by itself, by the automatic cleanup. To do it at once, run
  `bin/hooks-daemon worktree-reap --reap --whole`. The prompt-time hygiene line names that command
  when there is a finished worktree left.

## The four folders and the stamp

- `untracked/scratch/` holds four folders only: `ttl-1m/`, `ttl-5m/`, `ttl-60m/` and `ttl-24h/`.
- Every entry is named `<unix time it was made>-<name>`, for example
  `ttl-60m/1766505600-test-run`. The number in the name is its age. Nothing reads file times, except
  for an unstamped stray, as a fallback.
- An automatic sweep, run in the background from the prompt, removes every entry older than its
  folder's limit, except one holding a git repository. There are no verdicts, holds, archives or keep markers. The limit is the writer's
  promise: an entry still in use past its limit is removed, and the fix is a longer folder.
- The other exception: the day directory of a session seen in the last 24 hours is never removed, so a
  session running for days never loses its working directory.
- A new file or directory written straight into `untracked/scratch/`, outside the four folders, is
  refused at write time, and the refusal names the command to use.

## The migration, once

- The first time the upgraded daemon sees a checkout, it records a migration date 24 hours later in
  `untracked/scratch-migration.json`, and the session start line says that date.
- On that date, everything already in scratch (the main checkout's and every worktree's) is moved into
  the main checkout's `ttl-24h/`, stamped with the move time, so it gets a further full 24 hours.
- The move skips, and names, three things: an entry holding a git repository, an entry a running process
  is working in, and the old directory of any session seen in the last 24 hours.

## What a worktree removal keeps and removes

A worktree is KEPT, with the reason named, when any of these is true:

- it has commits not on the default branch, or uncommitted tracked changes;
- it has untracked files that are not ignored;
- a process is working in it or has a file open in it;
- it holds a nested repository anywhere, ignored folders included;
- part of it is on another filesystem, or a git operation (merge, rebase) is in progress;
- it is the calling session's own worktree, it was written to in the last 60 minutes, or it is locked;
- it was made from the other side of a shared checkout.

Otherwise it is done, and it is REMOVED whole:

- its leftover scratch is moved, not copied, into the main checkout's `ttl-24h/` and gets 24 more hours;
- every git-ignored file in it is deleted with it, counted, never named. That is caches and build
  output, and also a local settings file such as `.env` if one is there;
- its merged branch is deleted through the same route as `delete-branch`, and the restore SHA is printed;
- any commit only its reflog holds is pinned under `refs/reaped/<name>/<n>` for 14 days first. A
  pin is cleared at the start of a later whole removal, by hand or automatic, once it is 14 days old.

## The automatic cleanup removes a finished worktree whole

- Every automatic route calls the removal above, one worktree at a time, with all its checks. No list
  of files to keep decides anything: a finished worktree goes, whatever ignored files it holds.
- An agent is warned before the removal when the worktree has to wait. One written to in the last hour,
  or still in use, is named in the session line with the warning that its ignored files will be deleted
  and that anything still needed must be copied out.
- There is no warning before the removal of a worktree that was already quiet for an hour when the
  cleanup first sees it. Just after the upgrade that is the usual case, so the release note tells people
  to check their worktrees before they upgrade.
- The line after a removal says how many ignored files were deleted and where the scratch went.
- A finished worktree whose own history alone holds a commit, for example after an amend, goes too. The
  commit is pinned for 14 days first, and the line after the removal names the pin and the commit.
- A plain `worktree-reap --reap` keeps a worktree that holds ignored files, and names the `--whole`
  command.

## What the release needs from a human

- The project's own `.claude/hooks-daemon.yaml` still carries two keys this release retires:
  `scratch.sweep.auto_apply` and `scratch.caps`. They load with one warning each, so nothing breaks, but removing
  them is a config edit, and only a human makes those.
- The release itself runs under the existing standing grant. Nothing else in this work needs a human.
