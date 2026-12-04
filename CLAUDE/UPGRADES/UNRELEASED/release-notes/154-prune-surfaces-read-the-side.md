# Callout: every prune-judging surface now reads which side of a shared checkout made a worktree

**Plan**: 00646
**Audience**: operators

- **What was wrong.** A checkout shared between a container and its host records each worktree path in the form of the side that made it, so from the other side that worktree looks missing. `worktree-reap`, the stale-checkout advisory, the interrupted-removal recovery text and `branch-sweep --clean` all read "missing here" as "gone" and could report live work as stale, offer a bare `git worktree prune`, or hand git a removal it then refused.
- **What changed.** Each surface classifies the worktree list once per run with the side model. A `foreign-side` record is reported "judge from the other side": `worktree-reap` keeps it, the stale-checkout advisory does not count it as stale (it lists it in a "Not judged from this side" section whenever something else is reported), `worktree-evacuate` refuses it, `branch-sweep` labels its path instead of listing it as missing, and `branch-sweep --clean` skips it and keeps its branch rather than surfacing git's refusal. `branch-sweep --json` records gain a `worktree_side` key.
- **Unverifiable records.** A missing record with no proof of which side made it is treated the same way for anything destructive and reported "could not verify which side made it". Until worktree creation writes origin markers, a worktree whose directory is missing is reported this way rather than as stale.
- **No bare prune.** While any foreign-side or unverifiable record exists, the stale-checkout advisory and the interrupted-removal recovery name no `git worktree prune`, because it has no per-path form and would drop the other side's record too.
