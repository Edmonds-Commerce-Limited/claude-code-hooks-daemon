# Callout: a scratch entry is no longer pinned by another checkout's absolute path

**Plan**: 00646
**Audience**: operators

- **What was wrong.** The scratch sweep searches process command lines, environments and tracked background commands for an entry's absolute path and for its project-relative path (`untracked/scratch/<name>`). The relative form also matched inside an absolute path into a different checkout, so a session running in the main checkout whose commands named `/workspace/untracked/scratch/s-X/...` marked `/workspace/untracked/worktrees/<wt>/untracked/scratch/s-X` as live. That held every merged worktree with a same-named session directory.
- **What changed.** A relative path now matches only a relative token. `untracked/scratch/x`, `./untracked/scratch/x`, `../untracked/scratch/x` and `$PWD/untracked/scratch/x` still pin the entry; `/workspace/untracked/scratch/x` and `foo/untracked/scratch/x` do not. The absolute path is unchanged, so an absolute path that is this entry still pins it. The report, `--apply`, `worktree-reap` and the archive checks share the one rule.
- **Cost.** None known: a relative token typed in this checkout is still honoured, so the check errs towards holding when unsure.
