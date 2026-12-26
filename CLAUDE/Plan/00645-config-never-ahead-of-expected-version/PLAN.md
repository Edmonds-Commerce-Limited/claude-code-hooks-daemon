# Plan 00645: config never ahead of expected version

**Status**: In Progress
**Created**: 2026-12-03
**Owner**: dev
**Priority**: High
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Niggle N798
([ledger](../00474-niggles-ledger-seventeen/NIGGLES.md)): a committed
`.claude/hooks-daemon.yaml` carried `branches.home` and `branches.home_commit`
(new in v3.74.0) while `daemon.expected_version` pinned an older release. The
pinned daemon refused its own config on restart (`Unknown field`). The daemon
was down, Bash was denied (fail-closed), and the seat went silent. The owner's
ruling is that config must never get ahead of the expected version, and that
if it can, it is a serious daemon bug.

Today nothing judges a config change against the pin. The writers (upgrade
merge, daemon advisories, migration suggestions, skills, hand edits) all work
to the RUNNING release. The upgrade records the pin only at the end, and
non-fatally. A branch install leaves the pin unchanged. This plan adds one
check, "is this config valid for the pinned release", and applies it at commit
time, at every writer, at session start and in `diagnose`. The authority is a
per-release config-surface snapshot generated from each release's own models.
The full investigation, with file:line evidence, is [DESIGN.md](DESIGN.md).

## Goals

- A commit that would leave the config using a field the pinned release does
  not know is denied, naming each field and the two fixes.
- No daemon advisory, migration suggestion or upgrade step leaves the config
  ahead of the pin.
- A config already ahead is reported at session start and by `diagnose`, with
  a read-only `config-pin-check` listing what to remove or which upgrade fixes
  it.

## Non-Goals

- Making an older daemon tolerate or ignore unknown fields. A daemon that
  starts on config it cannot read could drop a safety setting.
- Rewriting a config automatically.
- Moving the gitignored clone to the pin after a pull (Plan 00559), or the
  provision path (PR 318, release note 134).

## Tasks

One PR per task. Each task is test-first: write the failing test, then the
code.

### Phase 1: Config surface

- [x] ✅ **Task 1.1**: `config/surface.py`: walk `Config` and emit a
  deterministic surface. Each node is closed or open with its field names, and
  each `Literal`/enum field has its value set. Handle every `extra="allow"`
  node (see DESIGN.md). Include handler option schemas
  where a handler declares one. Tests: `branches` closed with `home`;
  top-level open; ordering stable. Shipped: no handler declares an option
  schema today, so `options` is recorded as an open map. Eight open nodes are
  reachable; `EventHandlersConfig` is not (each `handlers.<event>` field is a
  plain dict, recorded as a map of closed `HandlerConfig` blocks with the tag
  filters reserved). After review: before-validator coercions are recorded as
  widening markers (`case_insensitive`, `nullable`, `accepts_non_mapping`,
  reasoned `exclude_paths` entries), each listed in `REVIEWED_COERCIONS`;
  Literal values keep their type; keys are the YAML alias; unions are sorted.
- [x] ✅ **Task 1.1b**: Add each event's known handler names to the surface,
  from the handler registry (not the models). Needed by Task 2.1: an unknown
  handler name passes the models and is reported by `ConfigValidator`, which
  puts the pinned daemon in degraded mode (confirmed below). Shipped:
  `release_handler_names()` and `build_surface(..., handler_names=)`
  (`handler_names` per event, `unknown_keys: degraded` on `handlers`).
- [x] ✅ **Task 1.2**: Ship surfaces in the package
  (`config_surfaces/vX.Y.Z.json`). Add a test that `HEAD`'s surface equals the
  file for the current version, and add the step to the `/release` skill and
  RELEASING.md. Shrink the file first: today's surface is about 88 KB because
  the `HandlerConfig` block is repeated under every event; record it once and
  refer to it. Shipped: this tree's surface is `config_surfaces/current.json`
  (the release step, RELEASING.md Step 3, copies it to `vX.Y.Z.json` with
  `scripts/release/write_config_surface.py --release`; the `/release` skill
  delegates every step to RELEASING.md). Format 4: `HandlerConfig` is one
  `definitions` entry (kind `def`), the retired handler names are one
  `retired_handler_names` list on `handlers`, and the JSON is indented by one
  space: 62 KB, from 123 KB once handler names were added.
- [x] ✅ **Task 1.3**: Backfill script: build each released tag's surface in a
  throwaway worktree from that tag's own models. A tag that cannot import gets
  no file. Walk a release older than the handler tag filters with
  `build_surface(..., handler_tag_filter_keys=())`, so the surface does not
  reserve `enable_tags`/`disable_tags` for a release that never accepted them.
  Commit the generated files. The three unverified items were
  confirmed during Task 1.1; see "Confirmed against v3.73.1" below. Shipped:
  `scripts/release/backfill_config_surfaces.py` (`git archive` of the tag's
  `src/`, this tree's `surface.py` copied in, `--emit` run against it; models
  are named, not imported, and `coercing_validators()` refuses a tag with an
  unreviewed coercion). All fifteen tags v3.68.0 to v3.78.0 built; v3.73.2
  lacks `branches.home`, v3.74.0 has it.
- [x] ✅ **Task 1.4**: Manifest cross-check test: each manifest `added` key is
  absent at V-1 and present at V. Enforced from this release on, reported for
  older releases. Shipped: `config/surface_keys.py` `key_status(surface, key)`
  (KNOWN, IGNORED, OPAQUE, DEGRADED, UNKNOWN; reads the manifests' `[]`,
  `<placeholder>` and quoted segments) and
  `tests/integration/test_config_changes_manifest_surfaces.py`. Staged
  manifests and releases after v3.78.0 are enforced; the four older
  disagreements are recorded exactly (one real: `workflow_linter_advisor`
  first shipped in v3.77.0, its manifest says v3.76.0). A key under a
  handler's `options` is OPAQUE and skipped.

### Phase 2: The check and the gate

- [x] ✅ **Task 2.1**: `config/pin_check.py` `check_against_pin(config, pin)`.
  It reports FATAL (unknown under a closed node, or a value outside a pinned
  value set), IGNORED (new key under an open node) or UNJUDGEABLE (no surface
  for the pin). An unknown handler name is a fourth outcome, DEGRADED (the
  pinned daemon starts in degraded mode), which needs Task 1.1b. The check must
  honour every widening marker in the surface (`nullable`, `case_insensitive`,
  `accepts_non_mapping`, union options), so `scope: main` or a reasoned
  `exclude_paths` entry is never reported FATAL; `test_surface.py`'s
  `_admits` is the reference reading. Tests use the N798 shape:
  `branches.home` at v3.73.1 is FATAL. Shipped: `check_against_pin(config, pin, surfaces_dir=)` returns a `PinCheckResult` (`judgeable`, `findings`,
  `fatal`/`degraded`/`ignored`); `check_against_surface` judges one surface.
  Value types are not judged (pydantic's lax mode accepts `"7"` for an int);
  a union takes the option that fits the value's container kind with fewest
  findings. A malformed pin raises `ValueError`.
- [x] ✅ **Task 2.2**: `expected_version_commit_gate` (PreToolUse,
  `git commit`). It reuses `recorded_config_source`
  (`guard_config_commit_gate.py:83`) and takes the pin and the fields from the
  same staged blob. FATAL denies. IGNORED and UNJUDGEABLE allow with an
  advisory. It is inert with no pin. It stands down on unreadable YAML. Add a
  rule ID, `explain-rule` text, acceptance tests and a config-changes entry.
  Shipped: `R-CONFIG-AHEAD-OF-PIN`. It reads what the commit records through
  `commit_facts` and `simulated_staging` (as `remote_docs_commit_gate` does)
  instead of `recorded_config_source`, which does not see a `git add` in the
  same command. DEGRADED allows with an advisory. A FATAL key the config had
  before the commit is mentioned, not denied, so that a config already ahead
  can be corrected in steps.

### Phase 3: Writers

- [x] ✅ **Task 3.1**: Pin-aware advisories. `claude_md_injector` and
  `branch_sweep` (the `branches.home` advice), `check-config-migrations` and
  the post-upgrade autorun check each key they suggest against the pin. They
  say "upgrade to vX.Y.Z first" where the pin does not know it. Shipped:
  `config/pin_advice.py` `upgrade_first(pin, key, since=)`, used by the
  migration advice (both texts and the JSON form, which the post-upgrade
  report reads) and by the injector's notice, which `branch_sweep` carries.
- [x] ✅ **Task 3.2**: Upgrade. Recording the pin becomes FATAL (rollback)
  when the merged config is ahead of the pin left on disk
  (`upgrade_version.sh:1251`, `:1862`) and likewise in `install_version.sh:651`
  (also a `print_warning` today). A branch install refuses to leave config
  ahead of its unchanged pin, and says why. Shipped:
  `record_expected_version_or_refuse` in `scripts/install/expected_version.sh`,
  on exit code 3 of `install/expected_version.py`. An upgrade through
  `upgrade.sh` has no snapshot to roll back to, so there
  `stop_if_the_pin_would_stay_behind` asks the same question before anything is
  built and puts the checkout back; the other path rolls back. A branch install is TOLD,
  not refused: the merge brings the branch's new default keys in, so a refusal
  would stop every branch install once the branch models a new key. The commit
  gate still keeps such a config out of the history.

### Phase 4: Configs already ahead, and release

- [x] ✅ **Task 4.1**: Add the read-only `hooks-daemon config-pin-check`, a
  `version_check` session-start line, and a `diagnose` line for a working-tree
  config ahead of its pin. When `start` fails on an unknown field that the pin
  does not know, its error names that cause and the recovery. Shipped, with
  the line in `hooks-daemon check` instead of `diagnose`: `diagnose` runs
  without a venv, in shell, and cannot read a config surface. The wording is
  `config/pin_report.py`, shared with the commit gate.
- [x] ✅ **Task 4.2**: Pending-release holding area: a release note in
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the gate, the recovery for
  configs already ahead) and the `config-changes` entry for the new handler.
  Update `docs/guides/TROUBLESHOOTING.md`.

## Confirmed against v3.73.1

The release's `src/` was extracted with `git archive v3.73.1` and its own
`Config.model_validate` and `ConfigValidator.validate` were run (the start path:
`daemon/cli.py:411-412`, then `daemon/controller.py:984`).

- **`branches.home` at a v3.73.x pin:** rejected. `branches.home` and
  `branches.home_commit` both fail as `extra_forbidden`, so the daemon does not
  start. Neither key exists in v3.73.2's models; both appear in v3.74.0.
- **Unknown handler name under `handlers.<event>`:** accepted by the models.
  `ConfigValidator` then reports `Unknown handler '<name>'`, and the
  controller puts the daemon in DEGRADED mode (`controller.py:985-994`); it
  does not refuse to start. An unknown field inside a known handler is
  rejected (`extra_forbidden`).
- **`src/claude_code_hooks_daemon/schemas/`:** absent at v3.73.1. It first
  ships in v3.75.0 and holds three JSON schemas for CLI output
  (`session-state`, `session-state-watch`, `mode-history`). No release ships a
  config schema.
- Also seen: an unknown top-level block (`scratch`) passes both the models and
  `ConfigValidator` with no message.

## Owner Decisions

Both are ruled as proposed (coordinator ruling under owner overnight
instruction; owner may overrule; see the journal).

- **D1**: A pin with no surface (older than the backfill reaches, or newer
  than the running daemon) cannot be judged. The proposal is to allow the
  commit with a loud advisory, because denying would also block the upgrade
  that fixes it. The alternative is to deny.
- **D2**: Branch-install clients keep their old pin by design
  (`expected_version.py:186`). Under this plan, their commits that take config
  ahead are denied. The proposal is to keep the deny. The alternative is to
  exempt branch installs.

## Success Criteria

- [x] The N798 shape (`branches.home` staged with a v3.73.x pin) is denied at
  commit, with a test reproducing it.
- [x] Raising the pin and adding the field in one commit passes.
- [x] No daemon advisory or upgrade path leaves config ahead of the pin, with a
  test for each writer in Phase 3 (a branch install is told, see Task 3.2).
- [x] A config already ahead is named by session start, `check` and
  `config-pin-check`.
- [x] Every release-bound consequence (release note, config-changes entry for
  `expected_version_commit_gate`, the `/release` surface step) is in the
  pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/`.
- [x] N798's Status in the Plan 00474 ledger is updated to Fixed, with the
  delivering commits.

## Related plans

- [00559](../00559-daemon-clone-follows-expected-version-after-pull/PLAN.md):
  the same defect from the other side (clone behind the pin); cross-link only.
- [00065](../Completed/00065-version-aware-config-migration/PLAN.md):
  manifests and `check-config-migrations`, prior art.
- [00477](../Completed/00477-provision-a-fresh-clone/PLAN.md): the
  `.claude/HOOKS-DAEMON.md` header pin record.
- PR 318 / release note 134.

## Delivery & Milestones

- Plan and design written (this PR).
