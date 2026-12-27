# Configuration Guide

This guide covers everything you need to know about configuring the Claude Code Hooks Daemon.

---

## Config File Location

The daemon looks for its configuration file at:

```
<project-root>/.claude/hooks-daemon.yaml
```

It also accepts `.yml` as an extension. The daemon finds the config by searching upward from the current directory for a `.claude/` folder containing `hooks-daemon.yaml`.

You can also use JSON format (`hooks-daemon.json`), but YAML is recommended for readability.

### Generating a Config File

If you do not have a config file yet, use the `init-config` command:

```bash
# Generate a full config with all handlers listed
.claude/hooks-daemon/bin/hooks-daemon init-config --mode full > .claude/hooks-daemon.yaml

# Generate a minimal config with just the structure
.claude/hooks-daemon/bin/hooks-daemon init-config --mode minimal > .claude/hooks-daemon.yaml
```

---

## Config Structure Overview

A complete config file has three top-level sections:

```yaml
version: "2.0"          # Config format version

daemon:                  # Daemon process settings
  # ...

handlers:                # Handler configuration by event type
  pre_tool_use:          # Handlers that run before tool execution
    # ...
  post_tool_use:         # Handlers that run after tool execution
    # ...
  session_start:         # Handlers that run at session start
    # ...
  # ... more event types

plugins:                 # Daemon plugins: custom handler modules (not Claude Code plugins)
  # ...

projects:                # Monorepo sub-tree declarations (optional)
  # ...
```

---

## Daemon Settings

The `daemon` section controls the background process itself.

```yaml
daemon:
  idle_timeout_seconds: 600    # Shut down after N seconds of inactivity (default: 600)
  log_level: INFO              # Logging verbosity: DEBUG, INFO, WARNING, ERROR
  strict_mode: false           # Fail-fast on all errors (useful for development)

  # Input validation (recommended)
  input_validation:
    enabled: true              # Validate incoming hook event data
    strict_mode: false         # true = fail-closed (deny on bad data), false = fail-open (allow)
    log_validation_errors: true
```

### Setting Details

| Setting                        | Default | Description                                                                                                                                                                                                                                                                                                                                       |
| ------------------------------ | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `idle_timeout_seconds`         | `600`   | Daemon shuts down after this many seconds without a hook call. It restarts automatically on the next call (lazy startup).                                                                                                                                                                                                                         |
| `memory.rss_ceiling_mib`       | `768`   | Resident memory in MiB past which the daemon recycles itself: it finishes in-flight requests, exits cleanly, and the next hook call starts a fresh daemon. `0` disables it; any other value must be at least `256`. A daemon already over it at its first check logs an ERROR and keeps serving. `status` shows the ceiling and the last recycle. |
| `log_level`                    | `INFO`  | Controls how much detail appears in daemon logs. Use `DEBUG` when troubleshooting handler behaviour.                                                                                                                                                                                                                                              |
| `strict_mode`                  | `false` | When `true`, a handler that raises denies the call instead of being skipped. A `SAFETY`+`BLOCKING` handler denies on its own raise either way — see [Strict Mode](#strict-mode) below. Recommended for development/testing.                                                                                                                       |
| `self_install_mode`            | `false` | Used when the daemon runs from the project root instead of `.claude/hooks-daemon/`. Only needed for daemon development.                                                                                                                                                                                                                           |
| `input_validation.enabled`     | `true`  | Validates hook event data before processing. Catches malformed events early.                                                                                                                                                                                                                                                                      |
| `input_validation.strict_mode` | `false` | When `true`, invalid events are denied; `daemon.strict_mode: true` does so too, whatever this key says. When both are `false`, invalid events are allowed through with a warning logged.                                                                                                                                                          |
| `omit_permission_surface`      | `false` | When `true`, the daemon registers no `PermissionRequest` hook and writes no `permissions.deny` rules — see [Omitting the permission surface](#omitting-the-permission-surface) below.                                                                                                                                                             |
| `chain.deadline_seconds`       | `20`    | Per-event chain deadline in seconds, well under the client's own 30s socket timeout — see [Chain Deadline](#chain-deadline) below.                                                                                                                                                                                                                |
| `chain.max_inflight`           | `16`    | How many handler chains run at once, across every session the daemon serves — see [Dispatch Capacity](#dispatch-capacity) below.                                                                                                                                                                                                                  |
| `chain.slot_wait_seconds`      | `2`     | Seconds a chain waits for a free slot before it is refused, spent from its own deadline — see [Dispatch Capacity](#dispatch-capacity) below.                                                                                                                                                                                                      |

### Omitting the permission surface

Claude Code keeps its critical-path removal prompt (the `rm` prompt) on even under
`CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS=1` when a `PermissionRequest` hook of any
matcher is registered or a deny rule targets Bash, Edit or Read. The daemon ships both. See the
vendored page
[permission-modes](../../remote-docs/code.claude.com/docs/en/permission-modes.md), section "Why the
critical-path removal prompt stays on".

```yaml
daemon:
  omit_permission_surface: true
```

With it on, the daemon registers no `PermissionRequest` hook and writes no `permissions.deny`
rules. Entries it wrote earlier are removed on the next settings merge or reconcile; your own rules
and hooks are never touched.

**Warning: this lowers defence in depth for sessions that are NOT in bypass mode.** Those sessions
lose the deny rules and the hook, and rely on the PreToolUse handlers alone. The daemon itself
never returns `ask`.

`hooks-daemon permission-surface` prints the omitted entries as JSON for a user-level
`settings.json`. It writes nothing; the notice goes to stderr.

Switching the option off again restores the hook and appends any missing daemon deny rules to your
`permissions.deny`, keeping your own rules.

---

## ccy Container Workflow

The `ccy` section configures the ccy (claude-yolo) container workflow. It
currently holds a single flag that governs auto-deploy **and arming** of the
standalone PTY supervisor (`claude-supervise.py`) — the process that watches the
daemon-written context sidecar and, when context goes RED while the session is
idle, injects a real `/compact` and auto-resumes with `continue`.

```yaml
ccy:
  deploy_supervisor: true   # true | false | (absent)
```

| Value      | Behaviour                                                                                                                                                                                       |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `true`     | On install/upgrade, deploy/refresh `claude-supervise.py` into the project's `.claude/ccy/` **and arm it** — but only when a `.claude/ccy/` directory already exists (i.e. it is a ccy project). |
| `false`    | Never deploy or arm (explicit opt-out).                                                                                                                                                         |
| _(absent)_ | Deploy **and arm** anyway when a `.claude/ccy/` directory exists, and recommend setting the flag `true`. Distinguished from an explicit `false`.                                                |

Projects that do not use the ccy container workflow (no `.claude/ccy/`
directory) are unaffected — the deploy is a no-op.

**Arming** means writing an armed `CCY_CLAUDE_WRAPPER` export into
`.claude/ccy/ccy.env`. The ccy launcher sources that file and prepends
`$CCY_CLAUDE_WRAPPER` to `claude`, so without it the deployed script is inert (it
never wraps the session). The generated line is self-locating — it resolves the
supervisor path from `ccy.env`'s own directory at source time, so one line works
for both the podman `/workspace` mount and an arbitrary LXC project dir. Arming
is idempotent and respects the user: an existing `CCY_CLAUDE_WRAPPER` in
`ccy.env` (set OR commented out to disable) is left untouched.

---

## Worktree Workflow

The top-level `worktree:` block holds policy for the git-worktree parent/child
workflow (Plan 00367).

```yaml
worktree:
  merge_to_main_requires_human_approval: false   # default false
```

| Value   | Behaviour                                                                                                                         |
| ------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `false` | (default) The parent-to-main merge happens once verification passes; no daemon gate.                                              |
| `true`  | A `git merge`/`gh pr merge` run in the MAIN checkout on its default branch is denied until a human runs `approve-merge <branch>`. |

A merge run inside a linked worktree (child into parent) is never gated
either way. Handler details, the deny reason and the human's approval route
are in [`merge_to_main_approval`](HANDLER_REFERENCE.md#merge_to_main_approval).

---

## Hosts (per-host settings)

The top-level `hosts:` block holds settings that differ by machine or session
role (Plan 00479). Each key is a label. An entry applies to a session when its
`pattern` (a case-sensitive `fnmatch` glob: `*`, `?`, `[...]`) matches the
session's effective hostname; with no `pattern`, the label itself is the exact
hostname. The effective hostname is the first non-empty of
`HOOKS_DAEMON_HOSTNAME`, `CCY_HOST_HOSTNAME`, then the system hostname.

```yaml
hosts:
  sdlc-runner:                  # a label
    pattern: "cchd-sdlc-*"      # optional glob; omitted = the label is the hostname
    usage_ceiling:
      max_used_percent: 80      # 0 < x <= 100, applies to both windows
      five_hour: 85             # optional override for the 5-hour window
      seven_day: 70             # optional override for the 7-day window
  dev-laptop:
    usage_ceiling:
      max_used_percent: 95
```

| Key                                   | Meaning                                                                           |
| ------------------------------------- | --------------------------------------------------------------------------------- |
| `pattern`                             | Optional glob against the effective hostname. A blank value is an error.          |
| `usage_ceiling.max_used_percent`      | Used-percent limit for both windows, greater than 0 and at most 100.              |
| `usage_ceiling.five_hour`/`seven_day` | Per-window limit that overrides `max_used_percent`. At least one limit is needed. |

When several entries match, the lowest limit wins per window. No matching
entry, or no ceiling on the matches, means no ceiling. Unknown keys are
rejected at config load. The resolver is
`utils.host_usage_ceiling.resolve_host_usage_ceiling`.

### What a ceiling does: the usage pause

A session whose host has a ceiling PAUSES when a live usage window reaches it;
it does not end. Three handlers (`usage_pause_gate`, `usage_pause_tool_gate`,
`usage_pause_stop_gate`) run it, inert unless a ceiling is set:

- The prompt that trips the ceiling carries a directive to delete every cron
  and create ONE recurring resume cron on the schedule `*/10 * * * *`, then
  stop. The schedule names no clock time, so no host time zone can misplace it;
  a tick before the resume time (the window's reset plus two minutes) costs the
  model no turn: it reads the daemon's usage snapshot, lifts the pause when a
  fresh reading (seen within 15 minutes) is under the ceiling (for example after
  the session moved to another account), re-bases the recorded resume time when
  a fresh reading is still over on a different window, and is otherwise dropped.
  This trusts the same host-wide snapshot a held prompt already does. The directive also winds up subagents: start no new ones, let
  running ones finish.
- While paused, other prompts are dropped before the model, every main-thread
  tool but `CronList`/`CronDelete`/`CronCreate`/`ToolSearch`/`SendMessage`/
  `TaskStop` is denied (a new subagent included, and the turn is halted), and a
  stop is accepted only once exactly the resume cron remains. A session that
  never submits a prompt is paused by its next tool call (refused without a
  halt, carrying the directive) or its next Stop. A subagent over the ceiling
  starts the pause, but a subagent's own calls are never denied: running ones
  finish.
- The owner is never locked out: each held prompt re-checks the ceiling, so a
  pause that no longer applies lifts. `bin/hooks-daemon usage-pause clear`, run
  in a terminal (whether a `!`-prefixed command passes through the hooks is
  unverified), removes the pause and records an override until the latest reset
  among the windows over the ceiling (at most 8 days): no pause is started for
  that session meanwhile, even with usage still over, but never past the
  backstop (below): a window at 95% pauses the session whatever the override
  says. While it is in force and
  a window is over its ceiling, every prompt carries a line naming the window,
  its percentage, the ceiling and the override's end time (UTC), so the session
  knows the ceiling is suppressed. An override marker that cannot be read still
  counts, with an unknown end, and is reported on every prompt.
  `usage-pause status` shows the state. A pause record is honoured for at most
  8 days.
- The resume cron's prompt starts `[tick:usage-resume]`. When it fires, usage is
  re-read: under the ceiling the pause lifts and the declared crons are
  re-created; still over it, the next resume cron is scheduled. Under an
  override the lift also carries the suppression notice and does not claim
  usage is under the ceiling.
- A `/compact` prompt is never held, so a paused session can still compact
  (the compaction before the limit and the supervisor's compact at a pause);
  nothing else about the pause changes.
- The status line's usage segment (`usage_indicator`) shows the ceiling a host
  runs under as `⛔ 80%` (`⛔ 5h 80% 7d 95%` when the windows differ), and
  `⏸ usage HH:MM` (local resume time) while paused, and `override until HH:MM`
  (local time) while the owner's override is in force: red when a window is over
  its ceiling, yellow otherwise. An override marker that cannot be read shows
  `override (end unknown)` in red.

No ceiling, an unknown hostname or missing, stale or API-key-only usage data
never pauses a session; a debug log line says which.
The pause record is `<session>.usage-paused` in the context sidecar directory,
which the ccy supervisor also reads
([CcySupervisor.md](../../CLAUDE/development/CcySupervisor.md)).

### Above the override: the backstop

The owner's `usage-pause clear` override suppresses the pause, but not past the
usage backstop (Plan 00479 Task 6.2): once either window reaches it, 95% by
default, the session is paused even while the override is in force, on every
host with or without a ceiling. Below it the override works as before; with no
override the host's own ceiling decides. An override marker that cannot be read
counts as an override and does not suppress the backstop either. The backstop applies only
above a host's ceiling (per window, the higher of the two): a ceiling of 98
with a backstop of 95 runs to 98 with or without an override, and config load
warns that the backstop is inert there.

```yaml
usage_backstop:                 # top level; on by default
  enabled: true
  five_hour: 95                 # 1 to 99; threshold_percent sets both
  seven_day: 95
```

### Below the pause: the spawn cutoff

A softer tier applies on every host, with or without a ceiling (Plan 00479
Task 7.1). Once either window reaches its spawn cutoff, 97% by default, the
`usage_spawn_cutoff` handler denies a main-thread `Agent`/`Task`, `Workflow`
or background `Bash` and tells the session to wind up; everything else, and
every running subagent, carries on. The status line adds `🧵 no spawns 7d 98%`.

```yaml
usage_spawn_cutoff:             # top level; on by default
  enabled: true
  five_hour: 97                 # 1 to 99; threshold_percent sets both
  seven_day: 97
hosts:
  dev-laptop:
    usage_spawn_cutoff:         # replaces the top-level block on this host
      enabled: false
```

The first matching `hosts:` entry that carries a block wins. The cutoff stands
down under the owner's `usage-pause clear` override, for a window whose ceiling
is at or below its cutoff (the pause owns it), and on a reading older than 15
minutes or missing. Options and behaviour:
[HANDLER_REFERENCE.md](HANDLER_REFERENCE.md#usage_spawn_cutoff).

---

## Projects (monorepo boundaries)

The top-level `projects:` block declares a monorepo's sub-trees so
workspace-aware handlers (e.g. `npm_command`, `lint_on_edit`,
`tdd_enforcement`) resolve config, linters and test dirs against the right
project instead of the repo root. Full design and rationale:
[../../CLAUDE/Code/WorkspaceResolution.md](../../CLAUDE/Code/WorkspaceResolution.md)
— this section covers only the config shape.

**Omitted entirely (the default)**: one project at the repo root,
byte-identical to today's behaviour.

```yaml
projects:
  - name: web
    root: "{REPO_ROOT}/web"
  - name: service
    root: service
  - name: infra
    root: infra
    kind: ansible          # no manifest at this root — declaration is the only way
    bin_dirs: [.venv/bin]
  - name: legacy-app
    root: apps/legacy
    layout:                # this project's OWN directory-layout truths (Plan 00300)
      source_dirs: ["backend/src"]
      test_dirs: ["backend/tests"]
```

Each project's `layout:` (same shape as the top-level `layout:` block)
is its OWN — a project without one uses built-in defaults for its own root,
never the root project's declared lists. The top-level `layout:` is the ROOT
project's layout only, not a global fallback. `ProjectRegistry.layout_for(path)`
resolves the owning project's layout for a file; a handler needing the union
across every project uses `ProjectRegistry.iter_layouts()`/`all_source_dirs()`
— never a hand-rolled loop.

| Field      | Required | Description                                                                                                                                                          |
| ---------- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `name`     | yes      | Unique identifier within the block; used in advisory/diagnostic output.                                                                                              |
| `root`     | yes      | Repository-relative project directory. `.` declares the repo root itself.                                                                                            |
| `kind`     | no       | Ecosystem name. Unset infers from the manifest found at `root`.                                                                                                      |
| `bin_dirs` | no       | Root-relative tool bin dirs. Unset infers from `kind`; `[]` explicitly declares none.                                                                                |
| `layout`   | no       | This project's own `layout:` block (source/test/config/vendor dirs). Unset uses built-in defaults for this project's root — never the root project's declared lists. |

**Path notation: `{REPO_ROOT}`.** Documented paths use the literal token
`{REPO_ROOT}` for "the repository root" (e.g. `{REPO_ROOT}/web`) — optional
sugar accepted anywhere a repository-relative path is, and on a handful of
exempt fields (a daemon plugin path, `project_handlers.path`) the portable
alternative to a genuine absolute path. Full semantics:
[../../CLAUDE/Code/WorkspaceResolution.md](../../CLAUDE/Code/WorkspaceResolution.md).

**Every path is repository-root-relative — zero absolute paths.** `root` and
each `bin_dirs` entry reject absolute paths, `~`, and `..` escapes. `name`
values must be unique within the block; duplicates are rejected at load. A
declared project need not contain a manifest — `infra/` above is exactly the
case declaration exists for.

The `monorepo_detector` session-start handler is advisory only: when it sees
an unconfigured monorepo shape, it prints a paste-ready `projects:` block, but
never changes enforcement itself.

`markdown_organization`'s `monorepo_subproject_patterns` option was **removed**
(Plan 00300 hard cutover) — `projects:` is the only sub-project mechanism.
Loading a config that still sets it is a hard startup error whose message
prints the equivalent `projects:` block; there is no fallback, and staying on
an older daemon version is the backward-compat path.

**The zero-absolute-paths rule extends beyond `projects:` (Plan 00303).**
`plan_workflow.directory`/`workflow_docs` and `documentation.trees.agent`/
`human` follow the same repository-relative-or-reject rule as `root` above.
A handful of advisory/best-effort options (`sensitive_content`'s
`secret_word_list_path`, `daemon.payload_capture.dir`,
`model_fallback_detector`'s `snapshot_dir`) degrade instead of rejecting: an
absolute value is logged and the built-in default is used. Daemon plugin paths,
`project_handlers.path`, `daemon.socket_path`/`pid_file_path`, and
`transport.relay_binary` are documented exemptions — see
`CLAUDE/UPGRADES/UNRELEASED/truth-changes/v3.58.0.yaml` for the full list and
rationale. On the two exemptions that resolve against the project (daemon
plugin paths, `project_handlers.path`), a leading `{REPO_ROOT}` token is the
portable alternative to a genuine absolute path — see the path notation
paragraph above.

---

## Branches (`branches:`)

The top-level `branches:` block holds the branch hygiene settings: the three branch pools (open work under `wip.cap`, default 10; parked; merged), duplicate warnings, cleanup after merge and dormancy. Dormancy ages an unmerged, unparked branch from its tip's commit date and applies three stages:

- advisory: one line per branch in the SessionStart summary of a new session.
- noisy: the same line in every SessionStart, plus a context line on every allowed branch creation.
- block: creating a branch is denied (rule `R-BRANCH-DORMANT`) until each blocking branch is merged, parked or deleted. Nothing else is denied.

`branches.dormancy.preset` picks the stage days; `advisory_days`, `noisy_days` and `block_days` override one stage each (the effective values must satisfy `advisory <= noisy < block`). `mode: warn` stops at the noisy stage and `off` disables the stages. At stop, a branch the session touched that is past the block stage refuses the stop in `block` mode and is only reported in `warn` mode.

| Preset               | `advisory_days` | `noisy_days` | `block_days` |
| -------------------- | --------------- | ------------ | ------------ |
| `standard` (default) | 7               | 14           | 30           |
| `strict`             | 3               | 3            | 7            |

`strict` changes only the dormancy days; it does not tighten `wip.cap`. `bin/hooks-daemon optimise-checklist` prints a non-scoring OPTIONAL line suggesting `strict` to a project on `standard` with no overrides.

```yaml
branches:
  dormancy:
    preset: strict
    block_days: 10 # optional per-stage override
```

### Single-branch repositories (`branches.mode`)

`branches.mode` is `feature-branch` (default, everything above) or `single-branch`. A single-branch repository is worked on its default branch only: commit there and push.

- Pushing the default branch is allowed with no cited approval (`human_approval_check`), and `ancestry_preserving_merge` lets direct commits through as `allow_direct_commits: true` does. Squash routes, fast-forward landings and re-landings stay refused.
- Every named branch creation is denied under `R-BRANCH-SINGLE-BRANCH-MODE`. An `Agent` dispatch with `isolation: "worktree"` is allowed: its branch is a daemon-made sub-agent branch, which must land on the default branch with `git merge --no-ff` within `branches.ephemeral_ttl_hours` (default `24`, minimum `1`). While one is past that age and not landed, the next worktree is refused and a stop that touched it is held.
- The pools, their caps and the ladder notices do not apply. The stop guard judges the default branch (as `stop_guard.include_default` does), so unpushed commits on it hold the stop; a sub-agent branch is never told to push. The SessionStart summary lists only branches that should not exist.
- `git_upstream_checker` defaults to `auto-pull` unless its `mode` is set.
- Setting the mode is the project owner's decision: the session-start guard-drift report names it like `allow_direct_commits`. It cannot be combined with `worktree.merge_to_main_requires_human_approval: true`.

```yaml
branches:
  mode: single-branch
  ephemeral_ttl_hours: 24
```

### Parking a branch

`bin/hooks-daemon branch-park <name> --reason "<text>"` records the park in git config and leaves the branch alone: no commit at the tip and no push (the defaults since #391 shipped). With `--commit` (or `branches.park.commit: true`) it writes an empty commit with `Parked-Reason` and `Parked-By` trailers at the branch tip (no checkout), and with `--push` (or `branches.park.push: true`) pushes the branch with a plain fast-forward `git push`. The rest of this paragraph describes that opt-in commit. A parked branch is exempt from the dormancy stages and moves from the open-work count to the parked pool (below). A failed push is reported with the command to retry and exits 3; the local park stands, and a branch only the remote holds is kept in a local branch the same way. Until the push lands the branch counts as parked, not open, though the remote copy is behind it. A later commit on the branch ends the park; the next session start and `branch-sweep` print `Park cleared: <name> (<reason>)` once. And `bin/hooks-daemon branch-park --clear <name>` writes an `Unparked` commit to restart the clock without a code change. Re-parking an already-parked branch needs a new reason: the same reason exits 2.

The park record (git config `branch.<name>.hooksDaemonParked*`, written before any push) is the park itself; the trailer commit and the push are optional. `--no-commit` records the park with the branch tip untouched (so QA already run on the tip stays valid) and pushes nothing; `--no-push` writes the commit but does not push. Both exit 0. `branches.park.commit` and `branches.park.push` (both `false` by default) set the same choice for every call, and `--commit` / `--push` override a `false` config per call (`--no-commit` / `--no-push` override a `true` one). The inventory and the pools read the record, so a no-commit park counts as parked, not open, and its age runs from the record. Such a park is local to this clone and invisible to other checkouts: only the record says it is parked, so another clone sees an ordinary open branch. A stopping session or sub-agent whose branch has a standing park record is treated as having handed the branch over: `R-BRANCH-STOP-GUARD` and `R-BRANCH-SUBAGENT-STOP-GUARD` no longer report its unpushed tip. A commit after the park moves the tip off the record, ends the park and brings the checks back. `branch-park --clear` on a no-commit park removes the record and writes nothing.

### Branch pools: open, parked, merged

Every work branch is in exactly one pool, and each pool has a cap, a maximum age and a mode:

| Pool      | Members                                                                                              | Cap                             | Stale when                                                                           | Deny rule              |
| --------- | ---------------------------------------------------------------------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------ | ---------------------- |
| open work | unmerged, unparked branches                                                                          | `wip.cap` (10)                  | the dormancy block stage                                                             | `R-BRANCH-WIP-CAP`     |
| parked    | branches with a park record (git config `branch.<name>.hooksDaemonParked*`) or a `Parked-Reason` tip | `parked.cap` (null = `wip.cap`) | the park is older than `parked.max_age_days` (null = `block_days`)                   | `R-BRANCH-PARKED-POOL` |
| merged    | branches merged by ancestry, not yet deleted                                                         | `merged.cap` (null = `wip.cap`) | unkept: at once (unless a worktree holds it); kept: older than `merged.max_age_days` | `R-BRANCH-MERGED-POOL` |

In `block` mode, creating a branch is denied while a parked or merged pool is past its cap (at the cap it only warns) or holds a stale member, and the deny names that pool's own way out: merge, re-park with a new reason, or delete a parked branch; `branch-sweep --clean --apply` (plus `--remote` when a remote copy exists; `--clean` alone only previews) for merged ones. `warn` turns the deny into a context line and `off` stops counting the pool. `preset: strict` shortens every default age together, and leaves the caps alone.

`bin/hooks-daemon branch-keep <name> --reason "<text>"` keeps a merged branch (a release you still need, say) for `merged.max_age_days`. The keep is a git note on the branch tip under `refs/notes/hooks-daemon/keep`, pushed to `branches.remote`, so every clone sees it; a new commit on the branch moves its tip and ends the keep. The keep follows the branch NAME: another branch at the same commit is not kept by it, lifting one branch's keep leaves another's at that commit standing, and renaming a kept branch (`git branch -m`) drops the keep, so keep it again under the new name (a note written before keeps named their branch still covers every branch at its tip). A kept branch is skipped by `branch-sweep --clean` and reported; a lapsed keep is cleaned like an unkept branch. A same-reason re-keep exits 2, and a branch that is not merged exits 1 (park it instead). `branch-keep <name> --lift --reason "<why>"` lifts a keep that no longer has a reason to stand (any branch state; exit 2 when the branch is not kept): it appends a lift entry to the note, the newest event wins in every clone, and the branch is eligible for `branch-sweep --clean` again, which still deletes only what it can prove loses nothing.

`branches.holder_namespaces` (default `["refs/heads/*"]`) names the remote ref namespaces whose refs hold a branch's work. A branch whose tip one of them contains is handed over: the automatic hygiene run removes it, and the open pool stops counting it. Only a remote branch holds work: a tag or an archive ref is never a holder by default, and a config that names another namespace (such as `refs/archive/*`) still loads but logs a deprecation warning. Every delete first re-reads the holder's live tip from the remote. Each entry must be `refs/<path>/*`.

`branches.bot_owned` (default `["dependabot/*"]`) names branches a bot manages. They are in no pool: never counted, never judged by the creation guard and never deleted by `branch-sweep --clean`. `branch-sweep` lists them in their own `bot-owned` section.

Pools are also counted per owner. A branch is yours when this clone recorded its creator, or it has a local ref, or its remote tip's author email equals `git config user.email`. Any other branch is foreign: it is listed in a `Foreign` section of `branch-sweep` (with age and author), counted in no pool, and never cleaned automatically (`branch-sweep --clean --remote --apply` still deletes a foreign branch once its merge is proven). No option is needed; seats sharing one `user.email` see each other's pushed branches as their own. Branches held on a remote other than `branches.remote` (a second remote, a fork) are listed in an `On other remotes` section of `branch-sweep` (and `other_remotes` in `--json`); that section is report only: those branches are in no pool, never deleted and never fetched.

`branches.home` (default empty) names, as exact branch names (not globs), the branches a main checkout lives on. The daemon never commits CLAUDE.md. It writes the `<hooksdaemon>` block into the working tree, uncommitted, and SessionStart tells the session to commit it with its own work. Where the block is written depends on where the main checkout is: on a work branch (not home) it is written; on a home branch it is written only in `branches.mode: single-branch`, and in the default `feature-branch` mode it is not written but a stale block is reported at every SessionStart, recomputed each time (run `regenerate-docs` on a work branch and commit it there; on a home branch `regenerate-docs` refuses and exits non-zero); a linked worktree is left alone at start-up, though `regenerate-docs` writes there on request; a detached HEAD or an unresolved home is never written. An empty `branches.home` means the repository's default branch, and a configured list replaces that default (set it when a checkout sits on an environment, release or production branch). When git cannot name a default branch it falls back to `init.defaultBranch` (only when that branch exists or HEAD is unborn on it), then the branch of an unborn HEAD, then a sole local branch; if none resolves to a local branch it writes nothing and says at SessionStart to set `branches.home`. `branches.home_commit` is deprecated and has no effect: the key still loads so existing configs keep working, setting it logs a deprecation notice, and it can be deleted.

`branches.unstarted_grace_hours` (default `24`, minimum `1`) is how long a branch sitting at the default (or an integration line) tip that has made no commit of its own counts as open work instead of merged. Inside the window it stays out of the merged pool, `branch-sweep --clean` leaves it alone, and `--remote` leaves its remote copy, so a branch made for a sub-agent survives until its first commit. Only a commit, cherry-pick, revert, or a merge or pull saying `Merge made by` counts as work: a rebase (`pull --rebase` too), reset, fast-forward or unlabelled update does not. The age is the reflog's oldest entry; with no reflog, or one git cannot read, it is the linked worktree's creation, else the loose ref file's time, else the tip commit's date. A branch that exists only on the remote (a landing branch pushed before it exists locally) counts the same way, aged by the first entry of its remote-tracking reflog that is not the clone itself, else that ref's file time, else its tip date. Older than the window it is merged again and swept. One limit remains: a branch with no reflog, no worktree and a packed ref (reflogs off, then `git pack-refs`) is aged by its tip commit, so on a quiet default branch it reads as merged at once.

How a merged worktree is removed is not configurable. When a branch is proven merged, the automatic cleanup, `branch-sweep --clean --apply` and `worktree-reap --reap --whole` move the worktree's scratch entries into the main checkout's `untracked/scratch/ttl-24h/`, then remove the worktree. Its other ignored files (caches, build output, reports, a local settings file) are deleted with it, and nothing is archived. One written to in the last 60 minutes waits. A plain `worktree-reap --reap` keeps a worktree that holds ignored files. An untracked file that is not ignored (source never added), a tracked change, a live process in the tree or a git lock keeps the worktree. Scratch in the main checkout is removed by its declared time limit.

```yaml
branches:
  parked:
    cap: 5
    max_age_days: 60
  merged:
    mode: warn
  bot_owned: ["dependabot/*", "renovate/*"]
```

### Other branch settings

| Key                            | Values (default first)           | Effect                                                                                                                                                                                                                                                                   |
| ------------------------------ | -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `wip.cap` / `wip.mode`         | `10` / `block`, `warn`, `off`    | Open work branches allowed before a creation is denied (`R-BRANCH-WIP-CAP`); `count_remote` also counts remote ones. Branches on one tip count once. Over the cap, a stop that leaves an own open branch is refused in `block` mode and only warned about in `warn` mode |
| `wip.creation_grace`           | `2` (>= 0)                       | Creation is a backstop: denied only at `cap + creation_grace` open branches, and warns between `cap` and that. `0` denies at the cap. Pressure lands at session start and stop                                                                                           |
| `wip.stack_max_depth`          | `2` (>= 1)                       | A stack of dependent branches (each tip a strict ancestor of the next) counts once against `wip.cap` up to this many links; each link past it counts one more. A fork ends the chain. At the cap a branch cut from the tip of one open branch may still be made while the stack stays within this depth                                                                                     |
| `duplicates.mode`              | `warn`, `off`                    | Warn when a new branch name is close to an existing one; never denies                                                                                                                                                                                                    |
| `stop_guard.mode`              | `block`, `warn`, `off`           | Stop and SubagentStop refuse while a touched branch is dirty, holds commits no remote has, or is merged but undeleted                                                                                                                                                    |
| `stop_guard.unpushed_subagent` | `block`, `advise`, `off`         | How the unpushed-commits finding is treated at a SubagentStop (this repository sets `advise`)                                                                                                                                                                            |
| `force_removal.mode`           | `block`, `off`                   | `git worktree remove --force` and `git branch -D` are denied when they would lose work                                                                                                                                                                                   |
| `evacuation.mode`              | `block`, `warn`, `off`           | Copying work to an untracked file and destroying its worktree or branch is denied, in one command or one turn                                                                                                                                                            |
| `cleanup_after_merge.mode`     | `act` (default), `advise`, `off` | After a merge lands: delete the branch when it is proven merged, or (`advise`) print the delete command; `regenerable` lists the ignored globs that may be discarded                                                                                                     |
| `sweep.budget_ms`              | `3000` / integer milliseconds    | Wall-clock budget for the per-branch inventory steps (`branch-sweep --budget-ms N` overrides it for one run); `behind_threshold` (default 50) is the commits-behind-default count that earns a warning                                                                   |

**Regenerable stores.** In a self-install checkout the daemon's own `untracked/screen-build/` (the screen binary, rebuilt by `screen/build.sh`) and `untracked/contract_staleness_cache.json` are discarded without blocking; in a client project those names are the project's own and still block. Besides the `regenerable` globs, an ignored directory is discarded without blocking when it sits beside a manifest and lock file that are both committed at that location (`composer.json` + `composer.lock` for `vendor/` and its bin dir, `package.json` + a lock for `node_modules/`, `Gemfile`, `Cargo.toml` and `pyproject.toml` pairs likewise), at any depth. Where the manager's own committed settings move that directory, they are followed: `config.vendor-dir` and `bin-dir` in `composer.json`, `build.target-dir` in `.cargo/config.toml`, `BUNDLE_PATH` in `.bundle/config`, and the `node_modules/` of each workspace member named in `package.json` or `pnpm-workspace.yaml`. For anything else, name the directory in `regenerable`. A directory holding a committed file, or lacking a committed lock, still blocks; `untracked/scratch/` never qualifies. The pairs are the `LOCK_REGENERATED_RULES` table in `utils/regenerable_paths.py`.

Every deny from these guards ends with the same principle text: the limit exists so work finishes, never so it disappears. `bin/hooks-daemon branch-sweep` reports every branch by state; `branch-sweep --clean` previews the provably merged ones and deletes nothing; `branch-sweep --clean --apply` deletes them in batches, printing a restore line per deleted branch. An interrupted or refused run stops cleanly and prints the command to resume. The same two commands are the `branch-sweep` (report) and `branch-sweep-clean` (held) steps of `/hooks-daemon housekeeping`.

**What "contained" means.** The session-start summary and the branch creation guard read only the remote-tracking refs the clone has fetched, so their CONTAINED NOWHERE text says exactly that: no fetched remote-tracking ref of the remote holds the commits. A remote may still hold the branch outside `refs/heads` (an archive namespace the default refspec never fetches). `bin/hooks-daemon branch-sweep` and `bin/hooks-daemon delete-branch` make one bounded `git ls-remote` (only when a branch would otherwise be unproven) and accept a remote ref at, or descending from, the branch tip as proof, naming the ref they relied on. A failed listing falls back to the fetched-ref answer and reports that the remote could not be checked.

A proven delete writes no recovery bundle: it is permitted by the machine proof alone, never by a copy. `delete-branch` and `branch-sweep --clean --apply` print one `git branch <name> <sha>` restore line per deleted branch, naming the tip the proof was made against (valid while git still holds the commit). When git refuses every delete, the run says nothing was deleted and prints no restore line.

**Unproven work: the no-value route (`branches.reject`).** A branch whose work no proof clears is refused, and the refusal names `bin/hooks-daemon branch-reject request <name> --reasons "<why it should go>"`. That command records a review request with the requester's reasons (required; trimmed, at most 1000 characters, no control characters) and prints the exact prompt to dispatch to the `hooks-daemon-branch-reject-reviewer` agent, byte for byte and with no `model` parameter; the `branch_reject_dispatch_gate` handler denies any other dispatch. When the reviewer's no-value verdict is valid, `delete-branch <name>` appends a line to the tracked removals ledger (branch, tip, verdicts, reviewers and reasons; tier `rejected-voted`), deletes the branch under a check that its tip has not moved, and prints a `git branch <name> <sha>` restore line, valid while git still holds the commit. No recovery copy is kept: the verdicts and the reasons are the record. A keep verdict is final for that tip.

In a teamchat team, a coordinator may request the removal of any branch; a worker seat may request a branch whose creator record names it or its sub-agents, or a branch with no creator record at all (a remote-only branch, or one made before records were written). A branch recorded to another seat is refused. A vote is bound to one repository: the request, the reviewer's reading of the work and the verdict all happen in the checkout the command runs in, so the dispatch must come from a session in that same repository.

The remote copy of an unmerged branch takes the same route with `bin/hooks-daemon branch-reject request <name> --remote-only`, whatever the state of its pull requests or with none (an unreadable PR state refuses; an open PR headed by it is closed with a comment before the delete): it needs no open PR based on the branch, a remote URL naming the GitHub repository gh is asked about (`-R`), and the branch not merged and not checked out in any worktree. A no-value verdict for exactly that remote tip then lets `delete-branch --remote-only <name>` delete it under a lease on that tip and print a `git push` restore line naming it; no recovery copy is kept. A local verdict never unlocks a remote delete, nor the reverse.

The uncommitted changes of a finished worktree take the same route with `bin/hooks-daemon branch-reject request --worktree <folder name> --reasons "<why>"`. The voter sees every changed, staged and untracked file as it is at that moment; a file git ignores is not shown unless only an uncommitted ignore rule hides it, and a worktree with a changed protected file is refused. With a no-value verdict `worktree-reap --reap --whole --only <folder name>` removes the worktree together with those changes and appends the removal to the ledger as `worktree:<folder name>`. Any later change to those files makes the verdict void and the worktree is kept; the removal takes the judged changes away one by one, so a file written while it runs is kept too. Every other check of the removal stays: a lock, a live process, the quiet hour, a commit held nowhere else.

Every removal, every attempt git refused and every keep verdict is listed by `bin/hooks-daemon branch-reject digest` (`--format json` for the records) until it is marked read with `--mark-read`, which marks exactly what was printed. Marking read hides an entry from the digest only; it unlocks no delete. A removal whose branch still exists at its recorded tip is flagged. Each session start prints a one-line count of what is not yet marked read, or says when the ledger cannot be read.

While git tracks the ledger, new records wait in an untracked file beside it, so a removal never changes a tracked file. `bin/hooks-daemon branch-reject fold` appends them to the ledger (`--into <worktree>` to the copy in a linked worktree) and leaves the commit to you. A clone that has the ledger is warned by the pre-push hook when a push creates a remote branch at a commit at which a vote removed it; the push goes ahead.

`branch-sweep --clean --remote --apply` also deletes merged branches on `branches.remote`, so one command clears local and remote alike (without `--apply` it only previews). It deletes only what the remote-delete guard would let an agent delete: the branch's tip is an ancestor of the live default branch, and `git ls-remote` confirms the remote's live tip is that same commit. Any other remote branch (squash-merged, rebased or patch-equivalent included) is listed as skipped, not deleted. An agent deletes a proven remote branch with `bin/hooks-daemon delete-branch --remote-only <name>`, which leases the proven tip and prints the `git push <remote> <sha>:refs/heads/<name>` restore line (a typed `git push <remote> --delete <name>` is always refused and pointed at that command). It first fetches the keep notes from the remote, so a keep made in another clone protects the branch; if that fetch fails, the remote half is refused and only local branches are cleaned. Each delete carries a lease on its proven tip, and each remote delete prints a `git push <remote> <tip>:refs/heads/<name>` restore line. `--dry-run` is the default and is accepted for clarity; it cannot be combined with `--apply`. The flag contacts the remote; plain `--clean` never does.

**More than one remote.** The branch commands judge `branches.remote`. `--on-remote NAME` on `delete-branch`, `branch-sweep` and `branch-reject request`, `cite` and `extend` judges another remote for that one run: against that remote's own default branch (its `HEAD`; `git remote set-head NAME --auto` records it) and the `integration_lines`. The project's own default branch stays protected. `delete-branch --remote-only` deletes that remote's copy alone; without it the named local branch goes, when that remote holds its commits at that moment. `branch-sweep --clean` with `--on-remote` cleans that remote only and leaves every local branch. Votes and the `reject.refuse_after` count are kept per remote. A plain `branch-sweep` lists the branches of the other remotes and never deletes there.

`branch-sweep --clean` leaves a live agent's worktree and branch alone, locally and on the remote, and prints `Skipped <name>: ...` with the reason. Three signals mark one: a `running` work-queue record naming the branch or worktree, a worktree under `.claude/worktrees/` (Claude Code creates and cleans those itself), and a worktree git reports `locked`. `worktree-reap` honours the work-queue and lock signals too.

### Cheap checks at push time (`branches.push_checks`)

A list of commands the git `pre-push` hook runs when a commit pushed to a branch touches a declared path. Empty by default. Use it for a check of a few seconds on lines your CI does not cover.

```yaml
branches:
  push_checks:
    - name: release notes
      paths: ["docs/notes/**"]
      command: "python3 -m pytest -q tests/test_notes.py"
      timeout_seconds: 60
```

- The command runs from the checkout's root, without a shell. A failing exit refuses the push, names the check and shows the end of its output.
- It judges the files in the work tree. When the pushed commit is not the one checked out, the check is not run; a warning says so. Uncommitted changes are named too.
- A command that cannot start, is killed, or runs past `timeout_seconds` (default 60) gives a warning and lets the push through. At the limit it is stopped with everything it started.
- The limits of all checks of one push add up. Keep the sum below the time limit of whatever runs `git push`, or the push ends before the warning.
- `paths` uses the glob dialect of `exclude_paths`.

## Rule tiers in the CLAUDE.md block (`claude_md.rules_format`, `claude_md.hot_rules`)

```yaml
claude_md:
  rules_format: tiered            # tiered (default) | list | table
  hot_rules:
    add: [R-GIT-RESET-HARD]       # also keep these resident
    remove: [R-SECRET-READ]       # take these off the shipped list
  max_block_tokens: 5000          # SessionStart notice above this estimate
  promotion:
    promoted_handlers: []         # handlers whose full prose stays resident
```

The daemon writes a `<hooksdaemon>` block into `CLAUDE.md`, loaded in every session. With `tiered` each enforcing handler lands in exactly one tier:

| Tier           | Chosen by                                     | Resident text                                     |
| -------------- | --------------------------------------------- | ------------------------------------------------- |
| Promoted       | `promotion.promoted_handlers` (config keys)   | the handler's full guidance, then its `IDs:` line |
| Hot rules      | the shipped hot list, adjusted by `hot_rules` | one `ID: blocked - fix` line per rule             |
| Other handlers | every other enforcing handler                 | one `key: blocked [rule IDs]` line                |
| Advisories     | handlers that never block                     | their names, on one line                          |

A promoted handler's rules are not repeated as hot or handler lines. Every rule ID stays resident in one of the tiers. A rule's Why is never resident: every block message carries the rule's fix and the `explain-rule <ID>` command that prints its full detail, after the handler's own text and before the closing `To disable:` line.

The shipped hot list is data, in `constants/claude_md_hot_rules.py`: the rules most often denied in practice. `add` entries follow it; an entry must be a rule ID (`R-...`), and one ID in both lists is a config error. An `add` entry no loaded handler declares renders nothing and is reported at SessionStart and in the daemon log. `list` renders every rule as an `ID: blocked - fix` line; `table` restores the earlier four-column table. Both are kept for one release cycle.

`claude_md.max_block_tokens` (default 5,000) is the block's size budget, in tokens estimated as characters divided by 3.6. Above it, each SessionStart carries a notice naming the three largest parts of the block and the setting that trims each; it never blocks. Every library handler enabled with nothing promoted renders inside the default, so the usual cause is promoted prose.

`hooks-daemon block-report` counts denies per rule and per agent (the main session and each sub-agent count separately) from this project's transcripts, and suggests `hot_rules.add` entries for rules at or over `promotion.min_blocks` denies and `promotion.min_agents` agents (defaults 5 and 2). `promotion.min_sessions` is still accepted and no longer read. `block-report --export` writes only rule IDs of library handlers with their deny and agent counts and the daemon version, for sharing; it is never sent anywhere by the daemon.

## Ownership statement (`claude_md.ownership`)

```yaml
claude_md:
  ownership: own        # own (default) | off | custom
  # ownership_text: "This codebase is yours except vendor/ and infra/, which are not."
```

The model responds closely to what its prompt says about who owns the code. With `own` the daemon writes this sentence at the top of the injected `CLAUDE.md` block, right under its heading: "This codebase is yours: what it's for and how it's built are your call, and you'll keep building on it."

| Mode     | The block leads with       | Ownership hints |
| -------- | -------------------------- | --------------- |
| `own`    | the sentence above         | on              |
| `off`    | nothing                    | off             |
| `custom` | `claude_md.ownership_text` | off             |

`ownership_text` is required (non-blank, one line, no `**`) with `custom` and rejected with any other mode. Use it to carve out what is NOT the model's, for example paths another team owns. The hints below assert ownership flatly, so `custom` keeps them silent: your text is the only voice and cannot be contradicted.

**Ownership hints.** Under `own` only, existing handlers add one short line where it matters, each at most once per session (the owned-branch hint once across the whole SessionStart report; `branch-sweep` itself, a CLI report, prints it each run): plan, ledger and index edits ("keep them tidy: merge duplicates, fix stale links you meet"); a lint failure in code just written ("you own this code: fix the cause"); the branch summary, the branch pool report and `branch-sweep` ("clean or keep each branch, do not only report it"); and a sub-agent dispatch hint. The dispatch hint arrives with the Task call, after that brief is written, so it shapes the next brief rather than the one in hand. Wherever foreign branches are listed (`branch-sweep`), a counter-hint says they are not the model's to change.

**Measured costs.** Anthropic measured the sentence on its Fable 5.2 model; the effect is real and so is the price:

- It merged repeated code in about half of tries, against under a tenth without it, and fixed nearby problems instead of only reporting them.
- Output tokens rose about 1.5 times.
- It made several unrequested changes, mostly new tests and docs.
- An existing feature's behaviour changed in roughly one try in six to ten.
- The closing summary omits small changes, so review the diff, not the summary.
- A scope rule elsewhere in the prompt (such as "no drive-by refactors") does NOT cancel the sentence: the code was still merged about a third of the time.

Set `ownership: off` where the user owns the code and wants minimal change.

## Handler Configuration

Handlers are grouped by the event type they respond to. Each handler has at minimum an `enabled` flag and a `priority` number.

### Basic Handler Syntax

```yaml
handlers:
  pre_tool_use:
    # Compact syntax (most common)
    destructive_git: {enabled: true, priority: 10}

    # Expanded syntax (when you need options)
    british_english:
      enabled: true
      priority: 60
      mode: warn              # Handler-specific option
      excluded_dirs:          # Handler-specific option
        - node_modules/
        - dist/
```

### Handler Properties

| Property   | Required | Description                                         |
| ---------- | -------- | --------------------------------------------------- |
| `enabled`  | Yes      | `true` to activate the handler, `false` to skip it  |
| `priority` | Yes      | Execution order -- lower numbers run first          |
| `options`  | No       | Handler-specific configuration (varies per handler) |

### Enabling and Disabling Handlers

To enable a handler, set `enabled: true`. To disable it, set `enabled: false`. Changes take effect after a daemon restart:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

---

## Event Types

The daemon supports these hook event types:

| Event Type        | Config Key           | When It Fires                                           |
| ----------------- | -------------------- | ------------------------------------------------------- |
| PreToolUse        | `pre_tool_use`       | Before Claude executes a tool (Bash, Write, Read, etc.) |
| PostToolUse       | `post_tool_use`      | After a tool finishes executing                         |
| SessionStart      | `session_start`      | When a new Claude Code session begins                   |
| SessionEnd        | `session_end`        | When a session ends                                     |
| PreCompact        | `pre_compact`        | Before conversation history is compacted                |
| SubagentStop      | `subagent_stop`      | When a subagent completes its task                      |
| UserPromptSubmit  | `user_prompt_submit` | When the user submits a prompt                          |
| PermissionRequest | `permission_request` | When a tool requests permission                         |
| Notification      | `notification`       | When a notification event occurs                        |
| Stop              | `stop`               | When Claude is about to stop responding                 |
| StatusLine        | `status_line`        | When generating the status bar display                  |

---

## Priority System

Priorities determine the order handlers execute within an event type. **Lower numbers run first.**

### Priority Ranges

The canonical statement of the bands is the agent-tree
[Priority Guide](../../CLAUDE/HANDLER_DEVELOPMENT.md#priority-guide); the band
boundaries derive from `PriorityRange` in
`src/claude_code_hooks_daemon/constants/priority.py`. Quoted here for
convenience:

<!-- ssot-quote: CLAUDE/HANDLER_DEVELOPMENT.md#priority-guide -->

| Priority Range | Type         | Examples                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| -------------- | ------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0-9            | Test         | Test fixtures (`Priority.TEST_HANDLER`), plus the Stop-family handlers that MUST run before a terminal Stop catch-all: `branch_stop_guard`, `owner_wait_stop_guard`, `idle_workable_issue_stop_gate`, `goal_loop_detector`, `cron_stop_enforcer`, `cron_subagent_stop_enforcer`, `teammate_reap_advisor`, `background_task_recorder`, `subagent_report_path_verifier`, `subagent_cache_aggregator`, and the usage pause gates `usage_pause_gate`, `usage_pause_tool_gate`, `usage_pause_stop_gate` |
| 10-21          | Safety       | `destructive_git`, `sed_blocker`, `secret_file_guard`                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 25-35          | Code Quality | `qa_suppression`, `lint_on_edit`, `comment_changelog`                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 36-55          | Workflow     | `lsp_enforcement`, `plan_qa_edit`, `npm_command`                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 56-73          | Advisory     | `british_english`, `flaggable_work_advisor`, `model_fallback_detector`                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 100+           | Logging      | Reserved for logging/metrics/cleanup; no built-in handlers ship here                                                                                                                                                                                                                                                                                                                                                                                                                               |

<!-- /ssot-quote -->

Per-handler numbers are deliberately not listed: your project's config can
override any handler's priority, and the shipped defaults live in
`constants/priority.py`.

### Why Priority Matters

When multiple handlers match the same event, they run in priority order. A safety handler at priority 10 runs before a workflow handler at priority 45.

**Terminal handlers** stop the chain when they match. If a terminal handler at priority 10 denies a command, handlers at priority 20 and above never see the event.

**Non-terminal handlers** add context but allow the chain to continue. Multiple non-terminal handlers can each contribute context to the same event.

### Customizing Priorities

You can override the default priority of any handler:

```yaml
handlers:
  pre_tool_use:
    # Move sed_blocker to run before destructive_git
    sed_blocker: {enabled: true, priority: 8}
    destructive_git: {enabled: true, priority: 10}
```

---

## Handler Options

Some handlers accept additional configuration through the `options` field or handler-specific keys.

### Handler-Specific Settings

```yaml
handlers:
  pre_tool_use:
    # British English handler with custom settings
    british_english:
      enabled: true
      priority: 60
      mode: warn             # "warn" (advisory) or "block" (deny)
      excluded_dirs:
        - node_modules/
        - dist/
        - vendor/

    # Absolute path handler with blocked prefixes
    absolute_path:
      enabled: true
      priority: 12
      blocked_prefixes:
        - /container-mount/
        - /tmp/claude-code/

    # Upstream check with an explicit pull policy
    git_upstream_checker:
      enabled: true
      priority: 56
      options:
        mode: warn                     # warn | agent-pull | auto-pull
```

For the complete per-handler options reference (all handlers, all options, defaults, and examples), see **[Handler Reference](HANDLER_REFERENCE.md)**.

### Long-running command guard

`long_running_command_guard` (opt-in) denies a foreground Bash call in the main thread that looks
long: a `timeout N` above the threshold, a sleep loop, `sleep N`, or a known-slow program. The deny
gives the `run_in_background` form. It takes `mode` (`deny`, `advise`, `off`), `threshold_seconds`
(default 30), `extra_slow_patterns`, `extra_fast_programs` and `exempt_patterns`; one call opts out
with `MUST_RUN_FOREGROUND_BECAUSE="reason"; <command>`. Sub-agent calls are never judged. Options
and rules: [Handler Reference](HANDLER_REFERENCE.md#long_running_command_guard).

### Listing every exception

`hooks-daemon exceptions [--json]` lists what exempts something from a guard, with the reason each
carries: `exclude_paths` and `extra_whitelist` entries, handlers set to `enabled: false` or
`mode: warn`, in-file `MUST_EXCEED_*_BECAUSE` hatches, and the QA exception files. An exception
written as `{pattern, reason}` shows its reason; a plain string shows `(no reason)`.

### Parent-Child Handler Relationships

Some handlers share configuration through a parent-child relationship. The child handler inherits `options` from the parent, avoiding duplication:

```yaml
handlers:
  pre_tool_use:
    # Parent handler defines shared options
    markdown_organization:
      enabled: true
      priority: 42
      options:
        track_plans_in_project: "CLAUDE/Plan"
        plan_workflow_docs: "CLAUDE/PlanWorkflow.md"

    # Child handler inherits options from markdown_organization
    plan_number_helper:
      enabled: true
      priority: 30
      # No need to repeat track_plans_in_project here
```

---

## Tag-Based Handler Selection

Instead of enabling handlers one by one, you can use tags to enable or disable groups of handlers.

### Using enable_tags

Only run handlers that have at least one of the specified tags:

```yaml
handlers:
  pre_tool_use:
    enable_tags: [python, safety, tdd]
    # Only handlers tagged with python, safety, or tdd will run
```

### Using disable_tags

Exclude handlers with specific tags:

```yaml
handlers:
  pre_tool_use:
    disable_tags: [ec-specific, project-specific]
    # Handlers with these tags will not run
```

### Combining Tags with Individual Settings

Individual `enabled: false` settings override tag filtering:

```yaml
handlers:
  pre_tool_use:
    enable_tags: [python]

    # This handler matches the python tag but is explicitly disabled
    qa_suppression:
      enabled: false
```

### Available Tags

**Language tags:** `python`, `php`, `typescript`, `javascript`, `go`

**Function tags:** `safety`, `tdd`, `qa-enforcement`, `qa-suppression-prevention`, `workflow`, `advisory`, `validation`, `logging`, `cleanup`

**Tool tags:** `git`, `npm`, `bash`

**Specificity tags:** `ec-specific`, `project-specific`

---

## Daemon Plugins (handler modules)

Daemon plugins let you add custom handlers specific to your project. A daemon
plugin is a Python handler module the daemon loads itself. It is **not** a
Claude Code plugin, which Claude Code installs from a marketplace and runs
without the daemon: see [Claude Code plugins](CLAUDE_CODE_PLUGINS.md).

### Daemon Plugin Configuration

```yaml
plugins:
  paths: []      # Additional Python module search paths (optional)
  plugins:
    # Load a specific handler from a file
    - path: ".claude/hooks/handlers/pre_tool_use/my_handler.py"
      event_type: pre_tool_use  # REQUIRED: which event this plugin handles
      handlers: ["MyHandler"]   # Specific class names to load
      enabled: true

    # Load all handlers from a directory
    - path: ".claude/hooks/handlers/post_tool_use/"
      event_type: post_tool_use
      handlers: null            # null = load all Handler subclasses found
      enabled: true
```

`event_type` is **required** and has no default — a plugin entry without it is
rejected at config load. It must name an event the daemon actually dispatches;
a catalogued-but-unwired event is refused, and the error lists the ones you can
use.

### Writing a Custom Handler

Create a Python file in `.claude/hooks/handlers/<event_type>/`:

```python
from claude_code_hooks_daemon.core import GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision

class MyHandler(PreToolUseHandlerBase):
    def __init__(self) -> None:
        super().__init__(
            name="my-handler",
            priority=50,
            terminal=True   # True = stop chain on match, False = continue
        )

    def matches(self, hook_input: dict) -> bool:
        # REQUIRED: Filter by event type
        if hook_input.get("hook_event_name") != "PreToolUse":
            return False
        # Your matching logic
        command = hook_input.get("tool_input", {}).get("command", "")
        return "dangerous_pattern" in command

    def handle(self, hook_input: dict) -> GatingResult:
        return GatingResult(
            decision=Decision.DENY,
            reason="This operation is not allowed."
        )
```

**Important:** The directory path (e.g., `pre_tool_use/`) is a convention only. Your handler's `matches()` method must check `hook_event_name` to filter by event type.

**Pick the base class that matches your event.** Every event has one in `claude_code_hooks_daemon.core.handler_bases`, named after it — `PreToolUseHandlerBase`, `SessionStartHandlerBase`, `PostToolUseHandlerBase`, and so on. Each narrows `handle()` to the decisions its event can actually deliver: `GatingResult` (allow/deny/ask) for `PreToolUse` and `PermissionRequest`, `BlockingResult` (allow/deny) for `PostToolUse`, `Stop` and `SubagentStop`, and `AdvisoryResult` (allow only) for every other event.

This matters because an event that cannot express a refusal drops one silently — a `DENY` returned from a `SessionStart` handler produces a valid response with the refusal removed, so the handler believes it blocked and nothing blocked. Subclassing `Handler` directly still works and is not deprecated, but the event base lets a type-checker catch that mistake before it ships.

### Daemon Plugin Search Paths

Use `paths` to add directories to the Python module search path, allowing your handlers to import shared utilities:

```yaml
plugins:
  paths:
    - ".claude/hooks/lib"   # Add this to sys.path
  plugins:
    - path: ".claude/hooks/handlers/"
      event_type: pre_tool_use
      handlers: null
      enabled: true
```

---

## Environment Variables

These environment variables affect daemon behaviour. They are typically set in `.claude/hooks-daemon.env`, which is sourced before the daemon starts.

| Variable                   | Description                                                                                                                             |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `HOOKS_DAEMON_ROOT_DIR`    | Root directory of the daemon installation. Default: `$PROJECT_PATH/.claude/hooks-daemon`. Set to `$PROJECT_PATH` for self-install mode. |
| `CLAUDE_HOOKS_SOCKET_PATH` | Override the Unix socket path. Takes precedence over hostname-based paths.                                                              |
| `CLAUDE_HOOKS_PID_PATH`    | Override the PID file path.                                                                                                             |
| `HOSTNAME`                 | Used for multi-environment isolation. Each unique hostname gets its own socket and PID files (e.g., `daemon-laptop.sock`).              |
| `DAEMON_BRANCH`            | Git branch or tag to install (used by the installer only). Default: `main`.                                                             |
| `FORCE`                    | Set to `true` to force reinstall over an existing installation.                                                                         |

### Hostname-Based Isolation

When running in multiple environments (containers, CI, different machines), each unique `HOSTNAME` gets isolated runtime files:

```
# With HOSTNAME=laptop
.claude/hooks-daemon/untracked/daemon-laptop.sock
.claude/hooks-daemon/untracked/daemon-laptop.pid

# With HOSTNAME=ci-runner-01
.claude/hooks-daemon/untracked/daemon-ci-runner-01.sock
```

This prevents conflicts when multiple daemon instances run for the same project across different machines.

---

## Minimal vs Full Config

### Minimal Config

Use a minimal config when you want a clean starting point and plan to enable handlers selectively:

```yaml
version: "1.0"

daemon:
  idle_timeout_seconds: 600
  log_level: INFO

handlers:
  pre_tool_use: {}
  post_tool_use: {}
  session_start: {}

plugins:
  paths: []
  plugins: []
```

Generate one with:

```bash
.claude/hooks-daemon/bin/hooks-daemon init-config --mode minimal
```

### Full Config

Use a full config to see every available handler with descriptions and recommended settings. This is the default output of the installer and lists all event types and handlers:

```bash
.claude/hooks-daemon/bin/hooks-daemon init-config --mode full
```

### Recommended Starting Config

For most projects, the example config (`.claude/hooks-daemon.yaml.example` in the daemon repository) provides a good starting point. It enables all safety handlers and disables optional workflow/quality handlers with clear comments explaining each one.

---

## Config Validation

### Validating Your Config

The daemon validates its config on startup. If there are issues, you will see error messages in the logs:

```bash
# Check logs for config errors
.claude/hooks-daemon/bin/hooks-daemon logs | grep -i "config\|error\|warning"
```

### Common Config Errors

**Unknown handler name:**

```yaml
handlers:
  pre_tool_use:
    destrutive_git: {enabled: true}  # Typo -- should be "destructive_git"
```

The daemon will log a warning about an unrecognized handler. Check spelling against the example config.

**Wrong event type:**

```yaml
handlers:
  pre_tool_use:
    lint_on_edit: {enabled: true}  # Wrong -- this is a post_tool_use handler
```

Handlers only work under their correct event type. See the example config for the right placement.

**Invalid YAML syntax:**

```yaml
handlers:
  pre_tool_use:
    destructive_git: {enabled true}  # Missing colon after "enabled"
```

The daemon will fail to start with a YAML parse error. Use a YAML linter to check syntax.

**Missing version field:**

```yaml
# version: "2.0"  -- missing!
daemon:
  log_level: INFO
```

Always include the `version` field at the top of your config.

### Strict Mode

With `daemon.strict_mode: true`, a handler that raises an exception denies the call instead of being skipped. This is useful during development to catch handler bugs immediately. In production, leave it `false` so the daemon continues running even if a single handler has a problem — except a handler tagged both `SAFETY` and `BLOCKING`, which always denies on its own raise, whatever this setting says: a safety guard that crashed has not judged the call. See [CLAUDE/Security/FailOpenBoundaries.md](../../CLAUDE/Security/FailOpenBoundaries.md) for the full inventory of what still fails open.

### Chain Deadline

The hook client gives the daemon a socket timeout (30s) and treats an expired one as an ALLOW for the whole PreToolUse chain — so a single slow handler used to bypass every guard behind it, not just itself. `daemon.chain.deadline_seconds` (default `20`, comfortably under that 30s budget) bounds how long the daemon itself spends on one event: once it is exceeded, a handler tagged both `SAFETY` and `BLOCKING` that has not run yet is denied ("not judged in time"), and any other not-yet-run handler is skipped with a note. Setting it to `null` disables enforcement — not recommended, since that reopens the original bypass.

The two worktree events are the exception: `WorktreeCreate` and `WorktreeRemove` run git rather than judge a call, and their git budget (30s per call) is longer than this deadline, so they get their own: a 445s chain deadline for create (two add attempts at the load-scaled ceiling, each undone, so one retry of a timed-out add fits) and 65s for remove, and a client wait of 450s and 70s. `deadline_seconds` can raise those but never lower them below that floor, and `null` still disables enforcement. Every other event uses `deadline_seconds` unchanged.

### Dispatch Capacity

One daemon serves every session in the project, and it runs at most `daemon.chain.max_inflight` handler chains at once (default `16`). A chain that finds every slot taken waits up to `daemon.chain.slot_wait_seconds` (default `2`, `0` refuses at once) for one, and that wait is spent from its own deadline. If no slot frees, the chain is refused as "dispatch pool saturated", which is handled like "not judged in time": a call whose chain holds a `SAFETY`+`BLOCKING` handler is denied, Stop and SubagentStop included.

The daemon's exact recovery command (`hooks-daemon restart`, `status`, `logs`, `stop`, `start` or `repair` by this install's launcher, nothing else on the line) needs no slot of that pool, so a full pool can always be restarted from inside a session. Those commands share a separate pool of 2 instead, so repeated `status` calls cannot pile up behind a stuck handler; when it is full too, the hook client still lets the exact recovery command through. Saturation lasting 10 seconds or more is logged as a WARNING with its duration and the number of calls refused, at most every 30 seconds. It counts as over only after 5 seconds with no refusal. Seeing it regularly means the host runs more concurrent sessions than `max_inflight` allows.

```yaml
daemon:
  chain:
    max_inflight: 32
    slot_wait_seconds: 2.0
```

---

## Applying Config Changes

**Handler changes** (enabling, disabling, priority adjustments) require a daemon restart:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

**Claude Code settings** (`.claude/settings.json`) require a full Claude Code session restart. This file is managed by the installer and rarely needs manual changes.

---

## Example Configurations

### Python Project

```yaml
version: "2.0"

daemon:
  idle_timeout_seconds: 600
  log_level: INFO

handlers:
  pre_tool_use:
    # Safety
    destructive_git: {enabled: true, priority: 10}
    sed_blocker: {enabled: true, priority: 10}
    absolute_path: {enabled: true, priority: 12}
    curl_pipe_shell: {enabled: true, priority: 15}
    pip_break_system: {enabled: true, priority: 20}
    sudo_pip: {enabled: true, priority: 20}

    # Code quality (qa_suppression covers every supported language)
    qa_suppression: {enabled: true, priority: 30}
    tdd_enforcement: {enabled: true, priority: 15}

    # Workflow
    web_search_year: {enabled: true, priority: 55}

  post_tool_use:
    lint_on_edit: {enabled: true, priority: 25}

  session_start:
    git_upstream_checker: {enabled: true, priority: 56}

plugins:
  paths: []
  plugins: []
```

### JavaScript/TypeScript Project

```yaml
version: "2.0"

daemon:
  idle_timeout_seconds: 600
  log_level: INFO

handlers:
  pre_tool_use:
    # Safety
    destructive_git: {enabled: true, priority: 10}
    sed_blocker: {enabled: true, priority: 10}
    absolute_path: {enabled: true, priority: 12}
    lock_file_edit_blocker: {enabled: true, priority: 20}

    # Code quality (qa_suppression covers eslint-disable / @ts-ignore too)
    qa_suppression: {enabled: true, priority: 30}

    # Workflow
    global_npm_advisor: {enabled: true, priority: 40}
    npm_command: {enabled: true, priority: 50}
    web_search_year: {enabled: true, priority: 55}

  post_tool_use:
    lint_on_edit: {enabled: true, priority: 25}
    validate_eslint_on_write: {enabled: true, priority: 20}

  session_start:
    git_upstream_checker: {enabled: true, priority: 56}

plugins:
  paths: []
  plugins: []
```

### Safety-Only (Minimal Intervention)

```yaml
version: "2.0"

daemon:
  idle_timeout_seconds: 600
  log_level: INFO

handlers:
  pre_tool_use:
    destructive_git: {enabled: true, priority: 10}
    sed_blocker: {enabled: true, priority: 10}
    absolute_path: {enabled: true, priority: 12}
    curl_pipe_shell: {enabled: true, priority: 15}
    dangerous_permissions: {enabled: true, priority: 18}
    lock_file_edit_blocker: {enabled: true, priority: 20}
    pip_break_system: {enabled: true, priority: 20}
    sudo_pip: {enabled: true, priority: 20}

  post_tool_use: {}
  session_start: {}

plugins:
  paths: []
  plugins: []
```
