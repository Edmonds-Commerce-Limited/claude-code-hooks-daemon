# Plan 00648 Task 2.1: lazy handler loading (BASELINE row 2) analysis

Decision: row 2 is deferred. Row 3 (command-only imports) shipped alone; results are in `lazy-load-results.md`.

## Why it is not a safe import-move

`HandlerRegistry.discover()` walks every module under `claude_code_hooks_daemon.handlers` with `pkgutil.walk_packages` and imports each, so the registry learns handler names, event types, priorities and option schemas from the classes themselves. The result is shared through `_DISCOVERY_CACHE`. Eight callers need the full set, not an enabled subset:

- `config/models.py` (validating unknown handler names and option schemas against what exists),
- `daemon/controller.py` (building the front controller),
- `daemon/cli.py` at three sites (`handlers` listing, `explain-handler`, playbook generation),
- `rule_explain/lookup.py` (rule and handler explanation),
- `utils/session_action_items.py`,
- the CLAUDE.md guidance generation, which describes every handler.

What the controller needs is smaller (enabled handlers, per event), but it learns which handlers are enabled by matching config keys against discovered classes. Skipping a module therefore needs the config key to map to a module path without importing it.

## What it would take

1. A static manifest (generated at build time and checked by a test) mapping each handler config key to its module path, event type and class name, so config validation and the `handlers` and `explain-handler` listings need no import.
2. Registry changes so the controller imports only modules whose key is enabled, per event, and the full-discovery path stays for the listing and explanation commands.
3. A parity test proving the manifest equals what full discovery finds, and that the loaded set for a given config decides identically on a replay of recorded events.
4. Handling for project handlers and plugin handlers, which are not in the manifest.

The expected gain is the 10-20 MB estimated in BASELINE, but only for projects that disable many handlers, and the daemon's idle RSS is then still dominated by the 100 MB floor. The manifest is a second source of truth for handler metadata, which the project's single-source rule argues against unless it is generated. This is a feature-sized change with its own plan, not part of an import move.
