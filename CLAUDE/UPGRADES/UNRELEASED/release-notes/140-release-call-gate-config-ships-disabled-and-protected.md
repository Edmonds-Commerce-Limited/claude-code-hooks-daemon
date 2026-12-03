# Callout: the release-call gate config ships disabled and in its own protected file

**Plan**: 00643
**Audience**: everyone

- **New, dormant config block `release_call`** (`enabled` false, `teams` empty, `window_seconds` 14400). It will gate a team's verified coordinator calling a minor or patch release. Nothing reads it yet, and no project needs to set it.
- **Read only from `.claude/release-call/release-call.yaml`**, never from `.claude/hooks-daemon.yaml`. A `release_call` key in the main config is a config error. Putting the block in its own file lets a project write-protect it without freezing the rest of its config.
- **`enabled: true` is refused, fail closed**, unless `.github/rulesets/release-tags.json` (the GitHub tag ruleset kept as code) and the marker `.claude/release-call/fail-open-states-closed` (Task 0.4) are both regular files, and at least one team is listed. The refusal names what is missing. A config file outside a `.claude/` directory is never enabled.
- **This repository write-protects the gate**: the block's file, the marker, the ruleset file and the gate's sources (including the planned `release_state_gate`, `release_outward_gate` and `utils/release_call.py`) are added to `write_protected_paths`, so only a human creates or changes them.
