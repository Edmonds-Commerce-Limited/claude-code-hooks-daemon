STOPPING BECAUSE: the review is complete and the reply is below.

**Verdict: changes requested.** The core fix is right. The 100 targeted tests pass, and the tests went in as their own commit (1ac5e642e) before the code. Two defects keep this fallback from meeting the requirement.

**Important**

1. **A failed fetch skips a ref that is still safe** (`worktree_create_handler.py:~390-414`). When the fetch fails, the handler goes straight to local HEAD, even if `refs/remotes/<r>/<d>` already exists. A stale origin ref carries no unpushed commits, and #655 itself asks for the branch to start at origin's default "fetched first or at least as last fetched". Two cases go wrong today:
   - Offline, or the fetch times out, on a clone that has fetched before: the branch gets the unpushed local commits back.
   - Several agents dispatched at once after origin moved: both fetches try to update the same ref, one fails with `cannot lock ref`, and that agent gets local HEAD.
     Fix: if the fetch fails, run `rev-parse --verify` on the existing tracking ref and use it if it resolves, warning that it is stale. Use local HEAD only when no tracking ref exists. Add a test where the fetch URL is broken but the tracking ref is present.
2. **Nobody sees the warning** (`:308-311`, `hook_result.py:640-644`). For WorktreeCreate the reply is only `{worktreePath}`, and the schema at `response_schemas.py:308` forbids any other key, so `guidance` is thrown away. The release note (line 8) says the warning is "carried in the creation result's guidance", which is wrong. Fix: write a marker file keyed by worktree path that the SubagentStart handler turns into context the agent sees, or at least have the hook print the reason on stderr. Correct the release note either way.

**Suggestions**
3\. **No opt-out, and the behaviour change is undocumented.** An agent sent to build on the coordinator's unpushed plan branch now silently starts from origin's default. The issue mentions "an explicitly requested base", yet the release note says "Nothing needs configuring". Add an option (for example `worktree_create.seed_from: remote|head`) and give the change its own callout in the note.
4\. **Latency.** 15 s for the fetch inside a 20 s overall limit is reasonable. Skipping the fetch when the ref is fresh is not needed once item 1 is fixed.

**Checked, no problem**

- Budget numbers: 560 is pinned only in `test_event_budgets.py`, and 570 only in `init.sh:3916`. The chain adds +5 +5 on top, so they agree. The hook has no timeout set, so Claude Code's 600 s default applies and leaves room.
- Non-origin remote, configured default, `--no-track`, a detached main checkout: all correct.
- `branches.home` and single-branch mode do not affect where the branch starts.

Test output is in `/workspace/untracked/worktrees/fix-655/untracked/scratch/rv661/out.txt`. I made that folder by hand rather than with `scratch new`, so it has no recorded owner. I did not write a script to reproduce item 1's lock failure, so that scenario is reasoned, not shown.
