## 10:32 · handoff · — — after Task 1.3

Done on branch agent-a26681de62e09a02d-488308fe (linear on origin/agent-a9f30ab33cb31eef6-f48485f4, not pushed):

- 370dee809 + d2a4dca9d: PR 594 review: `release_surface()` degrades to the models-only surface through log_and_continue when the registry fails (the None return tripped the error-hiding audit). Release note 147 opened (`147-config-surface-per-release.md`); extend it as later tasks land.
- 2fefeb860 Task 1.2: `config_surfaces/current.json`, `scripts/release/write_config_surface.py`, RELEASING.md Step 3, surface format 4 (`def` kind + `definitions`, `resolve_shape`, `retired_handler_names`).
- 28d58c87c Task 1.3: `scripts/release/backfill_config_surfaces.py`, 15 files v3.68.0 to v3.78.0.

Left: 1.4, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, completion checklist.

Notes for the next agent:

- 2.1 reads a surface: use `resolve_shape(shape, surface["definitions"])` for kind `def`; a handler name is known when it is in the event's `handler_names` or the `handlers` node's `retired_handler_names`. Reference reading: `_admits` in tests/unit/config/test_surface.py. Load surfaces from `SURFACES_DIR / surface_file_name(pin)`.
- Edit/Write tool calls take 20-30 s each under host load and the REPL watchdog kills a script at 20 s per call: compose a whole file and `write()` it once, one write per script where possible.
- Bare pyright over the project times out; run `venv/bin/pyright --pythonpath <venv python> <files>` on the touched files.
- `git branch -r --format=...` is refused by the worktree guard; use plain `git branch -r`.
- Release notes on open branches reach 146 (147 is this plan's).
