# Callout: `branch-sweep` no longer protects a scratch clone only because its history is long or it holds annotated tags

**Plan**: 00474
**Audience**: operators

- **What changed.** A scratch entry holding a clean, pushed `git clone` of the project was kept as PROTECTED ("N ref tips, more than 200 are proved") when the clone had more than 200 commits of history. Two miscounts caused it: the listing of reflog commits was capped in a way that made git walk history, so ancestors of every tip were counted as tips; and an annotated tag was counted twice, once as its tag object and once as the commit it names. Both are fixed: only real tips count, and a tag is counted as the commit it names. The cap itself (200 tips) is unchanged.
- **What did not change.** A clone with a commit no live-verified remote branch contains (an unpushed commit, a commit only a reflog, `ORIG_HEAD` or `FETCH_HEAD` still names, an annotated tag on unpushed work) is still PROTECTED, as is a clone with a stash, a dirty work tree, or genuinely more than 200 distinct tips.
- **What to do.** Nothing. A worktree kept for this reason is evacuated at the next `branch-sweep --clean --apply`.
