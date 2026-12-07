# Callout: the usage override no longer holds past 95%, and a paused session can still compact

**Plan**: 00479
**Audience**: operators

- **What was wrong.** `usage-pause clear` suppressed the usage pause until the window's reset, whatever usage did. After the first real override usage climbed unobserved to the account's hard limit and working agents died on HTTP 429.
- **What changed.** A new top-level `usage_backstop` block, on by default at 95% of either window (`enabled`, `threshold_percent`, `five_hour`, `seven_day`). While an override is in force, a window at or above the backstop pauses the session anyway, on every host whether or not it has a `usage_ceiling`. Below the backstop the override works as before, and with no override the host's own ceiling decides. An override marker that cannot be read counts as an override with no known end, and does not suppress the backstop either. The lift at the resume tick under an override now carries the suppression notice and no longer claims usage is back under the ceiling.
- **Compaction passes.** A prompt that is the `/compact` command, with or without arguments, is never held by the prompt gate, and does not start a pause, so the compaction before the limit and the supervisor's compact work while a session is held. No PreCompact handler reads the pause.
- **Action.** None needed. To change it, set `usage_backstop` in `.claude/hooks-daemon.yaml`; `enabled: false` restores the old override. Options: `docs/guides/CONFIGURATION.md`.
