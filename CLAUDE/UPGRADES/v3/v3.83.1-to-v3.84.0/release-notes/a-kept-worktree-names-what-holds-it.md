# Callout: a kept worktree names what holds it

**Plan**: 00672
**Audience**: everyone

**A KEEP line of `worktree-reap` names the entries in `untracked/scratch/` (issue #1061).** It used to name only the folder. When a recorded no-value removal covers commits that no branch holds, the line says so, with the branch and its tip. Until now such a line named only leftover files, and the commits looked forgotten.
