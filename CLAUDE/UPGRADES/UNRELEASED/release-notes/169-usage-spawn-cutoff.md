# Callout: no new sub-agents or background jobs near the account usage limit

**Plan**: 00479
**Audience**: operators

- **What was wrong.** A session close to its account usage limit kept starting sub-agents and background jobs, which the limit then cut off part-way, losing their work. The only usage brake was the pause, which applies only on a host with a `usage_ceiling`.
- **What changed.** A new `usage_spawn_cutoff` handler (priority 10, `R-USAGE-SPAWN-CUTOFF`), on by default for every host. Once either usage window (5-hour or 7-day) reaches 97%, a main-thread `Agent`/`Task`, `Workflow` or `Bash` with `run_in_background` is denied. The deny names the window, its percentage and the threshold, and tells the session to wind up: harvest running sub-agents, commit and push, journal. Foreground commands and running sub-agents carry on. The status line shows `🧵 no spawns 7d 98%` while it is active. This was the owner's decision on #104.
- **When it does not fire.** Under the owner's `usage-pause clear` override (running to the limit is allowed); for a window whose host `usage_ceiling` is at or below the cutoff (the pause owns it); on a usage reading older than 15 minutes, expired or missing; on any read error (it fails open).
- **Nothing to do.** To change it, set the new top-level `usage_spawn_cutoff` block (`enabled`, and per window `five_hour` and `seven_day`, or `threshold_percent` for both), or a `usage_spawn_cutoff` block under a `hosts:` entry for one host. See the `config-changes` entry.
