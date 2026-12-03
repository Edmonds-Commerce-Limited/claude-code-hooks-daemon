# Plan 00645 design: config never ahead of expected version

The investigation behind [PLAN.md](PLAN.md), for niggle N798 in
[the Plan 00474 ledger](../00474-niggles-ledger-seventeen/NIGGLES.md). Line
numbers are from `main` at `3066b6aae` (package version 3.76.0).

## The failure

A client project pinned to an older release (`daemon.expected_version`)
committed `branches.home` and `branches.home_commit`, which first appear in the
v3.74.0 manifest (`CLAUDE/UPGRADES/config-changes/v3.74.0.yaml:9,16`). The
pinned daemon rejected both on restart. Nothing judged the change against the
pin. The owner ruled that config must never get ahead of the expected version.
If it can, that is a serious daemon bug.

## What exists today

### What `expected_version` is

- Model: `DaemonConfig.expected_version`, strictly `X.Y.Z`, optional
  (`src/claude_code_hooks_daemon/config/models.py:2065-2069`). It is separate
  from the top-level `version`, which is the config SCHEMA version (`:2052-2055`).
- Written only by `install/expected_version.py` `record_expected_version`
  (`:79`). Its CLI records the RUNNING daemon's `__version__` by default
  (`:176-180`). It does nothing on a branch install, and any existing key stays
  as it is (`:186-188`).
- Read back by `read_expected_version` (`:137-169`), by the session-start
  `version_check` drift notice (`handlers/session_start/version_check.py:452`),
  by `install/background_sync.py` and `daemon_sync_after_merge`, and in shell by
  `_resolve_expected_version` (`.claude/init.sh:3322`, called at `:3295`). The
  shell WRITER wrapper is `record_expected_version` in
  `scripts/install/expected_version.sh:20-29`, which calls the Python CLI.
- This repository (self-install) carries no pin: `.claude/hooks-daemon.yaml`
  has `self_install_mode: true` and no `expected_version`.

### How a field is "unknown"

- `HandlerConfig` (`models.py:92`), `BranchesConfig` and most sub-models use
  `extra="forbid"`. A key the model lacks fails `Config.model_validate`.
- These nodes use `extra="allow"` (the `model_config` line): `Config` (`:3629`),
  `HandlersConfig` (`:285`), `EventHandlersConfig` (`:187`), `PluginConfig`
  (`:580`), `PluginsConfig` (`:637`), `InputValidationConfig` (`:656`),
  `PayloadCaptureConfig` (`:1617`), `VerdictLogConfig` (`:1671`) and
  `DaemonConfig` (`:2063`). Every other node rejects unknown keys. So a whole
  NEW top-level block passes an older daemon, which then ignores it without
  saying so. The next release's `scratch` block (v3.77.0, not yet released:
  pyproject is 3.76.0 and it appears only in
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/v3.77.0.yaml`) will be such a
  case for pre-3.77 daemons. It is a declared field of `Config` today
  (`models.py:3648`). The tree is open in some places and closed in others, so
  "known to version V" must be recorded per node, and the Task 1.1 walker must
  handle all nine open nodes.
- The daemon CLI loads and validates at start (`daemon/cli.py:444-456`). The
  error text is `validation_ux.py:117` (`Unknown field '<name>' at: <loc>`).
  After PR 318 / release note 134, only `stop` and `status` tolerate an invalid
  config (`CLAUDE/UPGRADES/UNRELEASED/release-notes/134-*.md`). `start` refuses.
  `init.sh` then fails closed for PreToolUse. The only exceptions are its
  recovery allowlist (`.claude/init.sh:174`, `_RECOVERY_SUBCOMMANDS`) and N800.

### Is there a field-introduction record?

Yes, but it cannot be the authority:

- `CLAUDE/UPGRADES/config-changes/vX.Y.Z.yaml` (`SCHEMA.md`) lists
  `added`/`renamed`/`removed`/`changed` keys per release. It feeds
  `check-config-migrations` (`cli.py:5187`), an ADVISORY.
- It has gaps. There are 62 manifests (63 files with `SCHEMA.md`). Releases v3.0 to v3.18 have none, and many
  later minors (v3.20, v3.21, v3.23, v3.28, v3.30, ...) have none either.
  `SCHEMA.md:12-14` says a missing file is ambiguous. History was backfilled
  from the CHANGELOG (`SCHEMA.md:144`). Some entries are written per handler
  (`handlers.pre_tool_use.x`) and some per option, so the recorded detail is
  uneven.
- No machine-readable config schema appears to ship with a release. The only
  `schemas/` directory is `src/claude_code_hooks_daemon/schemas/`, whose three
  files (`session-state.json`, `session-state-watch.json`,
  `mode-history.json`) are session-state schemas. Its content is to be
  confirmed in Task 1.3 (see Not verified).

Decision: the authority is **the pinned release's own models**. The record
will be a generated "config surface" snapshot. The manifests serve only as a
cross-check.

### Who writes the config

| Writer                                                                                                 | Today                                                                                      | Gap                                                                                                                                                                                         |
| ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Upgrade (`scripts/upgrade_version.sh`, step 5 `config_preserve.sh` merge)                              | Merges the new default config in. Then records the pin at the very end (`:1251`, `:1862`). | Recording the pin is NON-FATAL (`print_warning`). A failure, or a branch install (`expected_version.py:186`), leaves new fields beside an old pin. A partial commit can also split the two. |
| Install (`install_version.sh`)                                                                         | Records the pin.                                                                           | Same non-fatal shape: `print_warning ... (non-fatal ...)` at `install_version.sh:651`.                                                                                                      |
| Daemon advisories (`core/claude_md_injector.py:973,995`, `handlers/session_start/branch_sweep.py:285`) | Tell the agent to SET `branches.home`, in the running daemon's words.                      | A running daemon newer than the pin advises keys the pin does not know. This is the likely N798 path.                                                                                       |
| `check-config-migrations` / post-upgrade autorun (Plan 00308), `configure` and `optimise` skills       | Suggest keys from the running release's manifests and models.                              | Same: they suggest against the running release, not the pin.                                                                                                                                |
| Hand edits                                                                                             | Nothing.                                                                                   | Nothing judges them until a restart.                                                                                                                                                        |

The daemon does not write `branches.home` itself. `expected_version.py` edits
lines and does not dump YAML. The Python config writer is `Config.to_yaml`
(`models.py:3909`, `yaml.safe_dump`, `exclude_unset`) and `Config.save`
(`:3932`). Other `yaml.safe_dump` sites in `src/` write other documents:
`handlers/session_start/monorepo_detector.py:177`,
`install/worktree_seed_report.py:277` and `remote_docs/capture.py:210`. A grep
of `src/` finds no caller of `save` or `to_yaml` outside `models.py`, so
nothing writes the project config from Python except `expected_version.py`
(lines) and, in shell, the upgrade merge. If a caller of `Config.save` appears,
Phase 3 must cover it. In practice "the daemon writes a field its pin does not
know" means "the daemon TELLS an agent to write one".

### Commit-time gates

There are several PreToolUse `git commit` gates: `plan_qa_commit_gate`,
`docs_qa_commit_gate`, `staged_lint_gate`, `conflict_marker_commit_gate`,
`remote_docs_commit_gate` and `guard_config_commit_gate`. The last one already
reads the staged `.claude/hooks-daemon.yaml`, through `recorded_config_source`
(`handlers/pre_tool_use/guard_config_commit_gate.py:83`). It handles
`commit -a`, pathspecs (`:142-180`), and `HEAD:`/index refs (`:68-69`). It
reports and never denies (`:9-22`). The new gate reuses its staged-config
reader. It does not extend that handler, because the two make different
decisions (advise vs deny).

## Design

### Data source: the config surface snapshot

`config/surface.py` walks `Config` recursively and emits one JSON document per
release. Each model node is either `closed` (`extra="forbid"`, with its field
names) or `open` (`extra="allow"`, with the field names it does model). Each
`Literal`/`StrEnum` field records its allowed values. The output is
deterministic (sorted keys).

- Shipped inside the package at
  `src/claude_code_hooks_daemon/config_surfaces/vX.Y.Z.json`, ONE FILE PER
  RELEASE, all of them. A newer daemon therefore carries the surface of every
  older release. That matters because the N798 hazard is exactly "running
  daemon newer than the pin".
- The current version's file is regenerated and checked by a test (the
  surface of `HEAD` must equal the file for `__version__` once that version is
  released; before release it goes under `UNRELEASED` the same way the
  manifests do). The `/release` skill writes it.
- Backfill: a one-off script builds each historical tag's surface in a
  throwaway worktree, using that tag's own models. A tag whose models cannot be
  imported gets NO file, never a guessed one. The minimum supported pin is the
  earliest tag with a surface. Pins older than that are reported as
  "cannot judge" (below).

The manifests stay as they are. One test cross-checks them: every `added` key
in manifest V must be absent from the surface of V-1 and present in V. It is
advisory for old releases and enforced from this plan on.

### The check

`config/pin_check.py`: `check_against_pin(config_dict, pin) -> PinFindings`.
It reports each path the config sets that the pin's surface marks unknown under
a closed node (FATAL, since the pinned daemon will not start). It reports a
value outside a pinned `Literal` set (FATAL). It reports a new key under an
open node (IGNORED: the pinned daemon starts but does not apply it, so it is
reported as "has no effect at the pin"). One function serves every surface
below.

### Surfaces

1. **Commit gate** `expected_version_commit_gate` (PreToolUse, `git commit`):
   reads the staged config. The pin and the fields come from the SAME staged
   blob, so a commit that raises the pin and adds the field together passes.
   - FATAL finding: **deny**, naming each path, the pin, and the two fixes:
     remove the key, or upgrade (which moves the pin).
   - IGNORED finding: allow, with an advisory.
   - No pin (self-install, or before Plan 00477): inert.
   - A pin with no surface (older than the backfill, or NEWER than the running
     daemon): allow, with a loud advisory that the pin cannot be judged here.
     Fail-open is acceptable for exactly this case: the gate is a correctness
     check on config, not a safety setting, and denying every commit would
     block the upgrade that fixes the problem. This is owner decision D1.
2. **Writer guard.** Every daemon advisory that names a config key to set
   first checks that key against the pin. Where the pin does not know it, the
   advisory says "upgrade to vX.Y.Z first" instead of "set the key".
   `record_expected_version` failure becomes FATAL in the upgrade
   (`upgrade_version.sh:1251`, `:1862`) and the install
   (`install_version.sh:651`) when the merged config fails `check_against_pin` for the old pin.
   On a branch install the upgrade refuses to leave config ahead of the
   unchanged pin, and names that.
3. **Session-start and `diagnose`/`doctor` line.** `version_check` adds one
   line when the WORKING-TREE config is ahead of the pin. The same line appears
   in `hooks-daemon diagnose`. This covers configs already ahead and edits not
   yet committed.
4. **Start-path message.** When `start` fails on `Unknown field`, and the
   field is known to the running CLI's surface set but not to the pin, the
   message says so and names the recovery. It does not tolerate the field: a
   daemon that starts with config it cannot read could drop a safety setting.

### Migration for configs already ahead

No automatic rewrite. The session-start/diagnose line and the release note
tell the owner of an affected project to do one of two things: remove the
listed keys, or upgrade so the pin moves to a release that knows them.
`hooks-daemon config-pin-check` prints the list (read-only).

### Failure behaviour

- The commit gate denies only FATAL findings, which are a proven
  will-not-start. Everything else advises.
- Nothing in this plan makes a daemon start on, or silently drop, a config key
  it cannot model. "Never fail open for a safety setting" holds in both
  directions.
- An unreadable or invalid staged YAML: the gate stands down with an advisory.
  `staged_lint_gate` and the start path already own that error.

## Risks

- **The backfill cost and coverage.** Importing old models may need old
  dependencies. Tags that cannot be built get no surface, so very old pins are
  unjudged.
- **Surface drift.** A release that forgets its surface would leave the gate
  blind for that pin. Mitigation: a release-gate test plus the "pin has no
  surface" advisory.
- **Open nodes.** Handler options are validated per handler, not by
  `HandlerConfig`'s `options` shape. The walker must capture each handler's
  option schema where one exists, or record the node as open. Recording it as
  open under-reports, and never over-denies.
- **Self-install / daemon development.** This repository has no pin, so the
  gate is inert here. A client on a branch install keeps its old pin
  (`expected_version.py:186`) and WILL be denied when a commit takes config
  ahead. That is intended, but it is a behaviour change for dogfood clients
  (owner decision D2).

## Not verified

- The exact N798 write path. The likeliest is an advisory from a running
  daemon newer than the pin, but the client's history was not available.
- To confirm against a real old tag in Task 1 (test): whether an older daemon
  rejects an UNKNOWN HANDLER NAME under `handlers.<event>`. Static read only:
  `EventHandlersConfig` is `extra="allow"` (`:187`) and `HandlerConfig` is
  forbid (`:92`), so an unknown name is accepted as an extra, while an unknown
  field inside a known handler is rejected. The registry may refuse later.
- To confirm against a real old tag in Task 1 (test): that a daemon pinned at
  v3.73.x rejects `branches.home` with `Unknown field`. Consistent with
  `BranchesConfig` being forbid, but no old tag was run.
- To confirm in Task 1 (test): the content of
  `src/claude_code_hooks_daemon/schemas/`. Only the file names were listed.
- Whether every historical tag's models import cleanly for the backfill.
- Whether the top-level `extra="allow"` acceptance of a new block is followed
  by a later check elsewhere that rejects it (only `Config.model_validate` was
  read).
- The `hooks-daemon-plan-dedupe-scout` agent was NOT dispatched: the planning
  session had no Task tool. Deduplication was done by `find-plan`
  (`expected_version`, `config`, `provision`, `pinned`) and a grep of live
  PLAN.md files. Plan 00559 (clone follows the pin after a pull) and PR 318
  (provision judges config by the TARGET release) are adjacent, and neither
  covers commit time or writers.

## Related plans

- [Plan 00559](../00559-daemon-clone-follows-expected-version-after-pull/PLAN.md):
  the same defect from the opposite side (a clone BEHIND the pin). Cross-linked,
  not merged.
- [Plan 00065](../Completed/00065-version-aware-config-migration/PLAN.md):
  manifests and `check-config-migrations`, prior art for the cross-check.
- [Plan 00477](../Completed/00477-provision-a-fresh-clone/PLAN.md): the
  `.claude/HOOKS-DAEMON.md` header pin record and `expected_version`
  provisioning.
- PR 318 / release note 134 (`stop` and `status` tolerate a newer config).
