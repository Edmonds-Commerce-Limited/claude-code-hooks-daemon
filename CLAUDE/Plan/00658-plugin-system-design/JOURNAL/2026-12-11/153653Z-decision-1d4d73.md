## 15:36 · decision · DESIGN.md — v2 re-review corrections: the chain clamp decides which result wins

Re-review of v2 (6bfbe5f91): 1 blocker, 9 should-fix and 4 nits, all corrected in DESIGN.md. They are mapped in §14.

The blocker was X1. The chain keeps the FIRST restrictive result, not the strictest (`core/chain.py:1163-1164`, and the
timeout path at `:916-922`). So making a plugin's ASK non-terminal was not enough: it still beat a later built-in DENY.

Decision: every plugin-origin result is non-terminal, DENY included, so built-in recorders still run. While the held
result is plugin-origin, a stricter later result replaces it, and `decided_by` follows. A plugin ALLOW on
PermissionRequest is no decision. Built-in behaviour is unchanged.

The other decisions:

- R5 is made explicit for upgrade Steps 15 and 16.5. No upgrade step validates plugins, which is a deliberate
  difference from project handlers.
- Plugin options stay raw in `Config`, and the lock is read after the load, so no plugin problem can fail a `Config`
  load.
- `write_protected_paths` is replaced by committed-only loading. Whether a human step is also needed went to the
  owner as Task 2.5.
- The vendor directory is `$DAEMON_DIR/plugins/` in both modes, with a `.git/info/exclude` entry so it survives a
  rollback.
