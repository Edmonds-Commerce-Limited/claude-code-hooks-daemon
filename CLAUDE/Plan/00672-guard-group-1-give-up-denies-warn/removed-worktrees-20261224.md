# Worktrees the first v3.81.0 cleanup run removed

The automatic run after the restart on v3.81.0, 2026-12-24, 15:12Z to 15:18Z. All nine lay in the agent worktree
directory. "In main" was checked again by hand with `git merge-base --is-ancestor <tip> origin/main` (c99525cd9).

| Worktree       | Branch           | Tip            | Proof   | Pin  |
| -------------- | ---------------- | -------------- | ------- | ---- |
| agent-a49c767f | detached         | `7b4eee42608d` | in main | none |
| agent-a4f0d445 | detached         | `88a11d7a9da0` | in main | none |
| agent-a7b86f63 | detached         | `1bd88cbef523` | in main | none |
| agent-a88940d9 | detached         | `80405ba61819` | in main | none |
| agent-a99f76a4 | detached         | `205077e53eed` | in main | none |
| agent-acea8d6e | detached         | `11f24c52f8a2` | in main | none |
| agent-ad475b29 | detached         | `0f586a7d16b2` | in main | none |
| agent-ad72981c | `release/3.81.0` | `570e5862e5fa` | in main | none |
| agent-aee66dc1 | detached         | `4601303c8b1c` | in main | none |

The run also deleted three merged branches: `docs/worktree-location-rules`, `fix/3.80.18-done-worktree-reap` and
`release/3.81.0`.

## Was a commit held only by a removed worktree?

- The reaper pins every commit that only the worktree's HEAD reflog holds under `refs/reaped/` before it removes the
  worktree. There is no ref under `refs/reaped/`, so it found none.
- `git fsck --dangling` after the ninth removal listed 16 dangling commits, and the same 16 after the run had ended.
  The newest is of 2026-12-21; seven are dropped stashes (`WIP on ...`).
- What this does not prove: there is no such list from before the run, so an older commit held only by one of these
  reflogs would be among the 16. The missing pins speak against it.
